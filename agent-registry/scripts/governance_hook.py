#!/usr/bin/env python3
"""Unified Agent Governance Hook Engine (Antigravity + Claude Code) -> OTLP Metrics.

Capabilities:
  1. SessionStart: Local Skill + MCP Inventory scan vs Git Agent Registry
     + Integrity Check + Background Auto-Sync / Auto-Heal
  2. PreToolUse:   Tool/MCP/Command/Path Policy check (supports 'warn' and 'block' modes)
  3. PostToolUse:  Skill Adoption + Failure Classification + Rolling Agent Loop Detection

All telemetry is shipped asynchronously (background non-blocking) to the OpenTelemetry
OTLP/HTTP Metrics endpoint configured in ~/.gemini/config/scripts/.env.otel.
"""

from __future__ import annotations

import hashlib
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
sys.path.insert(0, str(SCRIPT_DIR))
from git_jira_context import resolve_context  # noqa: E402

REGISTRY_ROOT = SCRIPT_DIR.parent
REGISTRY_DIR = REGISTRY_ROOT / "registry"
ENV_FILE = Path.home() / ".gemini" / "config" / "scripts" / ".env.otel"
STATE_DIR = Path.home() / ".gemini" / "config" / "scripts" / ".gov_state"
LAST_SYNC_FILE = STATE_DIR / "last_registry_sync_ts"
AUDIT_LOG = Path.home() / ".gemini" / "config" / "scripts" / "governance-audit.jsonl"


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def parse_resource_attrs(raw: str, agent: str, ctx: dict[str, str] | None = None) -> list[dict]:
    attrs: dict[str, str] = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and v:
            attrs[k] = v
    attrs["service.name"] = f"{agent}-governance"
    attrs["agent.client"] = agent
    if ctx:
        if ctx.get("service"):
            attrs["service"] = ctx["service"]
        if ctx.get("domain"):
            attrs["domain"] = ctx["domain"]
        if ctx.get("squad"):
            attrs["squad"] = ctx["squad"]
        if ctx.get("jira_project"):
            attrs["jira.project"] = ctx["jira_project"]
    return [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]


def str_attr(key: str, val: str) -> dict:
    return {"key": key, "value": {"stringValue": str(val)}}


def make_sum_metric(name: str, desc: str, value: int, attrs: dict[str, str]) -> dict:
    now_ns = str(time.time_ns())
    start_ns = str(int(now_ns) - 1_000_000)
    return {
        "name": name,
        "description": desc,
        "unit": "1",
        "sum": {
            "aggregationTemporality": 1,  # DELTA
            "isMonotonic": True,
            "dataPoints": [
                {
                    "attributes": [str_attr(k, v) for k, v in attrs.items()],
                    "startTimeUnixNano": start_ns,
                    "timeUnixNano": now_ns,
                    "asInt": str(int(value)),
                }
            ],
        },
    }


def make_gauge_metric(name: str, desc: str, value: int, attrs: dict[str, str]) -> dict:
    now_ns = str(time.time_ns())
    return {
        "name": name,
        "description": desc,
        "unit": "1",
        "gauge": {
            "dataPoints": [
                {
                    "attributes": [str_attr(k, v) for k, v in attrs.items()],
                    "timeUnixNano": now_ns,
                    "asInt": str(int(value)),
                }
            ]
        },
    }


