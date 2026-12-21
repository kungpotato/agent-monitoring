#!/usr/bin/env python3
"""Seed realistic OTLP metrics for company Domains & Squads into local Grafana Stack:
  - obd -> kyc, onboarding
  - tsl -> inno, trade
  - cws -> fiat, crypto
"""

from __future__ import annotations

import json
import sys
import time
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
            "aggregationTemporality": 1,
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
                        "scope": {"name": "demo.seeder", "version": "1.1.0"},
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
    # 1. Developers, Sessions, Tokens & Cost across all 3 Domains & 6 Squads
    devs = [
        # (email, domain, squad, jira_project, agent, model, sessions, in_tok, out_tok, cost)
        ("somchai.kyc@company.com", "obd", "kyc", "KYC", "claude-code", "claude-sonnet-4-6", 15, 210000, 48000, 5.10),
        ("nida.onb@company.com", "obd", "onboarding", "ONB", "antigravity", "gemini-2.5-pro", 18, 240000, 55000, 3.40),
        ("pim.inno@company.com", "tsl", "inno", "INNO", "antigravity", "gemini-2.5-pro", 14, 180000, 41000, 2.85),
        ("ton.trade@company.com", "tsl", "trade", "TRADE", "claude-code", "claude-sonnet-4-6", 20, 290000, 68000, 7.20),
        ("ploy.fiat@company.com", "cws", "fiat", "FIAT", "claude-code", "claude-sonnet-4-6", 12, 160000, 36000, 4.15),
        ("bank.crypto@company.com", "cws", "crypto", "CRYPTO", "codex", "gpt-5-codex", 11, 145000, 33000, 3.60),
    ]
    for email, domain, squad, proj, agent, model, sessions, in_tok, out_tok, cost in devs:
        res = {
            "service.name": agent,
            "organization": "kungpotato",
            "department": "engineering",
            "domain": domain,
            "squad": squad,
            "team.id": squad,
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
                sum_metric(sess_metric, sessions, {"agent": agent, "domain": domain, "squad": squad, "jira.project": proj}),
                sum_metric("claude_code.token.usage", in_tok, {"model": model, "type": "input", "agent": agent, "domain": domain, "squad": squad}),
                sum_metric("claude_code.token.usage", out_tok, {"model": model, "type": "output", "agent": agent, "domain": domain, "squad": squad}),
                sum_metric("claude_code.cost.usage", cost, {"model": model, "agent": agent, "domain": domain, "squad": squad}, is_double=True),
            ],
        )

    # 2. Jira Delivery, Cycle Time, Cost/Ticket, QA Reopen & Skill Version Impact
    tickets = [
        # (domain, squad, proj, agent, skill_mode, skill_ver, cycle_h, cost, passed, defect, rework, reopened, ai_a, score)
        ("obd", "kyc", "KYC", "claude-code", "approved_skill", "2.0.0", 3.4, 0.36, True, False, False, False, "true", 96),
        ("obd", "kyc", "KYC", "claude-code", "no_skill", "1.0.0", 7.8, 0.75, True, False, True, False, "true", 81),
        ("obd", "onboarding", "ONB", "antigravity", "approved_skill", "2.0.0", 3.1, 0.28, True, False, False, False, "true", 95),
        ("obd", "onboarding", "ONB", "antigravity", "no_skill", "1.0.0", 8.2, 0.69, True, True, True, True, "true", 74),
        ("tsl", "inno", "INNO", "antigravity", "approved_skill", "2.0.0", 2.8, 0.24, True, False, False, False, "true", 97),
        ("tsl", "trade", "TRADE", "claude-code", "approved_skill", "2.0.0", 4.5, 0.48, True, False, False, False, "true", 94),
        ("tsl", "trade", "TRADE", "claude-code", "no_skill", "1.0.0", 9.6, 0.92, False, True, True, True, "true", 68),
        ("cws", "fiat", "FIAT", "claude-code", "approved_skill", "2.0.0", 3.9, 0.41, True, False, False, False, "true", 95),
        ("cws", "crypto", "CRYPTO", "codex", "approved_skill", "2.0.0", 4.8, 0.50, True, False, False, False, "true", 93),
        ("cws", "crypto", "CRYPTO", "codex", "no_skill", "1.0.0", 10.2, 0.96, True, False, True, False, "true", 79),
    ]
    for domain, squad, proj, agent, smode, sver, cyc, cost, passed, defect, rework, reopened, ai_a, score in tickets:
        common = {
            "domain": domain,
            "squad": squad,
            "jira.project": proj,
            "agent": agent,
            "skill.mode": smode,
            "skill.version": sver,
            "ai.assisted": ai_a,
        }
        post_resource_metrics(
            {"service.name": "ci-mr-evaluation", "domain": domain, "squad": squad, "jira.project": proj},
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

    # 3. Skill Adoption, Governance Compliance, Loops, Failures & Tamper Alerts (per Domain/Squad)
    gov_batches = [
        (
            "obd", "kyc", "KYC",
            [
                sum_metric("agent.kpi.skill.usage.count", 19, {"skill.name": "kyc-compliance", "skill.status": "approved", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                sum_metric("agent.kpi.skill.usage.count", 14, {"skill.name": "security-review", "skill.status": "approved", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                sum_metric("agent.kpi.human_intervention.count", 3, {"reason": "ask_question", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 12, {"status": "approved", "domain": "obd", "squad": "kyc"}),
                gauge_metric("agent.governance.inventory.mcps", 2, {"status": "approved", "domain": "obd", "squad": "kyc"}),
            ],
        ),
        (
            "obd", "onboarding", "ONB",
            [
                sum_metric("agent.kpi.skill.usage.count", 21, {"skill.name": "flutter-dev", "skill.status": "approved", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                sum_metric("agent.kpi.skill.usage.count", 2, {"skill.name": "custom-unverified", "skill.status": "unapproved", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                sum_metric("agent.governance.violation.count", 2, {"category": "skill", "rule": "unapproved_skill", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                gauge_metric("agent.governance.inventory.skills", 10, {"status": "approved", "domain": "obd", "squad": "onboarding"}),
                gauge_metric("agent.governance.inventory.skills", 2, {"status": "unapproved", "domain": "obd", "squad": "onboarding"}),
            ],
        ),
        (
            "tsl", "inno", "INNO",
            [
                sum_metric("agent.kpi.skill.usage.count", 16, {"skill.name": "rapid-prototype", "skill.status": "approved", "domain": "tsl", "squad": "inno", "agent": "antigravity"}),
                sum_metric("agent.governance.loop.count", 2, {"tool.name": "read_file", "loop.type": "high_frequency_loop", "domain": "tsl", "squad": "inno", "agent": "antigravity"}),
                gauge_metric("agent.governance.inventory.skills", 9, {"status": "approved", "domain": "tsl", "squad": "inno"}),
            ],
        ),
        (
            "tsl", "trade", "TRADE",
            [
                sum_metric("agent.kpi.skill.usage.count", 24, {"skill.name": "order-matching-test", "skill.status": "approved", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.loop.count", 4, {"tool.name": "run_command", "loop.type": "consecutive_errors", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.kpi.human_intervention.count", 2, {"reason": "approval_denied", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.violation.count", 2, {"category": "command", "rule": "cmd-curl-pipe-shell", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.failure.count", 5, {"failure.class": "test_failure", "tool.name": "run_command", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 11, {"status": "approved", "domain": "tsl", "squad": "trade"}),
                gauge_metric("agent.governance.inventory.mcps", 2, {"status": "approved", "domain": "tsl", "squad": "trade"}),
            ],
        ),
        (
            "cws", "fiat", "FIAT",
            [
                sum_metric("agent.kpi.skill.usage.count", 15, {"skill.name": "payment-rails-test", "skill.status": "approved", "domain": "cws", "squad": "fiat", "agent": "claude-code"}),
                sum_metric("agent.governance.failure.count", 2, {"failure.class": "auth_error", "tool.name": "call_mcp_tool", "domain": "cws", "squad": "fiat", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 8, {"status": "approved", "domain": "cws", "squad": "fiat"}),
            ],
        ),
        (
            "cws", "crypto", "CRYPTO",
            [
                sum_metric("agent.kpi.skill.usage.count", 17, {"skill.name": "smart-contract-audit", "skill.status": "approved", "domain": "cws", "squad": "crypto", "agent": "codex"}),
                sum_metric("agent.governance.violation.count", 1, {"category": "integrity", "rule": "local_registry_tampered", "domain": "cws", "squad": "crypto", "agent": "codex"}),
                gauge_metric("agent.governance.inventory.skills", 9, {"status": "approved", "domain": "cws", "squad": "crypto"}),
                gauge_metric("agent.governance.inventory.skills", 1, {"status": "version_drift", "domain": "cws", "squad": "crypto"}),
                gauge_metric("agent.governance.inventory.mcps", 1, {"status": "unapproved", "domain": "cws", "squad": "crypto"}),
            ],
        ),
    ]
    for domain, squad, proj, mlist in gov_batches:
        post_resource_metrics(
            {"service.name": "agent-governance", "domain": domain, "squad": squad, "jira.project": proj},
            mlist,
        )

    print(f"Seeded OBD (kyc, onboarding) · TSL (inno, trade) · CWS (fiat, crypto) metrics -> {ENDPOINT} (HTTP 200)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
