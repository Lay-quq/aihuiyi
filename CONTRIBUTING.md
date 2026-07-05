# Contributing

Thanks for helping improve CouncilForge.

CouncilForge is a product prototype for traceable AI deliberation. Contributions should improve the quality, auditability, safety, or usability of multi-agent decision workflows.

## Good Contributions

- Meeting templates for real decision scenarios.
- Better agent differentiation, evidence standards, and reversal conditions.
- Stronger evidence citation, report traceability, and replay UX.
- Additional model provider adapters and OpenAI-compatible gateway fixes.
- Deployment hardening, monitoring, backup, and restore improvements.
- Frontend usability, accessibility, and bilingual documentation.
- Tests that cover debate, voting, report generation, model connections, and deployment artifacts.

## Safety Rules

- Treat uploaded files, user prompts, webpages, and model output as untrusted input.
- Do not log full API keys, authorization headers, uploaded private files, or user secrets.
- Do not enable mock models in production.
- Do not weaken production startup checks for `JWT_SECRET`, database configuration, or provider credentials.
- Keep browser code from calling model providers directly.

## Local Checks

Backend:

```powershell
cd backend
pytest
pytest tests/test_standard_meeting_soak.py
```

Frontend:

```powershell
cd frontend
npm run build
```

## Pull Request Checklist

- Public-facing documentation is updated in both `README.md` and `README.en.md` when relevant.
- New model-provider behavior includes safe error handling and no secret leakage.
- Schema or API changes are reflected in tests.
- Production deployment safety checks remain intact.