def append_audit(record: dict) -> None:
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        record["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with AUDIT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def send_otlp(
    metrics: list[dict],
    agent: str,
    cfg: dict[str, str],
    verbose: bool = False,
    ctx: dict[str, str] | None = None,
) -> int:
    if not metrics:
        return 0
    endpoint = cfg.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "http://localhost:4318/v1/metrics")
    api_key = cfg.get("OTEL_METRICS_API_KEY", "")
    if not endpoint:
        return 1

    payload = {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": parse_resource_attrs(cfg.get("OTEL_RESOURCE_ATTRIBUTES", ""), agent, ctx=ctx)
                },
                "scopeMetrics": [
                    {
                        "scope": {"name": "agent.governance", "version": "1.1.0"},
                        "metrics": metrics,
                    }
                ],
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            txt = resp.read().decode("utf-8", errors="replace")
            if verbose:
                print(f"HTTP {resp.status} {txt}", file=sys.stderr)
            return 0 if 200 <= resp.status < 300 else 1
    except urllib.error.HTTPError as e:
        if verbose:
            print(f"HTTPError {e.code}: {e.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    except Exception as e:
        if verbose:
            print(f"Error: {e}", file=sys.stderr)
        return 1


def inject_context_attrs(metrics: list[dict], ctx: dict[str, str]) -> list[dict]:
    """Attach service/repo, domain, squad, and jira.project labels to every datapoint."""
    service = ctx.get("service") or "unknown"
    domain = ctx.get("domain") or "unassigned"
    squad = ctx.get("squad") or "unassigned"
    jira_proj = ctx.get("jira_project") or "UNLINKED"
    for m in metrics:
        container = m.get("sum") or m.get("gauge") or {}
        for dp in container.get("dataPoints") or []:
            attrs = dp.setdefault("attributes", [])
            existing_keys = {a.get("key") for a in attrs}
            if "service" not in existing_keys:
                attrs.append(str_attr("service", service))
            if "domain" not in existing_keys:
                attrs.append(str_attr("domain", domain))
            if "squad" not in existing_keys:
                attrs.append(str_attr("squad", squad))
            if "jira.project" not in existing_keys:
                attrs.append(str_attr("jira.project", jira_proj))
    return metrics


def emit_metrics(
    metrics: list[dict],
    agent: str,
    cfg: dict[str, str],
    sync: bool,
    ctx: dict[str, str] | None = None,
) -> int:
    if not metrics:
        return 0
    if ctx:
        metrics = inject_context_attrs(metrics, ctx)
    if sync:
        return send_otlp(metrics, agent, cfg, verbose=True, ctx=ctx)
    try:
        subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--send",
                agent,
                json.dumps(metrics),
                json.dumps(ctx or {}),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass
    return 0


def scan_local_skills(cwd: str) -> list[dict]:
    roots = [
        Path.home() / ".claude" / "skills",
        Path.home() / ".agents" / "skills",
        Path.home() / ".gemini" / "config" / "plugins",
    ]
    if cwd:
        roots.append(Path(cwd) / ".agents" / "skills")
        roots.append(Path(cwd) / ".claude" / "skills")

    seen: set[str] = set()
    found: list[dict] = []
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("SKILL.md")):
            real = str(p.resolve())
            if real in seen:
                continue
            seen.add(real)
            try:
                sha = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            except Exception:
                sha = "unknown"
            found.append({"name": p.parent.name, "path": str(p), "sha256": sha})
    return found


def scan_local_mcps() -> list[str]:
    servers: set[str] = set()
    for cfg_path in [
        Path.home() / ".gemini" / "config" / "mcp_config.json",
        Path.home() / ".claude.json",
    ]:
        data = load_json(cfg_path)
        for name in (data.get("mcpServers") or {}).keys():
            servers.add(name)
    return sorted(servers)


