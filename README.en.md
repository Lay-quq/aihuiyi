# CouncilForge

English | [中文](README.md)

[![AI deliberation](https://img.shields.io/badge/AI-deliberation-7c3aed?style=for-the-badge)](#what-it-solves)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2563eb?style=for-the-badge)](#production-deployment)
[![FastAPI + Next.js](https://img.shields.io/badge/FastAPI%20%2B%20Next.js-111827?style=for-the-badge)](#tech-stack)

> A traceable AI deliberation workbench for complex decisions, sealed voting, replayable debate, and auditable reports.

CouncilForge is not another single-model chat box. It is an AI council room for hard questions: multiple agents debate the same motion, challenge each other, revise positions, vote under a sealed process, and generate a report that can be traced back to statements, evidence, votes, and reasoning.

![CouncilForge workbench](docs/aihuiyi-workbench.png)

## Is This for You?

Use it if:

- You need structured AI deliberation instead of a one-shot answer.
- You care about evidence, objections, vote reasons, and replayable decision history.
- You want to self-host a decision workbench with model connections, sealed voting, report generation, and replay.

Do not use it if:

- You only need a lightweight chatbot.
- You do not want to configure model provider API keys.
- You do not need auditability, replay, voting, or differentiated agents.

If the AI council-room direction is useful to you, please star the repository so more builders can discover it.

## What It Solves

- **Multi-agent deliberation, not role-play**: agents are generated from stakeholder position, risk appetite, evidence standards, decision metrics, and reversal conditions.
- **Structured debate process**: the default meeting uses 6 council members, 1 chair, and 3 deliberation rounds with clear objectives.
- **Context isolation**: every agent receives its own context snapshot to reduce rapid opinion collapse.
- **Sealed voting**: votes are hidden until the voting phase closes, then revealed with an auditable record.
- **Visible cost**: model calls, token usage, and budget are tracked by phase, with pauses before budget overrun.
- **Real model providers**: supports OpenAI-compatible APIs, DeepSeek, DashScope/Qwen, Moonshot/Kimi, Zhipu GLM, Anthropic Claude, and custom gateways.
- **Deployable stack**: Docker Compose includes PostgreSQL, Redis, MinIO, FastAPI, Celery Worker, Next.js, and Nginx.

## Meeting Flow

```text
Submit a question
-> Generate a standard motion
-> Confirm the motion
-> Upload files or add evidence
-> Generate differentiated agents
-> Run multi-round debate and cross-questioning
-> Allow user intervention
-> Seal the vote
-> Reveal votes
-> Generate the final report
-> Review the full replay
```

## Tech Stack

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 16, React 19, Tailwind CSS, lucide-react |
| Backend | FastAPI, SQLAlchemy, Pydantic Settings, httpx |
| Async jobs | Celery, Redis |
| Data and files | PostgreSQL, SQLite local development, MinIO, backend file storage |
| Deployment | Docker Compose, Nginx, health checks, backup and restore scripts |
| Testing | Pytest, Next production build, GitHub Actions CI |

## Local Start

```powershell
Copy-Item -LiteralPath .env.example -Destination .env -Force
docker compose up --build
```

Open:

- Frontend workbench: <http://localhost:3000>
- Model connections: <http://localhost:3000/model-connections>
- Backend health check: <http://localhost:8000/api/health>
- OpenAPI docs: <http://localhost:8000/docs>

`USE_MOCK_MODEL=false` by default. Connect a real model provider in the Model Connections page, or configure provider credentials on the server. Browser code never calls model providers directly. API keys are sent to the backend, encrypted at rest, and only the last four characters are shown in the UI.

For offline development, you can temporarily set:

```env
USE_MOCK_MODEL=true
```

Do not enable mock models in production.

## Production Deployment

Copy and edit `.env` before production deployment:

```powershell
Copy-Item -LiteralPath .env.example -Destination .env -Force
```

At minimum, change:

```env
ENVIRONMENT=production
USE_MOCK_MODEL=false
JWT_SECRET=replace-with-at-least-32-random-characters
POSTGRES_PASSWORD=replace-with-strong-password
POSTGRES_APP_PASSWORD=replace-with-strong-password
MINIO_ROOT_PASSWORD=replace-with-strong-password
CORS_ORIGINS=["https://your-domain.example"]
```

The backend refuses to start in production if `JWT_SECRET` is still the default, `USE_MOCK_MODEL=true`, or SQLite is used.

```powershell
docker compose up -d --build
docker compose ps
Invoke-WebRequest http://localhost/api/health
```

## Model Providers

Built-in provider presets:

- OpenAI: `https://api.openai.com/v1`
- DeepSeek: `https://api.deepseek.com`
- DashScope / Qwen: `https://dashscope.aliyuncs.com/compatible-mode/v1`
- Moonshot / Kimi: `https://api.moonshot.cn/v1`
- Zhipu GLM: `https://open.bigmodel.cn/api/paas/v4`
- Anthropic Claude: `https://api.anthropic.com/v1`
- Custom OpenAI-compatible gateway

If a provider does not reliably support `/models`, you can manually enter a model ID. The backend probes the selected model before saving the connection.

## Verification

Backend:

```powershell
cd backend
pytest
pytest tests/test_standard_meeting_soak.py
```

Frontend:

```powershell
cd frontend
npm install
npm run build
```

GitHub Actions runs backend tests and the frontend production build on pushes to `main` and pull requests.

## Key Endpoints

- `POST /api/model-connections/test`
- `POST /api/model-connections`
- `POST /api/sessions`
- `POST /api/sessions/{id}/frame-motion`
- `POST /api/sessions/{id}/confirm-motion`
- `POST /api/sessions/{id}/evidence`
- `POST /api/sessions/{id}/generate-roster`
- `POST /api/sessions/{id}/rounds/start`
- `POST /api/sessions/{id}/interventions`
- `POST /api/sessions/{id}/close-debate`
- `POST /api/sessions/{id}/vote`
- `GET /api/sessions/{id}/votes`
- `GET /api/sessions/{id}/report`
- `GET /api/sessions/{id}/replay`

## Operations Scripts

```powershell
sh infra/migrate.sh
sh infra/healthcheck.sh
sh infra/backup.sh
sh infra/restore.sh backups/20260101T000000Z
```

## Contributing

Useful contributions include meeting templates, agent generation strategies, evidence traceability, model provider adapters, deployment hardening, UI polish, and accessibility improvements.

Suggested checks before opening a pull request:

```powershell
cd backend
pytest

cd ../frontend
npm run build
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Status

CouncilForge is a runnable product prototype and engineering base. The core deliberation loop, model connections, sealed voting, report generation, replay, Docker Compose deployment, and test baseline are in place. Before high-stakes production use, continue improving long-run load testing, permission audits, monitoring, alerting, and real-user trials.
