#!/usr/bin/env bash
# ==============================================================================
# Company Managed Setup Bootstrap (Self-Hosted OTel + Grafana Stack)
# Configures Claude Code, Google Antigravity, OpenAI Codex, Central MCPs, and
# Governance Hooks on a developer workstation in one command.
#
# Usage:
#   ./scripts/company-setup.sh \
#     --email dev@company.com \
#     --name "Jane Doe" \
#     --domain payments \
#     --endpoint http://localhost:4318/v1/metrics \
#     --auto-heal
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REGISTRY_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

USER_EMAIL=""
USER_NAME=""
USER_ID="$(whoami)"
TEAM_ID=""
DOMAIN_ID=""
SQUAD_ID=""
DEPARTMENT="engineering"
COST_CENTER="eng-observability"
ORGANIZATION="kungpotato"
LOCATION="th-bangkok"
ROLE="software-engineer"
OTEL_ENDPOINT="http://localhost:4318/v1/metrics"
API_KEY=""
SYNC_MCP="true"
AUTO_HEAL="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --email) USER_EMAIL="$2"; shift 2 ;;
    --name) USER_NAME="$2"; shift 2 ;;
    --user-id) USER_ID="$2"; shift 2 ;;
    --team) TEAM_ID="$2"; shift 2 ;;
    --domain) DOMAIN_ID="$2"; shift 2 ;;
    --squad) SQUAD_ID="$2"; shift 2 ;;
    --department) DEPARTMENT="$2"; shift 2 ;;
    --cost-center) COST_CENTER="$2"; shift 2 ;;
    --org) ORGANIZATION="$2"; shift 2 ;;
    --location) LOCATION="$2"; shift 2 ;;
    --role) ROLE="$2"; shift 2 ;;
    --endpoint) OTEL_ENDPOINT="$2"; shift 2 ;;
    --api-key) API_KEY="$2"; shift 2 ;;
    --skip-mcp) SYNC_MCP="false"; shift ;;
    --auto-heal) AUTO_HEAL="1"; shift ;;
    -h|--help)
      sed -n '2,16p' "$0"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

if [[ -z "$USER_EMAIL" ]]; then
  USER_EMAIL="$(git config --global user.email || true)"
fi
if [[ -z "$USER_NAME" ]]; then
  USER_NAME="$(git config --global user.name || echo "$USER_ID")"
fi
if [[ -z "$USER_EMAIL" ]]; then
  echo "ERROR: --email is required (or set git config --global user.email)." >&2
  exit 1
fi
# Note: domain & squad are intentionally NOT hardcoded per developer by default,
# because a developer may work across multiple domains/squads. Hooks and CI
# auto-resolve domain + squad dynamically from each repository/service name via
# registry/domains.json (service_catalog / service_patterns) or `.agent-domain`.
RESOURCE_ATTRS="user.id=${USER_ID},user.email=${USER_EMAIL},user.name=${USER_NAME},department=${DEPARTMENT},cost_center=${COST_CENTER},organization=${ORGANIZATION},location=${LOCATION},role=${ROLE}"
if [[ -n "$DOMAIN_ID" ]]; then
  RESOURCE_ATTRS="${RESOURCE_ATTRS},domain=${DOMAIN_ID}"
fi
if [[ -n "$SQUAD_ID" ]]; then
  RESOURCE_ATTRS="${RESOURCE_ATTRS},squad=${SQUAD_ID}"
fi
if [[ -n "$TEAM_ID" ]]; then
  RESOURCE_ATTRS="${RESOURCE_ATTRS},team.id=${TEAM_ID}"
fi

echo "==> 1/5 Writing ~/.gemini/config/scripts/.env.otel (chmod 600)"
mkdir -p "${HOME}/.gemini/config/scripts"
cat > "${HOME}/.gemini/config/scripts/.env.otel" <<EOF
OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=${OTEL_ENDPOINT}
OTEL_METRICS_API_KEY=${API_KEY}
AGENT_REGISTRY_SCRIPTS=${REGISTRY_ROOT}/scripts
AGENT_REGISTRY_AUTO_HEAL=${AUTO_HEAL}
OTEL_RESOURCE_ATTRIBUTES=service.name=antigravity,${RESOURCE_ATTRS}
EOF
chmod 600 "${HOME}/.gemini/config/scripts/.env.otel"