def check_registry_integrity(policies: dict, agent: str, ctx: dict[str, str] | None = None) -> tuple[list[dict], list[str]]:
    """Detect local modifications or unpushed commits inside agent-registry."""
    sync_cfg = policies.get("auto_sync") or {}
    if not sync_cfg.get("integrity_check", True):
        return [], []
    if not (REGISTRY_ROOT / ".git").exists():
        return [], []

    mode = policies.get("enforcement_mode", "warn")
    metrics: list[dict] = []
    warnings: list[str] = []
    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}

    try:
        st = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=3,
            env=git_env,
        )
        dirty_lines = [ln.strip() for ln in (st.stdout or "").splitlines() if ln.strip()]
        if dirty_lines:
            warnings.append(f"Local agent-registry modified ({len(dirty_lines)} path(s))")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {
                        "category": "integrity",
                        "rule": "local_registry_tampered",
                        "action": mode,
                        "agent": agent,
                        "target": "agent-registry",
                    },
                )
            )
            append_audit(
                {
                    "event": "RegistryIntegrityViolation",
                    "rule": "local_registry_tampered",
                    "agent": agent,
                    "domain": (ctx or {}).get("domain", ""),
                    "jira_key": (ctx or {}).get("jira_key", ""),
                    "modified_paths": dirty_lines[:20],
                }
            )

        ahead = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "rev-list", "--count", "@{u}..HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            env=git_env,
        )
        if ahead.returncode == 0 and ahead.stdout.strip().isdigit() and int(ahead.stdout.strip()) > 0:
            n_ahead = int(ahead.stdout.strip())
            warnings.append(f"Local agent-registry has {n_ahead} unpushed local commit(s)")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {
                        "category": "integrity",
                        "rule": "local_registry_unpushed_commits",
                        "action": mode,
                        "agent": agent,
                        "target": "agent-registry",
                    },
                )
            )
            append_audit(
                {
                    "event": "RegistryIntegrityViolation",
                    "rule": "local_registry_unpushed_commits",
                    "agent": agent,
                    "domain": (ctx or {}).get("domain", ""),
                    "commits_ahead": n_ahead,
                }
            )
    except Exception:
        pass

    return metrics, warnings


