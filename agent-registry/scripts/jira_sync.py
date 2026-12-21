#!/usr/bin/env python3
"""Jira Ticket Outcome & Cycle-Time Exporter -> OpenTelemetry OTLP Metrics.

Use from Jira Automation Webhooks, scheduled CI jobs, or CLI when a Jira ticket
transitions to Done / Closed or Reopened (QA Bug):
  - Emits `agent.kpi.jira.cycle_time_hours` (Approved Skill vs Baseline by Domain)
  - Emits `agent.kpi.jira.reopen.count` (QA Reopen / Bug Rate: AI-assisted vs Baseline)
  - Emits `agent.kpi.jira.ticket.cost_usd` (AI Cost per Jira Ticket by Domain)

Examples:
  # Single ticket closed cleanly with Approved Skill
  python3 scripts/jira_sync.py \
    --jira-key PAY-1234 --domain payments --agent claude-code \
    --skill-mode approved_skill --skill-version 1.2.0 \
    --cycle-time-hours 4.5 --cost-usd 0.42 --ai-assisted

  # Ticket reopened by QA
  python3 scripts/jira_sync.py \
    --jira-key PAY-1235 --domain payments --agent claude-code \
    --reopened --ai-assisted

  # Ingest Jira Automation Webhook JSON from stdin
  cat jira_webhook.json | python3 scripts/jira_sync.py --from-webhook
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from git_jira_context import resolve_context  # noqa: E402

ENV_FILE = Path.home() / ".gemini" / "config" / "scripts" / ".env.otel"


def load_env_file(path: Path) -> dict[str, str]:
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


def parse_iso_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    s = raw.strip().replace("Z", "+00:00")
    # Jira timestamps often look like 2026-12-20T10:15:00.000+0700 (no colon in tz)
    if len(s) >= 5 and s[-5] in ("+", "-") and s[-4:].isdigit():
        s = s[:-2] + ":" + s[-2:]
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def parse_webhook_payload(data: dict) -> dict:
    issue = data.get("issue") or data
    fields = issue.get("fields") or {}
    key = str(issue.get("key") or "")
    status_name = str((fields.get("status") or {}).get("name") or "").lower()
    labels = [str(x).lower() for x in (fields.get("labels") or [])]

    reopened = any(k in status_name for k in ("reopen", "bug", "rejected")) or ("ai-reopened" in labels)
    ai_assisted = any(l.startswith("ai-") or l in ("claude-code", "antigravity", "codex") for l in labels)
    skill_mode = "approved_skill" if "approved-skill" in labels else ("unapproved_skill" if "unapproved-skill" in labels else "no_skill")

    created_dt = parse_iso_dt(str(fields.get("created") or ""))
    resolved_dt = parse_iso_dt(str(fields.get("resolutiondate") or fields.get("updated") or ""))
    cycle_hours: float | None = None
    if created_dt and resolved_dt and resolved_dt >= created_dt:
        cycle_hours = round((resolved_dt - created_dt).total_seconds() / 3600.0, 2)

    return {
        "jira_key": key,
        "reopened": reopened,
        "ai_assisted": ai_assisted,
        "skill_mode": skill_mode,
        "cycle_time_hours": cycle_hours,
    }


def push_to_otlp(
    metrics: list[dict],
    service: str,
    domain: str,
    squad: str,
    jira_key: str,
    jira_project: str,
    agent: str,
) -> int:
    cfg = load_env_file(ENV_FILE)
    endpoint = os.environ.get(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
        cfg.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "http://localhost:4318/v1/metrics"),
    )
    api_key = os.environ.get("OTEL_METRICS_API_KEY", cfg.get("OTEL_METRICS_API_KEY", ""))
    if not endpoint:
        print("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT not set; skipping push.", file=sys.stderr)
        return 1

    payload = {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "jira-delivery-sync"}},
                        {"key": "service", "value": {"stringValue": service}},
                        {"key": "domain", "value": {"stringValue": domain}},
                        {"key": "squad", "value": {"stringValue": squad}},
                        {"key": "team.id", "value": {"stringValue": squad}},
                        {"key": "jira.project", "value": {"stringValue": jira_project}},
                        {"key": "jira.key", "value": {"stringValue": jira_key or "UNLINKED"}},
                        {"key": "agent.client", "value": {"stringValue": agent}},
                    ]
                },
                "scopeMetrics": [
                    {
                        "scope": {"name": "agent.jira", "version": "1.0.0"},
                        "metrics": metrics,
                    }
                ],
            }
        ]
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"Jira OTLP push: HTTP {resp.status}")
            return 0 if 200 <= resp.status < 300 else 1
    except urllib.error.HTTPError as e:
        print(f"OTLP error HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-webhook", action="store_true", help="Read Jira Automation Webhook JSON from stdin")
    ap.add_argument("--jira-key", default="")
    ap.add_argument("--service", default="", help="Service / Repo name (auto-maps to domain & squad via domains.json)")
    ap.add_argument("--domain", default="")
    ap.add_argument("--squad", default="")
    ap.add_argument("--agent", default="claude-code")
    ap.add_argument("--skill-mode", choices=["approved_skill", "unapproved_skill", "no_skill"], default="approved_skill")
    ap.add_argument("--skill-version", default="1.0.0")
    ap.add_argument("--cycle-time-hours", type=float, default=None)
    ap.add_argument("--cost-usd", type=float, default=None)
    ap.add_argument("--reopened", action="store_true")
    ap.add_argument("--ai-assisted", action="store_true")
    args = ap.parse_args()

    jira_key = args.jira_key
    cycle_hours = args.cycle_time_hours
    reopened = args.reopened
    ai_assisted = args.ai_assisted
    skill_mode = args.skill_mode

    if args.from_webhook:
        raw = sys.stdin.read()
        parsed = parse_webhook_payload(json.loads(raw) if raw.strip() else {})
        jira_key = jira_key or parsed["jira_key"]
        if cycle_hours is None:
            cycle_hours = parsed["cycle_time_hours"]
        reopened = reopened or parsed["reopened"]
        ai_assisted = ai_assisted or parsed["ai_assisted"]
        if parsed["skill_mode"] != "no_skill":
            skill_mode = parsed["skill_mode"]

    ctx = resolve_context(
        explicit_domain=args.domain,
        explicit_squad=args.squad,
        explicit_service=args.service,
        explicit_jira_key=jira_key,
    )
    service = ctx["service"]
    domain = ctx["domain"]
    squad = ctx["squad"]
    jira_key = ctx["jira_key"]
    jira_project = ctx["jira_project"]

    now_ns = str(time.time_ns())
    start_ns = str(int(now_ns) - 1_000_000)

    def attrs_list(d: dict[str, str]) -> list[dict]:
        return [{"key": k, "value": {"stringValue": str(v)}} for k, v in d.items()]

    common = {
        "service": service,
        "domain": domain,
        "squad": squad,
        "jira.project": jira_project,
        "agent": args.agent,
        "skill.mode": skill_mode,
        "skill.version": args.skill_version,
        "ai.assisted": "true" if ai_assisted else "false",
    }

    metrics: list[dict] = [
        {
            "name": "agent.kpi.jira.reopen.count",
            "description": "Jira ticket outcome count (reopened vs closed_clean)",
            "unit": "1",
            "sum": {
                "aggregationTemporality": 1,
                "isMonotonic": True,
                "dataPoints": [
                    {
                        "attributes": attrs_list({**common, "status": "reopened" if reopened else "closed_clean"}),
                        "startTimeUnixNano": start_ns,
                        "timeUnixNano": now_ns,
                        "asInt": "1",
                    }
                ],
            },
        }
    ]

    if cycle_hours is not None:
        metrics.append(
            {
                "name": "agent.kpi.jira.cycle_time_hours",
                "description": "Jira ticket cycle time in hours by domain and skill mode",
                "unit": "h",
                "gauge": {
                    "dataPoints": [
                        {
                            "attributes": attrs_list(common),
                            "timeUnixNano": now_ns,
                            "asDouble": float(cycle_hours),
                        }
                    ]
                },
            }
        )

    if args.cost_usd is not None:
        metrics.append(
            {
                "name": "agent.kpi.jira.ticket.cost_usd",
                "description": "AI cost per Jira ticket in USD by domain",
                "unit": "USD",
                "gauge": {
                    "dataPoints": [
                        {
                            "attributes": attrs_list(common),
                            "timeUnixNano": now_ns,
                            "asDouble": float(args.cost_usd),
                        }
                    ]
                },
            }
        )

    summary = {
        "service": service,
        "domain": domain,
        "squad": squad,
        "jira_key": jira_key,
        "jira_project": jira_project,
        "agent": args.agent,
        "skill_mode": skill_mode,
        "skill_version": args.skill_version,
        "ai_assisted": ai_assisted,
        "reopened": reopened,
        "cycle_time_hours": cycle_hours,
        "cost_usd": args.cost_usd,
    }
    print(json.dumps(summary, indent=2))
    return push_to_otlp(metrics, service, domain, squad, jira_key, jira_project, args.agent)


if __name__ == "__main__":
    raise SystemExit(main())
