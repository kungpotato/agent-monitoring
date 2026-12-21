#!/usr/bin/env python3
"""Service/Repo-First Domain, Squad & Jira Context Resolver.

Because a single developer can work across multiple domains and squads, Domain
and Squad are resolved dynamically from the active Git repository / Service
name first — NEVER hardcoded solely to a developer's profile.

Resolution priority:
  1. Explicit CLI/env override (--domain/--squad or DOMAIN_ID/SQUAD_ID)
  2. Repo-local `.agent-domain` file in Git root (`obd/kyc` or `key=value` lines)
  3. Exact match in `registry/domains.json -> service_catalog` (by Git repo/service name)
  4. Regex match in `registry/domains.json -> service_patterns` (by Git repo/service name)
  5. Jira Project Key extracted from Git branch / PR / commits (`KYC-123` -> obd/kyc)
  6. Optional fallback from OTEL_RESOURCE_ATTRIBUTES or `unassigned`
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


def resolve_git_dir(git_root: Path) -> Path | None:
    git_entry = git_root / ".git"
    if git_entry.is_dir():
        return git_entry
    if git_entry.is_file():
        try:
            first_line = git_entry.read_text(encoding="utf-8").strip()
            if first_line.startswith("gitdir:"):
                gitdir = Path(first_line.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (git_root / gitdir).resolve()
                return gitdir
        except Exception:
            return None
    return None


def read_git_branch_fast(cwd: str) -> str:
    """Read current Git branch directly from `.git/HEAD` (zero subprocess spawn)."""
    git_root = find_git_root(cwd)
    if not git_root:
        return ""
    gitdir = resolve_git_dir(git_root)
    if not gitdir:
        return ""
    head_file = gitdir / "HEAD"
    if not head_file.exists():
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


def normalize_repo_name(raw: str) -> str:
    """Extract clean repo/service slug from URL, `org/repo`, or directory name."""
    s = (raw or "").strip()
    if not s:
        return ""
    s = s.rstrip("/")
    if s.endswith(".git"):
        s = s[:-4]
    # Handle ssh `git@github.com:org/repo` or https `https://.../org/repo`
    s = re.split(r"[:/]", s)[-1]
    return s.strip().lower()


def read_git_repo_name_fast(cwd: str) -> str:
    """Read repository name from `.git/config` remote origin URL, fallback to git root folder."""
    git_root = find_git_root(cwd)
    if not git_root:
        return Path(cwd).name.lower() if cwd else ""
    gitdir = resolve_git_dir(git_root)
    if gitdir:
        # Handle worktrees whose common config sits in commondir
        config_candidates = [gitdir / "config"]
        commondir_file = gitdir / "commondir"
        if commondir_file.exists():
            try:
                cd = Path(commondir_file.read_text(encoding="utf-8").strip())
                if not cd.is_absolute():
                    cd = (gitdir / cd).resolve()
                config_candidates.append(cd / "config")
            except Exception:
                pass
        for cfg_file in config_candidates:
            if not cfg_file.exists():
                continue
            try:
                in_origin = False
                for line in cfg_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    stripped = line.strip()
                    if stripped.startswith("["):
                        in_origin = stripped.lower() == '[remote "origin"]'
                    elif in_origin and stripped.lower().startswith("url"):
                        parts = stripped.split("=", 1)
                        if len(parts) == 2:
                            name = normalize_repo_name(parts[1])
                            if name:
                                return name
            except Exception:
                pass
    return git_root.name.lower()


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


def read_repo_domain_file(cwd: str) -> tuple[str, str, str]:
    """Read `.agent-domain` file in git root.

    Supports either:
      - `obd/kyc` (single line)
      - `domain=obd`, `squad=kyc`, `service=kyc-service` (key=value lines)
    """
    git_root = find_git_root(cwd)
    if not git_root:
        return "", "", ""
    domain_file = git_root / ".agent-domain"
    if not domain_file.exists():
        return "", "", ""
    dom, sq, svc = "", "", ""
    try:
        lines = [ln.strip() for ln in domain_file.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            return "", "", ""
        if "=" in lines[0]:
            for ln in lines:
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    k, v = k.strip().lower(), v.strip().lower()
                    if k == "domain":
                        dom = v
                    elif k == "squad":
                        sq = v
                    elif k == "service":
                        svc = v
        else:
            val = lines[0].lower()
            if "/" in val:
                dom, sq = [x.strip() for x in val.split("/", 1)]
            else:
                dom = val
    except Exception:
        return "", "", ""
    return dom, sq, svc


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


def match_service_catalog(service_name: str, domains_cfg: dict) -> tuple[str, str]:
    """Match service/repo name against exact service_catalog, then regex service_patterns."""
    svc = (service_name or "").strip().lower()
    if not svc:
        return "", ""
    catalog = {k.lower(): v for k, v in (domains_cfg.get("service_catalog") or {}).items()}
    if svc in catalog:
        entry = catalog[svc] or {}
        return str(entry.get("domain", "")).lower(), str(entry.get("squad", "")).lower()
    for rule in domains_cfg.get("service_patterns") or []:
        pat = rule.get("pattern") or ""
        if pat and re.search(pat, svc, re.IGNORECASE):
            return str(rule.get("domain", "")).lower(), str(rule.get("squad", "")).lower()
    return "", ""


def resolve_context(
    cwd: str = "",
    cfg: dict[str, str] | None = None,
    explicit_domain: str = "",
    explicit_squad: str = "",
    explicit_service: str = "",
    explicit_jira_key: str = "",
    git_branch: str = "",
    extra_texts: list[str] | None = None,
    include_commits: bool = False,
) -> dict[str, str]:
    """Resolve Service/Repo, Domain, Squad & Jira context."""
    domains_cfg = load_domains_config()
    blocklist = set(domains_cfg.get("jira_key_blocklist") or DEFAULT_BLOCKLIST)
    squad_to_dom = {k.lower(): v.lower() for k, v in (domains_cfg.get("squad_to_domain") or {}).items()}
    proj_to_dom = {k.upper(): v.lower() for k, v in (domains_cfg.get("jira_project_to_domain") or {}).items()}
    proj_to_sq = {k.upper(): v.lower() for k, v in (domains_cfg.get("jira_project_to_squad") or {}).items()}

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

    repo_domain, repo_squad, repo_service = read_repo_domain_file(cwd)
    env_repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("CI_PROJECT_PATH") or ""
    service = (
        normalize_repo_name(explicit_service)
        or normalize_repo_name(os.environ.get("SERVICE_NAME", ""))
        or repo_service
        or normalize_repo_name(env_repo)
        or read_git_repo_name_fast(cwd)
        or "unknown"
    )

    # Match service/repo name against service_catalog and service_patterns
    svc_domain, svc_squad = match_service_catalog(service, domains_cfg)
    if not svc_domain and cwd:
        # Also try cwd folder name in case origin URL differs from local service subfolder
        svc_domain, svc_squad = match_service_catalog(Path(cwd).name, domains_cfg)

    res_attrs = parse_resource_attr_map((cfg or {}).get("OTEL_RESOURCE_ATTRIBUTES", ""))

    # Priority: explicit -> .agent-domain -> service/repo catalog/pattern -> Jira project -> resource fallback -> unassigned
    squad = (
        explicit_squad.lower()
        or os.environ.get("SQUAD_ID", "").lower()
        or repo_squad
        or svc_squad
        or proj_to_sq.get(jira_project, "")
        or res_attrs.get("squad", "").lower()
        or domains_cfg.get("default_squad", "unassigned")
    )

    domain = (
        explicit_domain.lower()
        or os.environ.get("DOMAIN_ID", "").lower()
        or repo_domain
        or svc_domain
        or squad_to_dom.get(squad, "")
        or proj_to_dom.get(jira_project, "")
        or res_attrs.get("domain", "").lower()
        or domains_cfg.get("default_domain", "unassigned")
    )

    return {
        "service": service,
        "domain": domain,
        "squad": squad,
        "jira_key": jira_key,
        "jira_project": jira_project,
        "git_branch": branch,
        "workspace": Path(cwd).name if cwd else "none",
    }


if __name__ == "__main__":
    import sys

    target_cwd = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    print(json.dumps(resolve_context(cwd=target_cwd, include_commits=True), indent=2))