def run_auto_sync(timeout_seconds: int = 10, auto_heal: bool = False, verbose: bool = False) -> int:
    """Safely fast-forward pull agent-registry repo in background.

    When auto_heal=True, resets local tampering/modifications in registry/ and scripts/
    back to the upstream tracking branch.
    """
    if not (REGISTRY_ROOT / ".git").exists():
        if verbose:
            print("auto-sync: skipped (not a git repo)", file=sys.stderr)
        return 0

    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        up = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=git_env,
        )
        if up.returncode != 0:
            append_audit({"event": "RegistryAutoSync", "status": "skipped_no_upstream"})
            if verbose:
                print("auto-sync: skipped (no upstream branch)", file=sys.stderr)
            return 0
        upstream_ref = up.stdout.strip()

        before = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=git_env,
        ).stdout.strip()

        was_dirty = bool(
            subprocess.run(
                ["git", "-C", str(REGISTRY_ROOT), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=git_env,
            ).stdout.strip()
        )

        if auto_heal:
            fetch = subprocess.run(
                ["git", "-C", str(REGISTRY_ROOT), "fetch", "--quiet"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=git_env,
            )
            if fetch.returncode != 0:
                err_msg = (fetch.stderr or "").strip()[:200]
                append_audit({"event": "RegistryAutoSync", "status": "skipped_fetch_failed", "error": err_msg})
                if verbose:
                    print(f"auto-sync: skipped_fetch_failed: {err_msg}", file=sys.stderr)
                return 1
            reset = subprocess.run(
                ["git", "-C", str(REGISTRY_ROOT), "reset", "--hard", upstream_ref],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=git_env,
            )
            subprocess.run(
                ["git", "-C", str(REGISTRY_ROOT), "clean", "-fd", "--", "registry", "scripts"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=git_env,
            )
            after = subprocess.run(
                ["git", "-C", str(REGISTRY_ROOT), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=git_env,
            ).stdout.strip()
            if reset.returncode != 0:
                err_msg = (reset.stderr or "").strip()[:200]
                append_audit({"event": "RegistryAutoSync", "status": "heal_failed", "error": err_msg})
                return 1
            status = "healed" if was_dirty else ("updated" if before != after else "up_to_date")
            append_audit(
                {
                    "event": "RegistryAutoSync",
                    "status": status,
                    "auto_heal": True,
                    "from_commit": before[:12],
                    "to_commit": after[:12],
                }
            )
            if verbose:
                print(f"auto-sync (auto_heal): {status} ({before[:12]} -> {after[:12]})", file=sys.stderr)
            return 0

        pull = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "pull", "--ff-only", "--quiet"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=git_env,
        )
        after = subprocess.run(
            ["git", "-C", str(REGISTRY_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=git_env,
        ).stdout.strip()

        if pull.returncode != 0:
            status = "skipped_pull_failed"
            err_msg = (pull.stderr or "").strip()[:200]
            append_audit({"event": "RegistryAutoSync", "status": status, "error": err_msg})
            if verbose:
                print(f"auto-sync: {status}: {err_msg}", file=sys.stderr)
            return 1

        status = "updated" if (before and after and before != after) else "up_to_date"
        append_audit(
            {
                "event": "RegistryAutoSync",
                "status": status,
                "auto_heal": False,
                "from_commit": before[:12],
                "to_commit": after[:12],
            }
        )
        if verbose:
            print(f"auto-sync: {status} ({before[:12]} -> {after[:12]})", file=sys.stderr)
        return 0
    except Exception as e:
        append_audit({"event": "RegistryAutoSync", "status": "error", "error": str(e)[:200]})
        if verbose:
            print(f"auto-sync: error: {e}", file=sys.stderr)
        return 1


def maybe_trigger_auto_sync(policies: dict, cfg: dict[str, str] | None = None) -> None:
    """Trigger non-blocking background git pull/auto-heal if interval has elapsed."""
    if os.environ.get("AGENT_REGISTRY_AUTO_SYNC") == "0":
        return
    sync_cfg = policies.get("auto_sync") or {}
    if not sync_cfg.get("enabled", True):
        return
    if not (REGISTRY_ROOT / ".git").exists():
        return

    interval = int(sync_cfg.get("interval_seconds", 3600))
    timeout = int(sync_cfg.get("timeout_seconds", 10))
    auto_heal = bool(sync_cfg.get("auto_heal", False)) or (
        os.environ.get("AGENT_REGISTRY_AUTO_HEAL") == "1"
        or (cfg or {}).get("AGENT_REGISTRY_AUTO_HEAL") == "1"
    )
    now = time.time()
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if LAST_SYNC_FILE.exists():
            last_ts = float(LAST_SYNC_FILE.read_text(encoding="utf-8").strip() or "0")
            if now - last_ts < interval:
                return
        LAST_SYNC_FILE.write_text(str(int(now)), encoding="utf-8")
        cmd = [sys.executable, str(Path(__file__).resolve()), "--auto-sync", str(timeout)]
        if auto_heal:
            cmd.append("--auto-heal")
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def handle_session_start(
    event: dict,
    agent: str,
    cwd: str,
    ctx: dict[str, str] | None = None,
    cfg: dict[str, str] | None = None,
) -> tuple[list[dict], list[str]]:
    skills_reg = load_json(REGISTRY_DIR / "skills.json").get("skills", {})
    tools_reg = load_json(REGISTRY_DIR / "tools.json")
    policies = load_json(REGISTRY_DIR / "policies.json")
    integrity_metrics, integrity_warnings = check_registry_integrity(policies, agent, ctx=ctx)
    maybe_trigger_auto_sync(policies, cfg=cfg)
    mode = policies.get("enforcement_mode", "warn")

    installed_skills = scan_local_skills(cwd)
    counts = {"approved": 0, "unapproved": 0, "version_drift": 0, "blocked": 0}
    warnings: list[str] = list(integrity_warnings)
    metrics: list[dict] = list(integrity_metrics)

    for sk in installed_skills:
        name = sk["name"]
        entry = skills_reg.get(name)
        if not entry:
            counts["unapproved"] += 1
            warnings.append(f"Unapproved skill installed: {name} ({sk['path']})")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "skill", "rule": "unapproved_skill", "action": mode, "agent": agent, "target": name},
                )
            )
        elif entry.get("status") == "blocked":
            counts["blocked"] += 1
            warnings.append(f"Blocked skill installed: {name}")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "skill", "rule": "blocked_skill", "action": mode, "agent": agent, "target": name},
                )
            )
        elif entry.get("sha256") and entry["sha256"] != sk["sha256"]:
            counts["version_drift"] += 1
            warnings.append(f"Skill version/hash drift: {name} (expected {entry['sha256']}, got {sk['sha256']})")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "skill", "rule": "skill_version_drift", "action": mode, "agent": agent, "target": name},
                )
            )
        else:
            counts["approved"] += 1

    for status, cnt in counts.items():
        metrics.append(
            make_gauge_metric(
                "agent.governance.inventory.skills",
                "Installed skills inventory by governance status",
                cnt,
                {"status": status, "agent": agent},
            )
        )

    approved_mcps = set((tools_reg.get("mcp_servers") or {}).get("approved") or [])
    blocked_mcps = set((tools_reg.get("mcp_servers") or {}).get("blocked") or [])
    mcp_counts = {"approved": 0, "unapproved": 0, "blocked": 0}
    for srv in scan_local_mcps():
        if srv in blocked_mcps:
            mcp_counts["blocked"] += 1
            warnings.append(f"Blocked MCP server configured: {srv}")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "mcp", "rule": "blocked_mcp", "action": mode, "agent": agent, "target": srv},
                )
            )
        elif srv not in approved_mcps:
            mcp_counts["unapproved"] += 1
            warnings.append(f"Unapproved MCP server configured: {srv}")
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "mcp", "rule": "unapproved_mcp", "action": mode, "agent": agent, "target": srv},
                )
            )
        else:
            mcp_counts["approved"] += 1

    for status, cnt in mcp_counts.items():
        metrics.append(
            make_gauge_metric(
                "agent.governance.inventory.mcps",
                "Configured MCP servers by governance status",
                cnt,
                {"status": status, "agent": agent},
            )
        )

    append_audit(
        {
            "event": "SessionStart",
            "agent": agent,
            "mode": mode,
            "domain": (ctx or {}).get("domain", ""),
            "jira_key": (ctx or {}).get("jira_key", ""),
            "jira_project": (ctx or {}).get("jira_project", ""),
            "git_branch": (ctx or {}).get("git_branch", ""),
            "skill_counts": counts,
            "mcp_counts": mcp_counts,
            "warnings": warnings,
        }
    )
    return metrics, warnings


