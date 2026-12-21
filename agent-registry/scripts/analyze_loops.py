#!/usr/bin/env python3
"""Analyze Agent Loops, Failure Classes, and Policy Violations from local audit log.

Usage:
  python3 scripts/analyze_loops.py
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

AUDIT_LOG = Path.home() / ".gemini" / "config" / "scripts" / "governance-audit.jsonl"


def main() -> int:
    if not AUDIT_LOG.exists():
        print(f"No audit log found at {AUDIT_LOG}")
        return 0

    events = []
    for line in AUDIT_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except Exception:
            continue

    loops = [e for e in events if e.get("event") == "LoopDetected"]
    failures = [e for e in events if e.get("failure_class")]
    violations = [e for e in events if e.get("event") == "PreToolUse"]
    sessions = [e for e in events if e.get("event") == "SessionStart"]

    print(f"=== Agent Governance & Loop Analytics ({len(events)} audit events) ===")
    print(f"  Sessions scanned : {len(sessions)}")
    print(f"  Policy warnings  : {len(violations)}")
    print(f"  Loops detected   : {len(loops)}")

    if failures:
        print("\nTop Failure Classes:")
        for cls, cnt in Counter(e["failure_class"] for e in failures).most_common():
            print(f"  - {cls}: {cnt}")

    if loops:
        print("\nTop Looping Tools:")
        for (tool, ltype), cnt in Counter((e.get("tool"), e.get("loop_type")) for e in loops).most_common():
            print(f"  - {tool} ({ltype}): {cnt} loop(s)")

    if violations:
        print("\nTop Policy Violations:")
        for (cat, rule), cnt in Counter((e.get("category"), e.get("rule")) for e in violations).most_common():
            print(f"  - [{cat}] {rule}: {cnt}")

    if sessions:
        latest = sessions[-1]
        print("\nLatest Inventory Scan:")
        print(f"  Skills : {json.dumps(latest.get('skill_counts', {}))}")
        print(f"  MCPs   : {json.dumps(latest.get('mcp_counts', {}))}")
        if latest.get("warnings"):
            print("  Warnings:")
            for w in latest["warnings"]:
                print(f"    * {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
