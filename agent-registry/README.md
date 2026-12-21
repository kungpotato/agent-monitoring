# Agent Registry, Governance & Quality Evaluation (Self-Hosted OTel + Grafana)

ระบบกำกับดูแล (Governance), สแกน Skill/MCP Inventory, ตรวจจับ Failure/Loop/Tampering, ผูก Domain + Jira Key อัตโนมัติ และประเมินคุณภาพ MR สำหรับทีมที่ใช้ **Claude Code**, **Google Antigravity** และ **OpenAI Codex** โดยส่ง Metrics ผ่านมาตรฐาน **OpenTelemetry (OTLP/HTTP)** เข้า **Self-Hosted Grafana Stack** (`../grafana-stack/`)

## โครงสร้าง
```text
agent-registry/
├── registry/
│   ├── domains.json           # Map Jira Project Key / Workspace -> Tech Domain
│   ├── skills.json            # Approved Skills + SHA-256 hash lock
│   ├── tools.json             # Approved / Blocked Tools & MCP Servers
│   ├── policies.json          # Command/Path Policy, Loop Detection, Auto-Sync & Integrity Check
│   ├── versions.json          # Approved Model / Prompt / Skill Versions
│   └── mcp-central.json       # Central MCP Server config
├── scripts/
│   ├── antigravity_otel_hook.py # Antigravity lifecycle OTLP exporter
│   ├── governance_hook.py       # Unified Governance, Integrity Check & Auto-Sync hook
│   ├── git_jira_context.py      # Fast .git/HEAD -> Jira Key & Domain auto-extractor
│   ├── mr_eval.py               # CI/CD MR Quality, Cycle Time & Cost evaluator
│   ├── jira_sync.py             # Jira Webhook / CLI Cycle Time & QA Reopen exporter
│   ├── sync_registry.py         # Local compliance audit CLI
│   ├── analyze_loops.py         # Audit log loop analyzer
│   └── company-setup.sh         # 1-command employee workstation setup
├── templates/
│   └── codex-config.toml.tmpl   # OpenAI Codex OTLP config template
├── .github/workflows/agent-mr-eval.yml
└── .gitlab-ci.yml
```

## ติดตั้งบนเครื่องพนักงาน (1 คำสั่ง)
```bash
./scripts/company-setup.sh \
  --email dev@company.com \
  --name "Somchai Dev" \
  --domain payments \
  --endpoint http://localhost:4318/v1/metrics \
  --auto-heal
```
