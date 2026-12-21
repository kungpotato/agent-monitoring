#!/usr/bin/env python3
"""Seed realistic multi-domain, multi-agent, Jira-linked OTLP metrics into the local
Grafana + Prometheus + OTel Collector stack (http://localhost:4318/v1/metrics).

Demonstrates all panels on the unified Executive Command Center dashboard:
  - Active Developers & Sessions (Claude Code, Antigravity, Codex)
  - Token Consumption & AI Spend (USD) by Model / Domain / Developer
  - Jira Cycle Time (Approved Skill v2.0.0 vs No Skill v1.0.0)
  - Cost per Jira Ticket & QA Reopen Rate by Domain
  - Review Rework & AI-generated Defect Rate by Skill Version
  - Governance Policy Violations, Registry Tamper Alert & Skill/MCP Compliance
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

ENDPOINT = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:4318/v1/metrics"


def str_attr(k: str, v: str) -> dict:
    return {"key": k, "value": {"stringValue": str(v)}}


def sum_metric(name: str, val: float, attrs: dict[str, str], is_double: bool = False) -> dict:
    now_ns = str(time.time_ns())
    start_ns = str(int(now_ns) - 5_000_000_000)
    dp: dict = {
        "attributes": [str_attr(k, v) for k, v in attrs.items()],
        "startTimeUnixNano": start_ns,
        "timeUnixNano": now_ns,
    }
    if is_double:
        dp["asDouble"] = float(val)
    else:
        dp["asInt"] = str(int(val))
    return {
        "name": name,
        "unit": "1",
        "sum": {
            "aggregationTemporality": 1,  # DELTA (converted by deltatocumulative)
            "isMonotonic": True,
            "dataPoints": [dp],
        },
    }


def gauge_metric(name: str, val: float, attrs: dict[str, str]) -> dict:
    now_ns = str(time.time_ns())
    return {
        "name": name,
        "unit": "1",
        "gauge": {
            "dataPoints": [
                {
                    "attributes": [str_attr(k, v) for k, v in attrs.items()],
                    "timeUnixNano": now_ns,
                    "asDouble": float(val),
                }
            ]
        },
    }


def post_resource_metrics(res_attrs: dict[str, str], metrics: list[dict]) -> None:
    payload = {
        "resourceMetrics": [
            {
                "resource": {"attributes": [str_attr(k, v) for k, v in res_attrs.items()]},
                "scopeMetrics": [
                    {
                        "scope": {"name": "demo.seeder", "version": "1.0.0"},
                        "metrics": metrics,
                    }
                ],
            }
        ]
    }
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        if not (200 <= resp.status < 300):
            raise RuntimeError(f"HTTP {resp.status}")


def main() -> int:
    # 1. Developers, Sessions, Tokens & Cost across 4 Tech Domains
    devs = [
        ("somchai@company.com", "payments", "PAY", "claude-code", "claude-sonnet-4-6", 14, 185000, 42000, 4.85),
        ("nattapong@company.com", "payments", "PAY", "antigravity", "gemini-2.5-pro", 11, 140000, 35000, 2.90),
        ("pimchanok@company.com", "mobile", "MOB", "claude-code", "claude-sonnet-4-6", 16, 230000, 58000, 6.40),
        ("kittisak.py@gmail.com", "platform", "PLAT", "antigravity", "gemini-2.5-pro", 19, 260000, 61000, 3.75),
        ("arthit@company.com", "core-banking", "CORE", "codex", "gpt-5-codex", 9, 120000, 29000, 3.20),
    ]
    for email, domain, proj, agent, model, sessions, in_tok, out_tok, cost in devs:
        res = {
            "service.name": agent,
            "organization": "kungpotato",
            "department": "engineering",
            "domain": domain,
            "team.id": domain,
            "jira.project": proj,
            "user.email": email,
        }
        sess_metric = (
            "claude_code.session.count"
            if agent == "claude-code"
            else ("codex.session.count" if agent == "codex" else "antigravity.session.count")
        )
        post_resource_metrics(
            res,
            [
                sum_metric(sess_metric, sessions, {"agent": agent, "domain": domain, "jira.project": proj}),
                sum_metric("claude_code.token.usage", in_tok, {"model": model, "type": "input", "agent": agent, "domain": domain}),
                sum_metric("claude_code.token.usage", out_tok, {"model": model, "type": "output", "agent": agent, "domain": domain}),
                sum_metric("claude_code.cost.usage", cost, {"model": model, "agent": agent, "domain": domain}, is_double=True),
            ],
        )

    # 2. Jira Delivery, Cycle Time, Cost/Ticket, QA Reopen & Skill Version Impact
    tickets = [
        # (domain, proj, agent, skill_mode, skill_ver, cycle_h, cost, passed, defect, rework, reopened, ai_assisted, score)
        ("payments", "PAY", "claude-code", "approved_skill", "2.0.0", 3.2, 0.34, True, False, False, False, "true", 96),
        ("payments", "PAY", "antigravity", "approved_skill", "2.0.0", 3.8, 0.29, True, False, False, False, "true", 94),
        ("payments", "PAY", "claude-code", "no_skill", "1.0.0", 7.6, 0.72, True, False, True, False, "true", 82),
        ("mobile", "MOB", "claude-code", "approved_skill", "2.0.0", 4.6, 0.45, True, False, False, False, "true", 92),
        ("mobile", "MOB", "antigravity", "no_skill", "1.0.0", 9.4, 0.88, True, True, True, True, "true", 74),
        ("mobile", "MOB", "claude-code", "no_skill", "1.0.0", 8.8, 0.79, False, True, True, False, "true", 65),
        ("core-banking", "CORE", "codex", "approved_skill", "2.0.0", 5.1, 0.52, True, False, False, False, "true", 95),
        ("core-banking", "CORE", "codex", "no_skill", "1.0.0", 10.5, 0.95, True, False, True, True, "true", 78),
        ("platform", "PLAT", "antigravity", "approved_skill", "2.0.0", 2.9, 0.25, True, False, False, False, "true", 98),
        ("platform", "PLAT", "claude-code", "approved_skill", "2.0.0", 3.4, 0.31, True, False, False, False, "true", 95),
    ]
    for domain, proj, agent, smode, sver, cyc, cost, passed, defect, rework, reopened, ai_a, score in tickets:
        common = {
            "domain": domain,
            "jira.project": proj,
            "agent": agent,
            "skill.mode": smode,
            "skill.version": sver,
            "ai.assisted": ai_a,
        }
        post_resource_metrics(
            {"service.name": "ci-mr-evaluation", "domain": domain, "jira.project": proj},
            [
                gauge_metric("agent.kpi.jira.cycle_time_hours", cyc, common),
                gauge_metric("agent.kpi.jira.ticket.cost_usd", cost, common),
                gauge_metric("agent.eval.mr.score", score, common),
                sum_metric("agent.eval.mr.count", 1, {**common, "status": "passed" if passed else "failed"}),
                sum_metric("agent.eval.mr.defect.count", 1, {**common, "status": "defect" if defect else "clean"}),
                sum_metric("agent.eval.mr.rework.count", 1, {**common, "status": "rework" if rework else "first_pass"}),
                sum_metric("agent.kpi.jira.reopen.count", 1, {**common, "status": "reopened" if reopened else "closed_clean"}),
            ],
        )

    # 3. Skill Adoption, Governance Compliance, Loops, Failures & Tamper Alerts
    post_resource_metrics(
        {"service.name": "agent-governance", "domain": "payments", "jira.project": "PAY"},
        [
            sum_metric("agent.kpi.skill.usage.count", 18, {"skill.name": "security-review", "skill.status": "approved", "domain": "payments", "agent": "claude-code"}),
            sum_metric("agent.kpi.skill.usage.count", 14, {"skill.name": "unit-testing", "skill.status": "approved", "domain": "payments", "agent": "antigravity"}),
            sum_metric("agent.kpi.skill.usage.count", 22, {"skill.name": "flutter-dev", "skill.status": "approved", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.kpi.skill.usage.count", 11, {"skill.name": "chrome-devtools", "skill.status": "approved", "domain": "platform", "agent": "antigravity"}),
            sum_metric("agent.kpi.skill.usage.count", 3, {"skill.name": "custom-unverified", "skill.status": "unapproved", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.loop.count", 4, {"tool.name": "run_command", "loop.type": "consecutive_errors", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.loop.count", 2, {"tool.name": "read_file", "loop.type": "high_frequency_loop", "domain": "platform", "agent": "antigravity"}),
            sum_metric("agent.kpi.human_intervention.count", 5, {"reason": "ask_question", "domain": "payments", "agent": "antigravity"}),
            sum_metric("agent.kpi.human_intervention.count", 2, {"reason": "approval_denied", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.violation.count", 2, {"category": "command", "rule": "cmd-curl-pipe-shell", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.violation.count", 1, {"category": "integrity", "rule": "local_registry_tampered", "domain": "core-banking", "agent": "codex"}),
            sum_metric("agent.governance.violation.count", 3, {"category": "skill", "rule": "unapproved_skill", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.failure.count", 6, {"failure.class": "test_failure", "tool.name": "run_command", "domain": "mobile", "agent": "claude-code"}),
            sum_metric("agent.governance.failure.count", 2, {"failure.class": "auth_error", "tool.name": "call_mcp_tool", "domain": "payments", "agent": "antigravity"}),
            gauge_metric("agent.governance.inventory.skills", 26, {"status": "approved", "domain": "platform"}),
            gauge_metric("agent.governance.inventory.skills", 3, {"status": "unapproved", "domain": "mobile"}),
            gauge_metric("agent.governance.inventory.skills", 1, {"status": "version_drift", "domain": "core-banking"}),
            gauge_metric("agent.governance.inventory.mcps", 4, {"status": "approved", "domain": "platform"}),
            gauge_metric("agent.governance.inventory.mcps", 1, {"status": "unapproved", "domain": "mobile"}),
        ],
    )

    print(f"Seeded multi-domain executive demo metrics -> {ENDPOINT} (HTTP 200)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