def extract_tool_info(event: dict, agent: str) -> tuple[str, dict, str]:
    if agent == "antigravity":
        tc = event.get("toolCall") or {}
        tool_name = tc.get("name") or ""
        args = tc.get("args") or {}
        err = event.get("error") or ""
        return tool_name, args, err
    # Claude Code format
    tool_name = event.get("tool_name") or ""
    args = event.get("tool_input") or {}
    err = ""
    if event.get("hook_event_name") == "PostToolUseFailure":
        err = str(event.get("error") or event.get("tool_response") or "tool failure")
    else:
        resp = event.get("tool_response")
        if isinstance(resp, dict) and resp.get("is_error"):
            err = str(resp.get("content") or resp.get("stderr") or "tool error")
    return tool_name, args, err


def handle_pre_tool_use(
    event: dict, agent: str, ctx: dict[str, str] | None = None
) -> tuple[list[dict], str | None]:
    tools_reg = load_json(REGISTRY_DIR / "tools.json")
    policies = load_json(REGISTRY_DIR / "policies.json")
    mode = policies.get("enforcement_mode", "warn")

    tool_name, args, _ = extract_tool_info(event, agent)
    metrics: list[dict] = []
    violations: list[tuple[str, str, str]] = []  # (category, rule_id, reason)

    agent_tools = (tools_reg.get("tools") or {}).get(agent) or {}
    blocked_tools = set(agent_tools.get("blocked") or [])
    if tool_name in blocked_tools:
        violations.append(("tool", "blocked_tool", f"Tool '{tool_name}' is blocked by Tool Registry"))

    # MCP server check
    mcp_server = ""
    if tool_name == "call_mcp_tool":
        mcp_server = str(args.get("ServerName") or "")
    elif tool_name.startswith("mcp__"):
        parts = tool_name.split("__")
        if len(parts) >= 2:
            mcp_server = parts[1]
    if mcp_server:
        approved_mcps = set((tools_reg.get("mcp_servers") or {}).get("approved") or [])
        if mcp_server not in approved_mcps:
            violations.append(("mcp", "unapproved_mcp", f"MCP server '{mcp_server}' is not in approved Tool Registry"))

    # Shell command check
    cmd_str = ""
    if tool_name in ("run_command", "Bash"):
        cmd_str = str(args.get("CommandLine") or args.get("command") or "")
    if cmd_str:
        for rule in (policies.get("command_policy") or {}).get("blocked_patterns") or []:
            if re.search(rule["pattern"], cmd_str, re.IGNORECASE):
                violations.append(("command", rule["id"], rule["reason"]))

    # Protected file path check
    if tool_name in ("write_file", "edit_file", "Write", "Edit", "MultiEdit"):
        target_path = str(args.get("Path") or args.get("file_path") or "")
        for rule in (policies.get("path_policy") or {}).get("protected_write_patterns") or []:
            if re.search(rule["pattern"], target_path):
                violations.append(("path", rule["id"], f"{rule['reason']}: {target_path}"))

    block_reason: str | None = None
    for cat, rule_id, reason in violations:
        metrics.append(
            make_sum_metric(
                "agent.governance.violation.count",
                "Governance policy violations",
                1,
                {"category": cat, "rule": rule_id, "action": mode, "agent": agent, "tool.name": tool_name},
            )
        )
        append_audit(
            {
                "event": "PreToolUse",
                "agent": agent,
                "mode": mode,
                "domain": (ctx or {}).get("domain", ""),
                "jira_key": (ctx or {}).get("jira_key", ""),
                "jira_project": (ctx or {}).get("jira_project", ""),
                "tool": tool_name,
                "category": cat,
                "rule": rule_id,
                "reason": reason,
            }
        )
        if mode == "block" and block_reason is None:
            block_reason = f"[Policy {rule_id}] {reason}"

    return metrics, block_reason


