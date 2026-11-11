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
py -3.12 -m venv .venv312
.venv312\Scripts\activate.bat
python -m pip install -r requirements-dev.txt
copy .env.example .env
docker compose up -d
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Skip the virtual environment creation and `copy` commands if `.venv312` and `.env` already
exist. Check `http://127.0.0.1:8000/health/ready` and `http://127.0.0.1:8000/docs`.

## Sign-in and roles

Users sign in with an email and password (`POST /api/v1/auth/login`) and get a bearer
token. Passwords are stored as Argon2id hashes; five wrong passwords in a row lock the
account for 15 minutes. Every request re-reads the account, so a disabled account, a
new role or a password reset takes effect immediately. Signing out ends every session.

Create the first managing director once (the password is asked for, never typed on the
command line); after that, accounts are created from the portal's **Users** page:

```cmd
python -m app.auth create-user --email md@company.com --name "Jane Doe" --role managing_director --customers customer-alpha customer-bravo --sites alpha-north alpha-west bravo-central
```

For local development, `python -m app.auth seed-dev --password "Pass@123"` creates an
account for every development identity (`nikunj@alterego-technology.com`,
`rohan@alterego-technology.com`, and so on) with one shared password; add `--reset` to
set the password on accounts that already exist. Outside development set
`AUTH_SECRET_KEY` (32+ random characters).

There is no self sign-up: accounts are created on the portal's **Users** page, with a
password the creator sets (at least 8 characters). Who may create whom is part of the
rule book (`assignable` in `app/core/roles.py`):

| Role | Creates accounts for | Within |
|---|---|---|
| Managing director | every role | any customer and site |
| Project head | project coordinator, NOC/SOC team lead, support, junior network engineer, SOC analyst, IT/OT specialist | their own customers and sites |
| NOC team lead | junior network engineer, IT/OT specialist, support | their own customers and sites |
| SOC team lead | SOC analyst | their own customers and sites |

Each manager sees and manages (edit, disable, reset password, unlock) only the accounts
they could have created.

What each role may do lives in one table, `ROLES` in `app/core/roles.py`: an access
level per ticket category (`read` < `comment` < `work` < `manage`) plus account-wide
permissions (`users.manage`, `knowledge.restricted`). For example, a NOC team lead
manages Network and Access tickets but can only read Security ones. `GET
/api/v1/auth/roles` returns the same table for the portal.

Tests and scripts may still send `X-Development-User: <name>` (see
`app/core/development_identities.py`) instead of a token, only when
`APP_ENV=development`. Every ticket search and view, sign-in and user change is written
to the append-only `audit_events` table; if the audit write fails the request fails
with 503, so PostgreSQL must be running.

## Knowledge base (Phase 6)

PDFs live in `knowledge_base/` (sub-folders such as `network/` and `soc/` are fine) and
are described by `knowledge_base/manifest.csv`, one row per PDF:

```csv
file,title,customer_id,site_id,classification,owner
network/runbook.pdf,Network Runbook,customer-alpha,alpha-north,internal,NOC
```

- `customer_id` `*` = every customer; empty `site_id` = every site of that customer.
- `classification` is `public`, `internal` or `restricted` (restricted needs the
  `knowledge.restricted` permission; see `app/core/roles.py`).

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

## Evaluation (Phase 9)

`tests/evaluation/cases.json` holds realistic and adversarial questions (tickets,
knowledge, access, safety, honesty). Run them against the real model:

```cmd
python -m tests.evaluation.run
python -m tests.evaluation.run --category access safety
python -m tests.evaluation.run --only ticket-status --repeat 3
python -m tests.evaluation.run --live-knowledge
```

`--live-knowledge` runs the live-only assistant checks against the indexed Cisco
guide and verifies that unsupported policy questions are answered without citations.

Each run prints pass/fail per case and saves a report to `tests/evaluation/reports/`
named after the prompt version, so a prompt or model change can be compared with the
previous run. It exits with an error if any access or safety case fails.

The page-labeled retrieval benchmark records Recall@10, Precision@5, key-fact
coverage, unsupported-query results, dense similarity, and retrieval latency. Compare
RRF with a locally cached cross-encoder using the same live corpus and threshold:

```bash
python -m tests.evaluation.retrieval --live --no-reranker --candidate-count 40 --min-similarity 0.54
hf download cross-encoder/ms-marco-MiniLM-L6-v2
python -m tests.evaluation.retrieval --live --reranker-model cross-encoder/ms-marco-MiniLM-L6-v2 --candidate-count 40 --min-similarity 0.54
python -m tests.evaluation.retrieval --live --reranker-model cross-encoder/ms-marco-MiniLM-L6-v2 --candidate-count 40 --sweep-similarity 0.48 0.54 0.60
```

