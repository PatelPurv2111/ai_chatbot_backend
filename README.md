# AI Service Assistant backend

FastAPI service for the AI Service Assistant: authenticated, tenant-scoped, audited
read-only ticket access, with PostgreSQL, Redis, Qdrant and Ollama for later AI phases.
See `PHASE_WISE_IMPLEMENTATION_STATUS.md` for progress.

## Prerequisites

- Python 3.12
- Git
- Docker Desktop (PostgreSQL, Redis, Qdrant) and Ollama

## Start locally (Command Prompt)

```cmd
cd /d "C:\Users\purv.patel\Desktop\ai_backend"
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements-dev.txt
copy .env.example .env
docker compose up -d
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Skip the virtual environment creation and `copy` commands if `.venv` and `.env` already
exist. Check `http://127.0.0.1:8000/health/ready` and `http://127.0.0.1:8000/docs`.

## Authentication in development

With `APP_ENV=development`, requests may send `X-Development-User: <name>` (for example
`nikunj` or `rohan`, see `app/core/development_identities.py`) instead of a bearer
token. Outside development that header is ignored and a valid OIDC bearer token is
required. Every ticket search and view is written to the append-only `audit_events`
table; if the audit write fails the request fails with 503, so PostgreSQL must be running.

## Knowledge base (Phase 6)

PDFs live in `knowledge_base/` (sub-folders such as `network/` and `soc/` are fine) and
are described by `knowledge_base/manifest.csv`, one row per PDF:

```csv
file,title,customer_id,site_id,classification,owner
network/runbook.pdf,Network Runbook,customer-alpha,alpha-north,internal,NOC
```

- `customer_id` `*` = every customer; empty `site_id` = every site of that customer.
- `classification` is `public`, `internal` or `restricted` (restricted needs a lead,
  SOC analyst, IT/OT or managing-director role; see `app/core/roles.py`).

```cmd
python -m app.rag.ingestion validate knowledge_base
python -m app.rag.ingestion import knowledge_base
```

Re-running the import skips unchanged files, creates a new version when a PDF or its
manifest row changes (the old version stays searchable if the new one fails), and
retires documents removed from the manifest. The embedding model `BAAI/bge-m3` is
loaded from the local Hugging Face cache only (`hf download BAAI/bge-m3 --exclude
"onnx/*" "imgs/*"` if missing). Scanned PDFs without a text layer are rejected (no OCR).

The files there now are fictional samples (`sample-*.pdf`, regenerate with
`python scripts/generate_sample_knowledge.py`). To switch to the organisation's PDFs,
delete the samples, add the real PDFs, replace the rows in `manifest.csv`, and run the
import again: the samples are retired automatically. Real PDFs are ignored by Git.

## Assistant chat (Phase 7)

`POST /api/v1/chat/messages` answers with the local model (`ollama pull qwen2.5:3b`
once) using read-only tools: ticket search, ticket details, ticket comments and
knowledge search. Tools run with the caller's own access, and every call is audited
as `chat.tool_call`. Run `alembic upgrade head` once to create the chat tables.

Tool names must each start with a different word: Ollama drops tool calls when two
names share a prefix such as `search_` (a unit test checks this).

## Checks

```cmd
python -m pytest
python -m pytest -m ollama -s   :: real-model chat tests, needs Ollama (~3 min)
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

## Repository rules

- Open pull requests into `main`; require at least one review and passing checks before merge.
- Enable GitHub secret scanning and push protection in repository settings if available to the account.
- Review dependency and source changes for secrets, authorization, and data access. Use sanitized fixtures only.
- Keep `.env`, `.venv`, local databases, downloaded models, and service data outside Git. Commit only placeholder values in `.env.example`.