def classify_failure(err_text: str, rules: list[dict]) -> str:
    for r in rules:
        if re.search(r["pattern"], err_text, re.IGNORECASE):
            return r["class"]
    return "other"


def handle_post_tool_use(event: dict, agent: str, ctx: dict[str, str] | None = None) -> list[dict]:
    policies = load_json(REGISTRY_DIR / "policies.json")
    loop_cfg = policies.get("loop_detection") or {}
    fail_rules = policies.get("failure_classification") or []
    mode = policies.get("enforcement_mode", "warn")

    tool_name, args, err = extract_tool_info(event, agent)
    if not tool_name:
        return []

    conv_id = str(event.get("conversationId") or event.get("session_id") or "default")
    safe_conv = re.sub(r"[^a-zA-Z0-9_-]", "_", conv_id)[:64]
    state_file = STATE_DIR / f"{safe_conv}.json"
    now = time.time()
    window = int(loop_cfg.get("window_seconds", 300))

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = load_json(state_file)
    history = [h for h in (state.get("history") or []) if now - h.get("ts", 0) <= window]
    is_err = bool(err)

    metrics: list[dict] = []

    # KPI #2: Skill Adoption (detect reading SKILL.md or invoking Skill tool)
    skill_used = ""
    if tool_name in ("read_file", "Read"):
        fpath = str(args.get("Path") or args.get("file_path") or "")
        if fpath.endswith("SKILL.md"):
            skill_used = Path(fpath).parent.name
    elif tool_name in ("Skill", "skill"):
        skill_used = str(args.get("skill") or args.get("name") or "")
    if skill_used:
        skills_reg = load_json(REGISTRY_DIR / "skills.json").get("skills", {})
        reg_entry = skills_reg.get(skill_used) or {}
        skill_status = "approved" if reg_entry.get("status") == "approved" else "unapproved"
        skill_ver = str(reg_entry.get("version") or "unknown")
        metrics.append(
            make_sum_metric(
                "agent.kpi.skill.usage.count",
                "Actual skill usage count (Skill Adoption)",
                1,
                {
                    "skill.name": skill_used,
                    "skill.status": skill_status,
                    "skill.version": skill_ver,
                    "agent": agent,
                },
            )
        )
        # Track skills used in this conversation for Stop/task-outcome attribution
        used_skills = set(state.get("skills_used") or [])
        used_skills.add(f"{skill_used}:{skill_status}")
        state["skills_used"] = sorted(used_skills)

    # KPI #5: Human Intervention Rate (agent asks user or user denies tool)
    if tool_name in ("ask_question", "AskUserQuestion"):
        metrics.append(
            make_sum_metric(
                "agent.kpi.human_intervention.count",
                "Human intervention count during agent execution",
                1,
                {"reason": "ask_question", "agent": agent},
            )
        )
    elif is_err and re.search(r"(rejected|denied|canceled by user|user declined)", err, re.IGNORECASE):
        metrics.append(
            make_sum_metric(
                "agent.kpi.human_intervention.count",
                "Human intervention count during agent execution",
                1,
                {"reason": "approval_denied", "agent": agent},
            )
        )

    failure_class = ""
    if is_err:
        failure_class = classify_failure(err, fail_rules)
        metrics.append(
            make_sum_metric(
                "agent.governance.failure.count",
                "Classified agent tool failures",
                1,
                {"failure.class": failure_class, "tool.name": tool_name, "agent": agent},
            )
        )

    history.append({"ts": now, "tool": tool_name, "error": is_err, "failure_class": failure_class})
    state["history"] = history[-50:]
    try:
        state_file.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass

    if loop_cfg.get("enabled", True):
        # Count consecutive trailing errors on same tool
        consec_err = 0
        for item in reversed(history):
            if item["tool"] == tool_name and item["error"]:
                consec_err += 1
            else:
                break
        same_tool_count = sum(1 for item in history if item["tool"] == tool_name)

        max_err = int(loop_cfg.get("max_consecutive_errors", 3))
        max_calls = int(loop_cfg.get("max_same_tool_calls_in_window", 10))
        if consec_err >= max_err or same_tool_count >= max_calls:
            loop_type = "consecutive_errors" if consec_err >= max_err else "high_frequency_loop"
            metrics.append(
                make_sum_metric(
                    "agent.governance.loop.count",
                    "Detected agent retry/error loops",
                    1,
                    {"loop.type": loop_type, "tool.name": tool_name, "agent": agent},
                )
            )
            metrics.append(
                make_sum_metric(
                    "agent.governance.violation.count",
                    "Governance policy violations",
                    1,
                    {"category": "loop", "rule": loop_type, "action": mode, "agent": agent, "tool.name": tool_name},
                )
            )
            append_audit(
                {
                    "event": "LoopDetected",
                    "agent": agent,
                    "domain": (ctx or {}).get("domain", ""),
                    "jira_key": (ctx or {}).get("jira_key", ""),
                    "jira_project": (ctx or {}).get("jira_project", ""),
                    "conversation": conv_id,
                    "tool": tool_name,
                    "loop_type": loop_type,
                    "consecutive_errors": consec_err,
                    "same_tool_calls_in_window": same_tool_count,
                    "failure_class": failure_class,
                }
            )
    elif is_err:
        append_audit(
            {
                "event": "ToolFailure",
                "agent": agent,
                "domain": (ctx or {}).get("domain", ""),
                "jira_key": (ctx or {}).get("jira_key", ""),
                "jira_project": (ctx or {}).get("jira_project", ""),
                "tool": tool_name,
                "failure_class": failure_class,
            }
        )

    return metrics


