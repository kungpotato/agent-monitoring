#!/usr/bin/env python3
"""CLI tool to audit local installed skills/MCPs against the Git Agent Registry
and optionally approve a skill into registry/skills.json.

Usage:
  python3 scripts/sync_registry.py                  # Print inventory & drift report
  python3 scripts/sync_registry.py --approve <name> # Approve or update SHA-256 of a skill
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from governance_hook import REGISTRY_DIR, load_json, scan_local_mcps, scan_local_skills


def main() -> int:
    skills_path = REGISTRY_DIR / "skills.json"
    tools_path = REGISTRY_DIR / "tools.json"
    skills_doc = load_json(skills_path)
    tools_doc = load_json(tools_path)
    reg_skills = skills_doc.setdefault("skills", {})

    installed = scan_local_skills(str(Path.cwd()))

    if len(sys.argv) >= 3 and sys.argv[1] == "--approve":
        target = sys.argv[2]
        matches = [s for s in installed if s["name"] == target]
        if not matches:
            print(f"Skill '{target}' not found locally.", file=sys.stderr)
            return 1
        sk = matches[0]
        reg_skills[target] = {
            "version": reg_skills.get(target, {}).get("version", "1.0.0"),
            "sha256": sk["sha256"],
            "owner": reg_skills.get(target, {}).get("owner", "platform-engineering"),
            "status": "approved",
            "allowed_agents": reg_skills.get(target, {}).get("allowed_agents", ["antigravity", "claude-code"]),
        }
        skills_doc["updated_at"] = time.strftime("%Y-%m-%d")
        skills_path.write_text(json.dumps(skills_doc, indent=2) + "\n", encoding="utf-8")
        print(f"Approved skill '{target}' (sha256={sk['sha256']}) in {skills_path}")
        return 0

    print("=== Skill Inventory Audit ===")
    summary = {"approved": 0, "unapproved": 0, "version_drift": 0, "blocked": 0}
    for sk in installed:
        entry = reg_skills.get(sk["name"])
        if not entry:
            st = "UNAPPROVED"
            summary["unapproved"] += 1
        elif entry.get("status") == "blocked":
            st = "BLOCKED"
            summary["blocked"] += 1
        elif entry.get("sha256") != sk["sha256"]:
            st = f"DRIFT (reg={entry.get('sha256')} local={sk['sha256']})"
            summary["version_drift"] += 1
        else:
            st = "APPROVED"
            summary["approved"] += 1
        print(f"  [{st}] {sk['name']} ({sk['sha256']})")

    print("\n=== MCP Server Audit ===")
    approved_mcps = set((tools_doc.get("mcp_servers") or {}).get("approved") or [])
    for srv in scan_local_mcps():
        st = "APPROVED" if srv in approved_mcps else "UNAPPROVED"
        print(f"  [{st}] {srv}")

    print("\nSummary:", json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
