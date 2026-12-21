#!/usr/bin/env python3
"""Fast Domain, Squad & Jira Issue Key extractor for local hooks and CI pipelines.

Org hierarchy (from registry/domains.json):
  - obd -> kyc, onboarding
  - tsl -> inno, trade
  - cws -> fiat, crypto

Resolves (domain, squad, jira_key, jira_project, git_branch, workspace) with zero
manual developer input:
  - Reads `.git/HEAD` directly (no subprocess spawn) for sub-millisecond speed.
  - Supports repo-local `.agent-domain` (format: `obd` or `obd/kyc`).
  - Auto-infers `domain` from `squad` or `jira.project` or repo name.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DOMAINS_FILE = SCRIPT_DIR.parent / "registry" / "domains.json"

JIRA_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9}-\d+)(?![A-Za-z0-9])")
DEFAULT_BLOCKLIST = {
    "UTF", "SHA", "MD", "HTTP", "HTTPS", "SSL", "TLS", "AES", "RSA",
    "AWS", "EC", "ISO", "RFC", "CVE", "WIP", "PR", "MR", "ID", "API",
}


def load_domains_config(path: Path = DOMAINS_FILE) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def find_git_root(cwd: str) -> Path | None:
    if not cwd:
        return None
    p = Path(cwd).resolve()
    if p.is_file():
        p = p.parent
    for candidate in (p, *p.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def read_git_branch_fast(cwd: str) -> str:
    """Read current Git branch directly from `.git/HEAD` (supports worktrees)."""
    git_root = find_git_root(cwd)
    if not git_root:
        return ""
    git_entry = git_root / ".git"
    head_file: Path | None = None
    if git_entry.is_dir():
        head_file = git_entry / "HEAD"
    elif git_entry.is_file():
        try:
            first_line = git_entry.read_text(encoding="utf-8").strip()
            if first_line.startswith("gitdir:"):
                gitdir = Path(first_line.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (git_root / gitdir).resolve()
                head_file = gitdir / "HEAD"
        except Exception:
            return ""
    if not head_file or not head_file.exists():
        return ""
    try:
        content = head_file.read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    if content.startswith("ref: refs/heads/"):
        return content[len("ref: refs/heads/"):]
    if content.startswith("ref: "):
        return content[len("ref: "):]
    return ""


def read_recent_commit_subjects(cwd: str, limit: int = 3) -> str:
    if not cwd:
        return ""
    try:
        return subprocess.check_output(
            ["git", "-C", cwd, "log", f"-n{limit}", "--format=%s"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
    except Exception:
        return ""


def extract_jira_key(texts: list[str], blocklist: set[str] | None = None) -> tuple[str, str]:
    """Return (jira_key, jira_project) from the first matching text, or ('', 'UNLINKED')."""
    blocked = blocklist if blocklist is not None else DEFAULT_BLOCKLIST
    for text in texts:
        if not text:
            continue
        for match in JIRA_KEY_RE.finditer(text.upper()):
            key = match.group(1)
            proj = key.split("-", 1)[0]
            if proj in blocked:
                continue
            return key, proj
    return "", "UNLINKED"


def read_repo_domain_file(cwd: str) -> tuple[str, str]:
    """Read `.agent-domain` file (`domain` or `domain/squad`)."""
    git_root = find_git_root(cwd)
    if not git_root:
        return "", ""
    domain_file = git_root / ".agent-domain"
    if domain_file.exists():
        try:
            val = domain_file.read_text(encoding="utf-8").strip().splitlines()[0].strip().lower()
            if "/" in val:
                d, s = val.split("/", 1)
                return d.strip(), s.strip()
            if val:
                return val, ""
        except Exception:
            pass
    return "", ""


def parse_resource_attr_map(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in (raw or "").split(","):
        pair = pair.strip()
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and v:
            out[k] = v
    return out


def match_keyword(text: str, mapping: dict[str, str]) -> str:
    low = (text or "").lower()
    if not low:
        return ""
    if low in mapping:
        return mapping[low]
    tokens = set(re.split(r"[^a-z0-9]+", low))
    for k, v in mapping.items():
        if k in tokens:
            return v
    return ""


def resolve_context(
    cwd: str = "",
    cfg: dict[str, str] | None = None,
    explicit_domain: str = "",
    explicit_squad: str = "",
    explicit_jira_key: str = "",
    git_branch: str = "",
    extra_texts: list[str] | None = None,
    include_commits: bool = False,
) -> dict[str, str]:
    """Resolve Domain, Squad & Jira context."""
    domains_cfg = load_domains_config()
    blocklist = set(domains_cfg.get("jira_key_blocklist") or DEFAULT_BLOCKLIST)
    squad_to_dom = {k.lower(): v.lower() for k, v in (domains_cfg.get("squad_to_domain") or {}).items()}
    proj_to_dom = {k.upper(): v.lower() for k, v in (domains_cfg.get("jira_project_to_domain") or {}).items()}
    proj_to_sq = {k.upper(): v.lower() for k, v in (domains_cfg.get("jira_project_to_squad") or {}).items()}
    ws_to_sq = {k.lower(): v.lower() for k, v in (domains_cfg.get("workspace_to_squad") or {}).items()}
    ws_to_dom = {k.lower(): v.lower() for k, v in (domains_cfg.get("workspace_to_domain") or {}).items()}

    branch = (
        git_branch
        or os.environ.get("GITHUB_HEAD_REF")
        or os.environ.get("CI_MERGE_REQUEST_SOURCE_BRANCH_NAME")
        or os.environ.get("CI_COMMIT_REF_NAME")
        or read_git_branch_fast(cwd)
    )

    candidate_texts: list[str] = []
    if explicit_jira_key:
        candidate_texts.append(explicit_jira_key)
    env_jira = os.environ.get("JIRA_ISSUE_KEY", "")
    if env_jira:
        candidate_texts.append(env_jira)
    if branch:
        candidate_texts.append(branch)
    if extra_texts:
        candidate_texts.extend(extra_texts)
    if include_commits and cwd:
        candidate_texts.append(read_recent_commit_subjects(cwd))

    jira_key, jira_project = extract_jira_key(candidate_texts, blocklist=blocklist)

    res_attrs = parse_resource_attr_map((cfg or {}).get("OTEL_RESOURCE_ATTRIBUTES", ""))
    workspace = Path(cwd).name if cwd else ""
    repo_domain, repo_squad = read_repo_domain_file(cwd)

    squad_names = {k: k for k in squad_to_dom}
    squad = (
        explicit_squad.lower()
        or os.environ.get("SQUAD_ID", "").lower()
        or repo_squad
        or proj_to_sq.get(jira_project, "")
        or match_keyword(workspace, ws_to_sq)
        or match_keyword(branch, squad_names)
        or res_attrs.get("squad", "").lower()
        or (res_attrs.get("team.id", "").lower() if res_attrs.get("team.id", "").lower() in squad_to_dom else "")
        or domains_cfg.get("default_squad", "onboarding")
    )

    domain = (
        explicit_domain.lower()
        or os.environ.get("DOMAIN_ID", "").lower()
        or repo_domain
        or squad_to_dom.get(squad, "")
        or proj_to_dom.get(jira_project, "")
        or match_keyword(workspace, ws_to_dom)
        or res_attrs.get("domain", "").lower()
        or domains_cfg.get("default_domain", "obd")
    )

    return {
        "domain": domain,
        "squad": squad,
        "jira_key": jira_key,
        "jira_project": jira_project,
        "git_branch": branch,
        "workspace": workspace or "none",
    }


if __name__ == "__main__":
    import sys

    target_cwd = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    print(json.dumps(resolve_context(cwd=target_cwd, include_commits=True), indent=2))
