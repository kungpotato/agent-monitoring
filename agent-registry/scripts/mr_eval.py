#!/usr/bin/env python3
"""CI/CD Pull Request / Merge Request Evaluation -> OpenTelemetry OTLP Metrics.

Evaluates code quality, security findings, acceptance criteria, Jira cycle time,
and cost efficiency, then pushes OTLP metrics to your OTel Collector / Grafana stack.
"""

from __future__ import annotations

import argparse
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


def estimate_branch_cycle_hours(base_ref: str) -> float | None:
    """Estimate cycle time (hours) from first commit on branch to now."""
    try:
        out = subprocess.check_output(
            ["git", "log", "--reverse", "--format=%ct", f"{base_ref}..HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if not out:
            return None
        first_ts = int(out.splitlines()[0].strip())
        hours = max(0.05, (time.time() - first_ts) / 3600.0)
        return round(hours, 2)
    except Exception:
        return None


def get_diff_stats(base_ref: str) -> tuple[int, int, int, int]:
    try:
        out = subprocess.check_output(
            ["git", "diff", "--numstat", f"{base_ref}...HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return 0, 0, 0, 0

    files, test_files, added, deleted = 0, 0, 0, 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        files += 1
        a, d, fname = parts[0], parts[1], parts[2]
        if a.isdigit():
            added += int(a)
        if d.isdigit():
            deleted += int(d)
        if re.search(r"(test|spec|_test\.|\.test\.|\.spec\.)", fname, re.IGNORECASE):
            test_files += 1
    return files, test_files, added, deleted


def parse_ac_checklist(pr_body: str) -> tuple[int, int]:
    checked = len(re.findall(r"^\s*[-*]\s*\[[xX]\]", pr_body, re.MULTILINE))
    unchecked = len(re.findall(r"^\s*[-*]\s*\[ \]", pr_body, re.MULTILINE))
    return checked, checked + unchecked


def compute_score(
    tests_passed: bool,
    lint_passed: bool,
    files: int,
    test_files: int,
    ac_checked: int,
    ac_total: int,
    security_findings: int,
) -> int:
    score = 0
    if tests_passed:
        score += 35
    if lint_passed:
        score += 15
    if files == 0 or test_files > 0:
        score += 15
    if ac_total == 0:
        score += 10
    else:
        score += int(round(20 * (ac_checked / ac_total)))
    # Security score: 15 pts if 0 findings, -5 pts per finding
    score += max(0, 15 - (security_findings * 5))
    return min(100, score)


def push_to_otlp(
    metrics: list[dict],
    repo: str,
    service: str,
    pr_num: str,
    author: str,
    agent: str,
    team: str,
    domain: str,
    squad: str,
    jira_key: str,
    jira_project: str,
) -> int:
    endpoint = os.environ.get(
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
        "http://localhost:4318/v1/metrics",
    )
    api_key = os.environ.get("OTEL_METRICS_API_KEY", "")
    if not endpoint:
        print("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT not set; skipping push.", file=sys.stderr)
        return 0

    payload = {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "ci-mr-evaluation"}},
                        {"key": "repository", "value": {"stringValue": repo}},
                        {"key": "service", "value": {"stringValue": service}},
                        {"key": "pr.number", "value": {"stringValue": pr_num}},
                        {"key": "user.id", "value": {"stringValue": author}},
                        {"key": "team.id", "value": {"stringValue": team}},
                        {"key": "domain", "value": {"stringValue": domain}},
                        {"key": "squad", "value": {"stringValue": squad}},
                        {"key": "jira.project", "value": {"stringValue": jira_project}},
                        {"key": "jira.key", "value": {"stringValue": jira_key or "UNLINKED"}},
                        {"key": "agent.client", "value": {"stringValue": agent}},
                    ]
                },
                "scopeMetrics": [
                    {
                        "scope": {"name": "agent.eval", "version": "1.2.0"},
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
            print(f"OTLP push: HTTP {resp.status}")
            return 0 if 200 <= resp.status < 300 else 1
    except urllib.error.HTTPError as e:
        print(f"OTLP error HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-ref", default="origin/main")
    ap.add_argument("--tests-passed", action="store_true")
    ap.add_argument("--lint-passed", action="store_true")
    ap.add_argument("--security-findings", type=int, default=0)
    ap.add_argument("--defects", type=int, default=0, help="Number of defects/regressions found in AI-generated code")
    ap.add_argument("--review-rework-commits", type=int, default=0, help="Number of rework commits pushed after code review")
    ap.add_argument("--cost-usd", type=float, default=None, help="Estimated AI token cost (USD) for this task/MR")
    ap.add_argument("--cycle-time-hours", type=float, default=None, help="Jira/branch cycle time in hours (auto-estimated if omitted)")
    ap.add_argument("--jira-key", default=os.environ.get("JIRA_ISSUE_KEY", ""), help="Explicit Jira issue key (auto-extracted from branch/commits/PR if omitted)")
    ap.add_argument("--jira-reopened", action="store_true", help="Flag if this Jira ticket was reopened by QA")
    ap.add_argument("--domain", default=os.environ.get("DOMAIN_ID", ""), help="Tech Domain (obd, tsl, cws; auto-resolved from repo/service if omitted)")
    ap.add_argument("--squad", default=os.environ.get("SQUAD_ID", ""), help="Squad (kyc, onboarding, inno, trade, fiat, crypto; auto-resolved from repo/service if omitted)")
    ap.add_argument("--service", default=os.environ.get("SERVICE_NAME", ""), help="Service / Repo name (auto-detected from git remote or --repo if omitted)")
    ap.add_argument("--branch", default=os.environ.get("GIT_BRANCH", ""), help="Git branch name (auto-detected if omitted)")
    ap.add_argument("--skill-mode", choices=["approved_skill", "unapproved_skill", "no_skill"], default=os.environ.get("SKILL_MODE", "approved_skill"))
    ap.add_argument("--skill-version", default=os.environ.get("SKILL_VERSION", "1.0.0"), help="Skill registry version used for this MR")
    ap.add_argument("--pr-title", default=os.environ.get("PR_TITLE", ""))
    ap.add_argument("--pr-body", default=os.environ.get("PR_BODY", ""))
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", os.environ.get("CI_PROJECT_PATH", "local")))
    ap.add_argument("--pr-number", default=os.environ.get("PR_NUMBER", os.environ.get("CI_MERGE_REQUEST_IID", "0")))
    ap.add_argument("--author", default=os.environ.get("GITHUB_ACTOR", os.environ.get("GITLAB_USER_LOGIN", "kittisak")))
    ap.add_argument("--team", default=os.environ.get("TEAM_ID", "platform"))
    ap.add_argument("--agent", default=os.environ.get("CODING_AGENT", "claude-code"))
    ap.add_argument("--min-score", type=int, default=70)
    args = ap.parse_args()

    ctx = resolve_context(
        cwd=os.getcwd(),
        explicit_domain=args.domain,
        explicit_squad=args.squad,
        explicit_service=args.service or (args.repo if args.repo != "local" else ""),
        explicit_jira_key=args.jira_key,
        git_branch=args.branch,
        extra_texts=[args.pr_title, args.pr_body],
        include_commits=True,
    )
    service = ctx["service"]
    domain = ctx["domain"]
    squad = ctx["squad"]
    jira_key = ctx["jira_key"]
    jira_project = ctx["jira_project"]
    cycle_hours = args.cycle_time_hours if args.cycle_time_hours is not None else estimate_branch_cycle_hours(args.base_ref)
    ai_assisted = "false" if args.agent in ("human", "human-or-unknown", "none") else "true"

    files, test_files, added, deleted = get_diff_stats(args.base_ref)
    ac_checked, ac_total = parse_ac_checklist(args.pr_body)
    score = compute_score(
        args.tests_passed,
        args.lint_passed,
        files,
        test_files,
        ac_checked,
        ac_total,
        args.security_findings,
    )
    passed = score >= args.min_score and args.tests_passed and args.security_findings == 0

    now_ns = str(time.time_ns())
    start_ns = str(int(now_ns) - 1_000_000)

    base_attrs = {
        "agent": args.agent,
        "service": service,
        "domain": domain,
        "squad": squad,
        "jira.project": jira_project,
        "skill.mode": args.skill_mode,
        "skill.version": args.skill_version,
    }

    def gauge(name: str, val: float, extra_attrs: dict[str, str] | None = None) -> dict:
        merged = {**base_attrs, **(extra_attrs or {})}
        dp: dict = {
            "timeUnixNano": now_ns,
            "asDouble": float(val),
            "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in merged.items()],
        }
        return {"name": name, "unit": "1", "gauge": {"dataPoints": [dp]}}

    def counter(name: str, val: int, status: str, extra_attrs: dict[str, str] | None = None) -> dict:
        merged = {**base_attrs, "status": status, **(extra_attrs or {})}
        return {
            "name": name,
            "unit": "1",
            "sum": {
                "aggregationTemporality": 1,
                "isMonotonic": True,
                "dataPoints": [
                    {
                        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in merged.items()],
                        "startTimeUnixNano": start_ns,
                        "timeUnixNano": now_ns,
                        "asInt": str(val),
                    }
                ],
            },
        }

    result = {
        "service": service,
        "domain": domain,
        "squad": squad,
        "jira_key": jira_key,
        "jira_project": jira_project,
        "git_branch": ctx["git_branch"],
        "skill_mode": args.skill_mode,
        "skill_version": args.skill_version,
        "score": score,
        "passed": passed,
        "files_changed": files,
        "test_files_changed": test_files,
        "lines_added": added,
        "lines_deleted": deleted,
        "ac_checked": ac_checked,
        "ac_total": ac_total,
        "security_findings": args.security_findings,
        "defects": args.defects,
        "review_rework_commits": args.review_rework_commits,
        "cost_usd": args.cost_usd,
        "cycle_time_hours": cycle_hours,
        "jira_reopened": args.jira_reopened,
    }
    print(json.dumps(result, indent=2))

    has_defect = (args.defects > 0) or (args.security_findings > 0) or (not args.tests_passed)
    has_rework = args.review_rework_commits > 0

    metrics = [
        gauge("agent.eval.mr.score", score),
        gauge("agent.eval.mr.diff_lines", added + deleted),
        gauge("agent.eval.mr.ac_ratio", (ac_checked / ac_total) if ac_total else 1.0),
        gauge("agent.eval.mr.security_findings", args.security_findings),
        counter("agent.eval.mr.count", 1, "passed" if passed else "failed"),
        counter("agent.eval.mr.defect.count", 1, "defect" if has_defect else "clean"),
        counter("agent.eval.mr.rework.count", 1, "rework" if has_rework else "first_pass"),
        counter(
            "agent.kpi.jira.reopen.count",
            1,
            "reopened" if args.jira_reopened else "closed_clean",
            {"ai.assisted": ai_assisted},
        ),
    ]
    if cycle_hours is not None:
        metrics.append(gauge("agent.kpi.jira.cycle_time_hours", cycle_hours, {"ai.assisted": ai_assisted}))
    if args.cost_usd is not None and passed:
        metrics.append(gauge("agent.eval.cost_per_successful_task", args.cost_usd))
        metrics.append(gauge("agent.kpi.jira.ticket.cost_usd", args.cost_usd, {"ai.assisted": ai_assisted}))

    rc = push_to_otlp(
        metrics,
        args.repo,
        service,
        args.pr_number,
        args.author,
        args.agent,
        args.team,
        domain,
        squad,
        jira_key,
        jira_project,
    )
    return 0 if (passed and rc == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
