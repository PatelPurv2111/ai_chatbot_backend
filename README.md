# AI Service Assistant backend

FastAPI service for the AI Service Assistant. Phase 1 establishes the local environment and a minimal startup check. Health endpoints, integrations, and application logic belong to later phases.

## Prerequisites

- Python 3.12
- Git
- Docker Desktop and Ollama for later infrastructure and model phases

## Start locally (Command Prompt)

```cmd
cd /d "C:\Users\purv.patel\Desktop\ai_backend"
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
copy .env.example .env
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Skip the virtual environment creation and `copy` commands if `.venv` and `.env` already exist. Check `http://127.0.0.1:8000/` and `http://127.0.0.1:8000/docs`. Stop with `Ctrl+C`.

The other backend libraries and `qwen3:8b` are installed locally; they are not required by this minimal entry point. Dependency ranges for later features will be added with those features.

## Repository rules

- Open pull requests into `main`; require at least one review and passing checks before merge.
- Enable GitHub secret scanning and push protection in repository settings if available to the account.
- Review dependency and source changes for secrets, authorization, and data access. Use sanitized fixtures only.
- Keep `.env`, `.venv`, local databases, downloaded models, and service data outside Git. Commit only placeholder values in `.env.example`.
- In GitHub repository Settings > Branches or Rules > Rulesets, protect `main` with pull requests and required reviews. Add required status checks when CI is introduced in Phase 2.
