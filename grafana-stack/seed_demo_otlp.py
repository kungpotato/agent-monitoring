#!/usr/bin/env python3
"""Seed realistic Service/Repo-attributed OTLP metrics into local Grafana Stack.

Demonstrates cross-domain developers working across multiple services/repos:
  - obd -> kyc (kyc-service), onboarding (onboarding-api)
  - tsl -> inno (inno-lab), trade (trade-engine)
  - cws -> fiat (fiat-gateway), crypto (crypto-wallet)
Notice `kittisak.py@gmail.com` works across BOTH `kyc-service` (obd/kyc) AND
`crypto-wallet` (cws/crypto) — metrics are attributed by Service/Repo!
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
                        "scope": {"name": "demo.seeder", "version": "1.2.0"},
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
    # 1. Developers working across multiple Services/Repos (attributed by service!)
    # Notice kittisak.py@gmail.com works in kyc-service (obd/kyc) AND crypto-wallet (cws/crypto)
    devs = [
        # (email, service, domain, squad, proj, agent, model, sessions, in_tok, out_tok, cost)
        ("kittisak.py@gmail.com", "kyc-service", "obd", "kyc", "KYC", "claude-code", "claude-sonnet-4-6", 10, 140000, 32000, 3.60),
        ("kittisak.py@gmail.com", "crypto-wallet", "cws", "crypto", "CRYPTO", "antigravity", "gemini-2.5-pro", 8, 115000, 26000, 2.10),
        ("somchai@company.com", "kyc-service", "obd", "kyc", "KYC", "claude-code", "claude-sonnet-4-6", 12, 165000, 38000, 4.20),
        ("nida@company.com", "onboarding-api", "obd", "onboarding", "ONB", "antigravity", "gemini-2.5-pro", 18, 240000, 55000, 3.40),
        ("pim@company.com", "inno-lab", "tsl", "inno", "INNO", "antigravity", "gemini-2.5-pro", 14, 180000, 41000, 2.85),
        ("ton@company.com", "trade-engine", "tsl", "trade", "TRADE", "claude-code", "claude-sonnet-4-6", 20, 290000, 68000, 7.20),
        ("ploy@company.com", "fiat-gateway", "cws", "fiat", "FIAT", "claude-code", "claude-sonnet-4-6", 12, 160000, 36000, 4.15),
        ("bank@company.com", "crypto-custody", "cws", "crypto", "CRYPTO", "codex", "gpt-5-codex", 11, 145000, 33000, 3.60),
    ]
    for email, service, domain, squad, proj, agent, model, sessions, in_tok, out_tok, cost in devs:
        res = {
            "service.name": agent,
            "service": service,
            "organization": "kungpotato",
            "department": "engineering",
            "domain": domain,
            "squad": squad,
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
                sum_metric(sess_metric, sessions, {"agent": agent, "service": service, "domain": domain, "squad": squad, "jira.project": proj}),
                sum_metric("claude_code.token.usage", in_tok, {"model": model, "type": "input", "agent": agent, "service": service, "domain": domain, "squad": squad}),
                sum_metric("claude_code.token.usage", out_tok, {"model": model, "type": "output", "agent": agent, "service": service, "domain": domain, "squad": squad}),
                sum_metric("claude_code.cost.usage", cost, {"model": model, "agent": agent, "service": service, "domain": domain, "squad": squad}, is_double=True),
            ],
        )

    # 2. Jira Delivery, Cycle Time, Cost/Ticket, QA Reopen & Skill Version Impact by Service
    tickets = [
        # (service, domain, squad, proj, agent, skill_mode, skill_ver, cycle_h, cost, passed, defect, rework, reopened, ai_a, score)
        ("kyc-service", "obd", "kyc", "KYC", "claude-code", "approved_skill", "2.0.0", 3.4, 0.36, True, False, False, False, "true", 96),
        ("kyc-service", "obd", "kyc", "KYC", "claude-code", "no_skill", "1.0.0", 7.8, 0.75, True, False, True, False, "true", 81),
        ("onboarding-api", "obd", "onboarding", "ONB", "antigravity", "approved_skill", "2.0.0", 3.1, 0.28, True, False, False, False, "true", 95),
        ("onboarding-api", "obd", "onboarding", "ONB", "antigravity", "no_skill", "1.0.0", 8.2, 0.69, True, True, True, True, "true", 74),
        ("inno-lab", "tsl", "inno", "INNO", "antigravity", "approved_skill", "2.0.0", 2.8, 0.24, True, False, False, False, "true", 97),
        ("trade-engine", "tsl", "trade", "TRADE", "claude-code", "approved_skill", "2.0.0", 4.5, 0.48, True, False, False, False, "true", 94),
        ("trade-engine", "tsl", "trade", "TRADE", "claude-code", "no_skill", "1.0.0", 9.6, 0.92, False, True, True, True, "true", 68),
        ("fiat-gateway", "cws", "fiat", "FIAT", "claude-code", "approved_skill", "2.0.0", 3.9, 0.41, True, False, False, False, "true", 95),
        ("crypto-wallet", "cws", "crypto", "CRYPTO", "antigravity", "approved_skill", "2.0.0", 4.2, 0.39, True, False, False, False, "true", 95),
        ("crypto-custody", "cws", "crypto", "CRYPTO", "codex", "no_skill", "1.0.0", 10.2, 0.96, True, False, True, False, "true", 79),
    ]
    for service, domain, squad, proj, agent, smode, sver, cyc, cost, passed, defect, rework, reopened, ai_a, score in tickets:
        common = {
            "service": service,
            "domain": domain,
            "squad": squad,
            "jira.project": proj,
            "agent": agent,
            "skill.mode": smode,
            "skill.version": sver,
            "ai.assisted": ai_a,
        }
        post_resource_metrics(
            {"service.name": "ci-mr-evaluation", "service": service, "domain": domain, "squad": squad, "jira.project": proj},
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

    # 3. Skill Adoption, Governance Compliance, Loops, Failures & Tamper Alerts by Service
    gov_batches = [
        (
            "kyc-service", "obd", "kyc", "KYC",
            [
                sum_metric("agent.kpi.skill.usage.count", 19, {"skill.name": "kyc-compliance", "skill.status": "approved", "service": "kyc-service", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                sum_metric("agent.kpi.skill.usage.count", 14, {"skill.name": "security-review", "skill.status": "approved", "service": "kyc-service", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                sum_metric("agent.kpi.human_intervention.count", 3, {"reason": "ask_question", "service": "kyc-service", "domain": "obd", "squad": "kyc", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 12, {"status": "approved", "service": "kyc-service", "domain": "obd", "squad": "kyc"}),
                gauge_metric("agent.governance.inventory.mcps", 2, {"status": "approved", "service": "kyc-service", "domain": "obd", "squad": "kyc"}),
            ],
        ),
        (
            "onboarding-api", "obd", "onboarding", "ONB",
            [
                sum_metric("agent.kpi.skill.usage.count", 21, {"skill.name": "flutter-dev", "skill.status": "approved", "service": "onboarding-api", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                sum_metric("agent.kpi.skill.usage.count", 2, {"skill.name": "custom-unverified", "skill.status": "unapproved", "service": "onboarding-api", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                sum_metric("agent.governance.violation.count", 2, {"category": "skill", "rule": "unapproved_skill", "service": "onboarding-api", "domain": "obd", "squad": "onboarding", "agent": "antigravity"}),
                gauge_metric("agent.governance.inventory.skills", 10, {"status": "approved", "service": "onboarding-api", "domain": "obd", "squad": "onboarding"}),
                gauge_metric("agent.governance.inventory.skills", 2, {"status": "unapproved", "service": "onboarding-api", "domain": "obd", "squad": "onboarding"}),
            ],
        ),
        (
            "inno-lab", "tsl", "inno", "INNO",
            [
                sum_metric("agent.kpi.skill.usage.count", 16, {"skill.name": "rapid-prototype", "skill.status": "approved", "service": "inno-lab", "domain": "tsl", "squad": "inno", "agent": "antigravity"}),
                sum_metric("agent.governance.loop.count", 2, {"tool.name": "read_file", "loop.type": "high_frequency_loop", "service": "inno-lab", "domain": "tsl", "squad": "inno", "agent": "antigravity"}),
                gauge_metric("agent.governance.inventory.skills", 9, {"status": "approved", "service": "inno-lab", "domain": "tsl", "squad": "inno"}),
            ],
        ),
        (
            "trade-engine", "tsl", "trade", "TRADE",
            [
                sum_metric("agent.kpi.skill.usage.count", 24, {"skill.name": "order-matching-test", "skill.status": "approved", "service": "trade-engine", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.loop.count", 4, {"tool.name": "run_command", "loop.type": "consecutive_errors", "service": "trade-engine", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.kpi.human_intervention.count", 2, {"reason": "approval_denied", "service": "trade-engine", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.violation.count", 2, {"category": "command", "rule": "cmd-curl-pipe-shell", "service": "trade-engine", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                sum_metric("agent.governance.failure.count", 5, {"failure.class": "test_failure", "tool.name": "run_command", "service": "trade-engine", "domain": "tsl", "squad": "trade", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 11, {"status": "approved", "service": "trade-engine", "domain": "tsl", "squad": "trade"}),
                gauge_metric("agent.governance.inventory.mcps", 2, {"status": "approved", "service": "trade-engine", "domain": "tsl", "squad": "trade"}),
            ],
        ),
        (
            "fiat-gateway", "cws", "fiat", "FIAT",
            [
                sum_metric("agent.kpi.skill.usage.count", 15, {"skill.name": "payment-rails-test", "skill.status": "approved", "service": "fiat-gateway", "domain": "cws", "squad": "fiat", "agent": "claude-code"}),
                sum_metric("agent.governance.failure.count", 2, {"failure.class": "auth_error", "tool.name": "call_mcp_tool", "service": "fiat-gateway", "domain": "cws", "squad": "fiat", "agent": "claude-code"}),
                gauge_metric("agent.governance.inventory.skills", 8, {"status": "approved", "service": "fiat-gateway", "domain": "cws", "squad": "fiat"}),
            ],
        ),
        (
            "crypto-wallet", "cws", "crypto", "CRYPTO",
            [
                sum_metric("agent.kpi.skill.usage.count", 17, {"skill.name": "smart-contract-audit", "skill.status": "approved", "service": "crypto-wallet", "domain": "cws", "squad": "crypto", "agent": "antigravity"}),
                sum_metric("agent.governance.violation.count", 1, {"category": "integrity", "rule": "local_registry_tampered", "service": "crypto-wallet", "domain": "cws", "squad": "crypto", "agent": "antigravity"}),
                gauge_metric("agent.governance.inventory.skills", 9, {"status": "approved", "service": "crypto-wallet", "domain": "cws", "squad": "crypto"}),
                gauge_metric("agent.governance.inventory.skills", 1, {"status": "version_drift", "service": "crypto-wallet", "domain": "cws", "squad": "crypto"}),
                gauge_metric("agent.governance.inventory.mcps", 1, {"status": "unapproved", "service": "crypto-wallet", "domain": "cws", "squad": "crypto"}),
            ],
        ),
    ]
    for service, domain, squad, proj, mlist in gov_batches:
        post_resource_metrics(
            {"service.name": "agent-governance", "service": service, "domain": domain, "squad": squad, "jira.project": proj},
            mlist,
        )

    print(f"Seeded service-attributed metrics (7 services across OBD/TSL/CWS, incl. cross-domain dev) -> {ENDPOINT} (HTTP 200)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