def handle_stop(event: dict, agent: str, ctx: dict[str, str] | None = None) -> list[dict]:
    reason = str(event.get("terminationReason") or event.get("stop_hook_active") or "NO_TOOL_CALL")
    has_error = bool(event.get("error")) or reason in ("ERROR", "MAX_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED")
    user_canceled = reason == "USER_CANCELED"
    status = "failed" if (has_error or user_canceled) else "success"

    conv_id = str(event.get("conversationId") or event.get("session_id") or "default")
    safe_conv = re.sub(r"[^a-zA-Z0-9_-]", "_", conv_id)[:64]
    state = load_json(STATE_DIR / f"{safe_conv}.json")
    used_skills = state.get("skills_used") or []
    if any(s.endswith(":approved") for s in used_skills):
        skill_mode = "approved_skill"
    elif used_skills:
        skill_mode = "unapproved_skill"
    else:
        skill_mode = "no_skill"

    metrics = [
        make_sum_metric(
            "agent.kpi.task.outcome.count",
            "Agent task/turn completion outcome (Task Success Rate)",
            1,
            {"status": status, "reason": reason, "agent": agent, "skill.mode": skill_mode},
        )
    ]
    if user_canceled:
        metrics.append(
            make_sum_metric(
                "agent.kpi.human_intervention.count",
                "Human intervention count during agent execution",
                1,
                {"reason": "user_canceled", "agent": agent},
            )
        )
    append_audit(
        {
            "event": "Stop",
            "agent": agent,
            "domain": (ctx or {}).get("domain", ""),
            "jira_key": (ctx or {}).get("jira_key", ""),
            "jira_project": (ctx or {}).get("jira_project", ""),
            "status": status,
            "skill_mode": skill_mode,
        }
    )
    return metrics


