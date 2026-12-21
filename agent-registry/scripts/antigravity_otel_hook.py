#!/usr/bin/env python3
"""Antigravity lifecycle hook -> OpenTelemetry (OTLP/HTTP) Metrics exporter.

Reads the Antigravity hook JSON payload from stdin, immediately prints `{}` to
stdout so Antigravity never blocks, and ships an OTLP/HTTP JSON metric datapoint
to the configured OTLP collector (e.g. self-hosted Grafana stack) in a detached
background process (or synchronously when called with `--sync` for testing).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = Path.home() / ".gemini" / "config" / "scripts" / ".env.otel"
JIRA_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9}-\d+)(?![A-Za-z0-9])")
JIRA_BLOCKLIST = {
    "UTF", "SHA", "MD", "HTTP", "HTTPS", "SSL", "TLS", "AES", "RSA",
    "AWS", "EC", "ISO", "RFC", "CVE", "WIP", "PR", "MR", "ID", "API",
}


def resolve_git_jira_domain(cwd: str, cfg: dict[str, str]) -> dict[str, str]:
    """Resolve (domain, jira_key, jira_project) using shared git_jira_context or fast fallback."""
    reg_scripts = cfg.get("AGENT_REGISTRY_SCRIPTS", "")
    candidates = [
        SCRIPT_DIR,
        Path(reg_scripts) if reg_scripts else None,
    ]
    for cand in candidates:
        if cand and (cand / "git_jira_context.py").exists():
            try:
                if str(cand) not in sys.path:
                    sys.path.insert(0, str(cand))
                from git_jira_context import resolve_context

                return resolve_context(cwd=cwd, cfg=cfg)
            except Exception:
                break

    # Zero-dependency fallback: read .git/HEAD directly
    branch = ""
    if cwd:
        p = Path(cwd).resolve()
        for cand_dir in (p, *p.parents):
            head = cand_dir / ".git" / "HEAD"
            if head.is_file():
                try:
                    txt = head.read_text(encoding="utf-8").strip()
                    if txt.startswith("ref: refs/heads/"):
                        branch = txt[len("ref: refs/heads/"):]
                except Exception:
                    pass
                break
    jira_key, jira_project = "", "UNLINKED"
    for m in JIRA_KEY_RE.finditer(branch.upper()):
        k = m.group(1)
        proj = k.split("-", 1)[0]
        if proj not in JIRA_BLOCKLIST:
            jira_key, jira_project = k, proj
            break

    res_map: dict[str, str] = {}
    for pair in cfg.get("OTEL_RESOURCE_ATTRIBUTES", "").split(","):
        if "=" in pair:
            kk, vv = pair.split("=", 1)
            res_map[kk.strip()] = vv.strip()
    domain = res_map.get("domain") or "unassigned"
    squad = res_map.get("squad") or "unassigned"
    return {
        "service": Path(cwd).name.lower() if cwd else "unknown",
        "domain": domain,
        "squad": squad,
        "jira_key": jira_key,
        "jira_project": jira_project,
        "git_branch": branch,
        "workspace": Path(cwd).name if cwd else "none",
    }


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def parse_resource_attrs(raw: str) -> list[dict]:
    attrs: list[dict] = []
    for pair in raw.split(","):
        pair = pair.strip()
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and v:
            attrs.append({"key": k, "value": {"stringValue": v}})
    return attrs


def str_attr(key: str, val: str) -> dict:
    return {"key": key, "value": {"stringValue": str(val)}}


def build_otlp_payload(event: dict, cfg: dict[str, str]) -> dict | None:
    hook_event = event.get("hookEventName") or ""
    model = event.get("modelName") or "unknown"
    cwd = event.get("cwd") or ""
    ctx = resolve_git_jira_domain(cwd, cfg)
    workspace = ctx["workspace"]
    service = ctx.get("service") or "unknown"
    domain = ctx["domain"]
    squad = ctx.get("squad") or "unassigned"
    jira_project = ctx["jira_project"]

    now_ns = str(time.time_ns())
    start_ns = str(int(now_ns) - 1_000_000)

    dp_attrs = [
        str_attr("model", model),
        str_attr("workspace", workspace),
        str_attr("service", service),
        str_attr("domain", domain),
        str_attr("squad", squad),
        str_attr("jira.project", jira_project),
    ]

    if hook_event == "SessionStart":
        metric_name = "antigravity.session.count"
        metric_desc = "Count of Antigravity sessions started"
    elif hook_event == "PostInvocation":
        metric_name = "antigravity.invocation.count"
        metric_desc = "Count of Antigravity model invocations"
    elif hook_event == "PostToolUse":
        tool_call = event.get("toolCall") or {}
        tool_name = tool_call.get("name") or "unknown"
        status = "error" if event.get("error") else "ok"
        metric_name = "antigravity.tool.count"
        metric_desc = "Count of Antigravity tool executions"
        dp_attrs.append(str_attr("tool.name", tool_name))
        dp_attrs.append(str_attr("status", status))
    elif hook_event == "Stop":
        reason = event.get("terminationReason") or "UNKNOWN"
        metric_name = "antigravity.turn.count"
        metric_desc = "Count of Antigravity completed turns"
        dp_attrs.append(str_attr("termination.reason", reason))
    else:
        return None

    resource_attrs = parse_resource_attrs(cfg.get("OTEL_RESOURCE_ATTRIBUTES", ""))
    res_keys = {a["key"] for a in resource_attrs}
    if "service" not in res_keys:
        resource_attrs.append(str_attr("service", service))
    if "domain" not in res_keys:
        resource_attrs.append(str_attr("domain", domain))
    if "squad" not in res_keys:
        resource_attrs.append(str_attr("squad", squad))
    if "jira.project" not in res_keys:
        resource_attrs.append(str_attr("jira.project", jira_project))

    return {
        "resourceMetrics": [
            {
                "resource": {"attributes": resource_attrs},
                "scopeMetrics": [
                    {
                        "scope": {
                            "name": "antigravity.hooks",
                            "version": "1.0.0",
                        },
                        "metrics": [
                            {
                                "name": metric_name,
                                "description": metric_desc,
                                "unit": "1",
                                "sum": {
                                    "aggregationTemporality": 1,  # DELTA
                                    "isMonotonic": True,
                                    "dataPoints": [
                                        {
                                            "attributes": dp_attrs,
                                            "startTimeUnixNano": start_ns,
                                            "timeUnixNano": now_ns,
                                            "asInt": "1",
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ]
    }


def send_otlp(payload: dict, cfg: dict[str, str], verbose: bool = False) -> int:
    endpoint = cfg.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "http://localhost:4318/v1/metrics")
    api_key = cfg.get("OTEL_METRICS_API_KEY", "")
    if not endpoint:
        if verbose:
            print("Missing OTLP endpoint", file=sys.stderr)
        return 1

    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
            if verbose:
                print(f"HTTP {resp.status} {resp_body}", file=sys.stderr)
            return 0 if 200 <= resp.status < 300 else 1
    except urllib.error.HTTPError as e:
        if verbose:
            err_body = e.read().decode("utf-8", errors="replace")
            print(f"HTTPError {e.code}: {err_body}", file=sys.stderr)
        return 1
    except Exception as e:
        if verbose:
            print(f"Error: {e}", file=sys.stderr)
        return 1


def main() -> int:
    args = sys.argv[1:]

    # Background sender mode: --send <json-string>
    if len(args) == 2 and args[0] == "--send":
        cfg = load_env(ENV_FILE)
        try:
            payload = json.loads(args[1])
        except Exception:
            return 0
        send_otlp(payload, cfg, verbose=False)
        return 0

    sync_mode = "--sync" in args
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        event = {}

    cfg = load_env(ENV_FILE)
    payload = build_otlp_payload(event, cfg)

    if payload is not None:
        if sync_mode:
            rc = send_otlp(payload, cfg, verbose=True)
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return rc
        else:
            try:
                subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "--send", json.dumps(payload)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception:
                pass

    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