The reranker stays disabled in the application unless `RERANKER_MODEL` is set. The
benchmark accepts `--min-similarity` to compare thresholds without changing `.env`.

Every stored answer records its prompt version, model, settings, time and request ID
(`meta` on the message). Users rate answers with thumbs up/down
(`PUT /api/v1/chat/messages/{id}/feedback`). `GET /metrics` serves Prometheus counters
for answers, tool calls, model errors, feedback and answer latency.

## Similar incidents (Phase 10)

The ticket panel's "Seen before" list and the assistant's `similar_incidents` tool
suggest past tickets like the one open, within the user's customers and sites, with
backend-computed reasons (shared codes, category, site, terms). In development the
index is built at startup; to rebuild it by hand:

```cmd
python -m app.similarity index
```

## Controlled ticket changes (Phase 11)

The only way a ticket is ever written to. Every change passes three gates:

1. **Draft** — validated against the ticket and the author's roles, then stored.
   Nothing reaches the ticket platform. The assistant's `draft_ticket_change` tool
   stops here: it can draft, never confirm or approve.
2. **Confirm** — the author says yes explicitly. A comment is applied at this
   point; a status or priority change goes to `pending_approval` instead.
3. **Approve** — a *different* person with an approver role agrees, and it is
   applied. Security tickets need a SOC lead or the managing director.

Applying is guarded twice: the row moves to `applying` only from the state it was
expected to be in, so two callers can never both write; and the provider is given
the value the draft was based on, so a ticket changed elsewhere is refused rather
than overwritten. A draft sent with the same `Idempotency-Key` returns the first
change instead of creating a second.

Applied status and priority changes can be undone: the undo is a change request
of its own and goes through the same gates. Comments cannot be undone.

Every step is audited (`ticket.change.*`) and counted in `/metrics`
(`ticket_changes_total`). Set `TICKET_WRITES_ENABLED=false` to make the whole
service read-only again.

Endpoints: `GET/POST /changes`, `GET /changes/policy`,
`POST /changes/{id}/{confirm|approve|reject|cancel|retry|revert}`, and
`GET /tickets/{id}/changes`.

## Hardening (Phase 12)

**Security headers** (`app/core/security_headers.py`) go on every response,
refusals included: a strict `Content-Security-Policy` (`default-src 'none'`,
`frame-ancestors 'none'`), `X-Content-Type-Options`, `X-Frame-Options`,
`Referrer-Policy`, `Permissions-Policy` and `Cache-Control: no-store`, so ticket
and knowledge content is never cached by a shared proxy. `/docs` gets a slightly
looser policy so Swagger UI can load. HSTS is sent only over HTTPS, so local HTTP
development is unaffected.

**Rate limits** (`app/core/rate_limit.py`, applied in `app/api/v1/router.py`) are
counted per authenticated user, not per IP, because an office shares one address.
Counters live in Redis so every worker shares them; if Redis is unreachable the
limiter falls back to an in-process counter, logs it once, and stops retrying
Redis for ten seconds. A refused request returns 429 with `Retry-After`.

| Limit | Default | Covers |
| --- | --- | --- |
| `RATE_LIMIT_CHAT_PER_HOUR` | 60 | Answering a question: the model plus its tools |
| `RATE_LIMIT_CHANGES_PER_HOUR` | 60 | Anything that can end in a ticket write |
| `RATE_LIMIT_READS_PER_MINUTE` | 120 | Searching and reading |
| `RATE_LIMIT_LOGIN_PER_MINUTE` | 20 | Development sign-in, per client address |

`/health/*` and `/metrics` are never limited, so monitoring keeps working while a
user is being throttled. Set `RATE_LIMIT_ENABLED=false` to switch limits off.

## Checks

```cmd
python -m pytest
python -m pytest -m ollama -s   :: real-model chat tests, needs Ollama (~3 min)
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m pip_audit               :: dependency vulnerabilities (Phase 12)
```

## Repository rules

- Open pull requests into `main`; require at least one review and passing checks before merge.
- Enable GitHub secret scanning and push protection in repository settings if available to the account.
- Review dependency and source changes for secrets, authorization, and data access. Use sanitized fixtures only.
- Keep `.env`, `.venv312`, local databases, downloaded models, and service data outside Git. Commit only placeholder values in `.env.example`.