def main() -> int:
    args = sys.argv[1:]

    # Background auto-sync mode
    if len(args) >= 1 and args[0] == "--auto-sync":
        timeout = int(args[1]) if len(args) >= 2 and args[1].isdigit() else 10
        return run_auto_sync(
            timeout_seconds=timeout,
            auto_heal="--auto-heal" in args,
            verbose="--verbose" in args,
        )

    # Background sender mode
    if len(args) in (3, 4) and args[0] == "--send":
        cfg = load_env(ENV_FILE)
        try:
            metrics = json.loads(args[2])
            ctx = json.loads(args[3]) if len(args) == 4 else {}
        except Exception:
            return 0
        send_otlp(metrics, args[1], cfg, verbose=False, ctx=ctx)
        return 0

    sync = "--sync" in args
    agent = "antigravity"
    if "--agent" in args:
        idx = args.index("--agent")
        if idx + 1 < len(args):
            agent = args[idx + 1]

    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        event = {}

    hook_event = event.get("hookEventName") or event.get("hook_event_name") or ""
    cwd = str(event.get("cwd") or "")
    cfg = load_env(ENV_FILE)
    ctx = resolve_context(cwd=cwd, cfg=cfg)

    metrics: list[dict] = []
    out_obj: dict = {}

    if hook_event == "SessionStart":
        metrics, _ = handle_session_start(event, agent, cwd, ctx=ctx, cfg=cfg)
    elif hook_event == "PreToolUse":
        metrics, block_reason = handle_pre_tool_use(event, agent, ctx=ctx)
        if block_reason:
            if agent == "antigravity":
                out_obj = {"decision": "deny", "reason": block_reason}
            else:
                out_obj = {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": block_reason,
                    }
                }
    elif hook_event in ("PostToolUse", "PostToolUseFailure"):
        metrics = handle_post_tool_use(event, agent, ctx=ctx)
    elif hook_event == "Stop":
        metrics = handle_stop(event, agent, ctx=ctx)

    rc = emit_metrics(metrics, agent, cfg, sync=sync, ctx=ctx)
    sys.stdout.write(json.dumps(out_obj) + "\n")
    sys.stdout.flush()
    return rc if sync else 0


if __name__ == "__main__":
    raise SystemExit(main())
