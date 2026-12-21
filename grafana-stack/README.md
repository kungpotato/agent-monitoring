# Self-Hosted Grafana AI Coding Agent Command Center (100% Open Source)

Unifies **Coding Agent Insights** (Claude Code, OpenAI Codex, Google Antigravity) + **8 Executive KPIs** + **Jira & Domain Delivery Impact** + **Governance & Registry Integrity** into a single interactive Grafana dashboard with top-level **Domain / Jira Project / Agent / Skill Version** filters.

## Architecture (100% Open Source)
```
Developer Laptops (Claude Code / Antigravity / Codex) + CI/CD (mr_eval.py) + Jira Webhooks (jira_sync.py)
   │  OTLP/HTTP (POST /v1/metrics)
   ▼
OpenTelemetry Collector (:4318)  ──[deltatocumulative]──▶  Prometheus (:9090, 730d / 2y retention)
                                                                │
                                                                ▼
                                                          Grafana OSS (:3000)
                                                 (Auto-provisioned Executive Dashboard)
```

## Quick Start (Local Demo — USD 0)
```bash
# 1. Start Docker runtime (macOS with Colima)
colima start

# 2. Launch OTel Collector + Prometheus + Grafana
cd /Users/kittisak/workspace/workshop/grafana-stack
docker compose up -d

# 3. Seed realistic multi-domain demo data (payments, mobile, core-banking, platform)
python3 seed_demo_otlp.py

# 4. Open Grafana Executive Command Center (no login required in local Viewer mode; admin/admin to edit)
open http://localhost:3000
```

## Pointing Employees to Your Self-Hosted Grafana Stack
No hook or script rewrites required — just pass `--endpoint` to `company-setup.sh`:
```bash
cd /Users/kittisak/workspace/workshop/agent-registry
./scripts/company-setup.sh \
  --email dev@company.com \
  --domain payments \
  --auto-heal \
  --endpoint http://<your-company-otel-host>:4318/v1/metrics \
  --api-key "local-or-internal-token"
```