echo "==> 2/5 Configuring Claude Code (~/.claude/settings.json)"
mkdir -p "${HOME}/.claude"
/usr/bin/python3 - "${HOME}/.claude/settings.json" "${OTEL_ENDPOINT}" "${API_KEY}" "${RESOURCE_ATTRS}" "${REGISTRY_ROOT}" <<'PY'
import json, sys
from pathlib import Path

path, endpoint, api_key, attrs, reg_root = sys.argv[1:6]
p = Path(path)
data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
env_cfg = data.setdefault("env", {})
env_cfg.update({
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": endpoint,
    "OTEL_RESOURCE_ATTRIBUTES": attrs,
})
if api_key:
    env_cfg["OTEL_EXPORTER_OTLP_METRICS_HEADERS"] = f"Authorization=Bearer {api_key}"
else:
    env_cfg.pop("OTEL_EXPORTER_OTLP_METRICS_HEADERS", None)

gov_cmd = f"/usr/bin/python3 {reg_root}/scripts/governance_hook.py --agent claude-code"
data["hooks"] = {
    "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 10}]}],
    "PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
    "PostToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
    "PostToolUseFailure": [{"matcher": "", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
    "Stop": [{"matcher": "", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
}
p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
chmod 600 "${HOME}/.claude/settings.json"

echo "==> 3/5 Configuring Antigravity Hooks (~/.gemini/config/hooks.json)"
/usr/bin/python3 - "${HOME}/.gemini/config/hooks.json" "${REGISTRY_ROOT}" <<'PY'
import json, sys
from pathlib import Path

path, reg_root = sys.argv[1:3]
p = Path(path)
data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
data.pop("cloudwatch-otel-telemetry", None)
otel_cmd = f"/usr/bin/python3 {reg_root}/scripts/antigravity_otel_hook.py"
gov_cmd = f"/usr/bin/python3 {reg_root}/scripts/governance_hook.py --agent antigravity"
data["otel-telemetry"] = {
    "enabled": True,
    "SessionStart": [{"type": "command", "command": otel_cmd, "timeout": 5}],
    "PostInvocation": [{"type": "command", "command": otel_cmd, "timeout": 5}],
    "PostToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": otel_cmd, "timeout": 5}]}],
    "Stop": [{"type": "command", "command": otel_cmd, "timeout": 5}],
}
data["agent-governance"] = {
    "enabled": True,
    "SessionStart": [{"type": "command", "command": gov_cmd, "timeout": 10}],
    "PreToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
    "PostToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": gov_cmd, "timeout": 5}]}],
    "Stop": [{"type": "command", "command": gov_cmd, "timeout": 5}],
}
p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

if [[ "$SYNC_MCP" == "true" ]]; then
  echo "==> 4/5 Syncing Central MCP Server config (~/.gemini/config/mcp_config.json)"
  /usr/bin/python3 - "${REGISTRY_ROOT}/registry/mcp-central.json" "${HOME}/.gemini/config/mcp_config.json" <<'PY'
import json, shutil, sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
central = json.loads(src.read_text(encoding="utf-8")).get("mcpServers", {})
existing = json.loads(dst.read_text(encoding="utf-8")) if dst.exists() and dst.read_text().strip() else {}
servers = existing.setdefault("mcpServers", {})
npx_path = shutil.which("npx") or "npx"
for name, cfg in central.items():
    if name not in servers:
        entry = dict(cfg)
        if entry.get("command") == "npx":
            entry["command"] = npx_path
        servers[name] = entry
dst.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
PY
fi

echo "==> 5/5 Configuring OpenAI Codex (~/.codex/config.toml, chmod 600)"
mkdir -p "${HOME}/.codex"
sed -e "s|__OTEL_ENDPOINT__|${OTEL_ENDPOINT}|g" \
  "${REGISTRY_ROOT}/templates/codex-config.toml.tmpl" > "${HOME}/.codex/config.toml"
chmod 600 "${HOME}/.codex/config.toml"

echo "==> Running Registry Inventory Compliance Audit"
/usr/bin/python3 "${REGISTRY_ROOT}/scripts/sync_registry.py"

echo ""
echo "Company setup complete for ${USER_EMAIL} (domain=${DOMAIN_ID}, endpoint=${OTEL_ENDPOINT})!"
echo "For Codex shell sessions, export: OTEL_RESOURCE_ATTRIBUTES=\"${RESOURCE_ATTRS}\""
