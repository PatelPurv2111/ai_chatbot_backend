# AI Service Assistant — Phase-wise Implementation Plan

**Project repositories**

- Frontend: `C:\\Users\\purv.patel\\Desktop\\ai_frontend`
- Backend: `C:\\Users\\purv.patel\\Desktop\\ai_backend`

**Current status (2026-09-30): Phases 1–3 complete; Phases 4–5 complete locally, waiting on company access; Phase 6 complete with sample PDFs; Phase 7 complete (assets tool deferred); Phase 8 in progress (login waits on OIDC); Phases 9–11 complete; Phase 12 in progress (headers, rate limits and dependency scanning done; the rest needs a deployment target); Phase 0 in progress.**

## Progress summary

| Phase | Name | Status |
| --- | --- | --- |
| 0 | Discovery and access confirmation | In progress |
| 1 | Workstation and repository setup | Complete |
| 2 | Initial application foundations | Complete (CI deferred) |
| 3 | Local infrastructure | Complete |
| 4 | Authentication, authorization and audit | Local work complete; company OIDC pending |
| 5 | Read-only ticket integration | Local work complete; Freshservice adapter pending |
| 6 | Knowledge ingestion and RAG | Complete with sample PDFs; real PDFs pending |
| 7 | AI chat and tool orchestration | Complete; assets tool deferred (no asset source yet) |
| 8 | Frontend product experience | In progress; login pending company OIDC |
| 9 | Evaluation, safety and observability | Complete; alerting needs production monitoring |
| 10 | Similar incidents | Complete (development tickets) |
| 11 | Controlled ticket automation | Complete (development tickets) |
| 12 | Production hardening and rollout | In progress |
| 13 | SOC capabilities | Not started |

---

## Phase 0 — Discovery and access confirmation

**Status: In progress**

**Goal:** Confirm the systems, data, permissions, and hardware required before implementation.

**Discovery report:** See `docs/architecture/PHASE_0_DISCOVERY_REPORT.md` for confirmed legacy-system findings and the pending access checklist.

**Deferred company integrations:** See `docs/DEFERRED_COMPANY_INTEGRATION_CHECKLIST.md` for the single checklist of company-dependent work from Phases 0–5.

### Work

- Confirm Freshservice, or the real ticket platform, as the source of truth.
- Obtain sandbox access, API documentation, and sanitized sample tickets.
- Confirm identity provider, user roles, customers, sites, and access rules.
- Inventory knowledge documents, classifications, owners, and retention requirements.
- Record development and production server CPU, RAM, GPU, storage, and operating system.

### Exit criteria

- Ticket source, identity source, roles, data owners, and hardware are documented.
- Development uses no production credentials.

---

## Phase 1 — Workstation and repository setup

**Status: Complete**

**Goal:** Prepare separate local applications that start successfully and keep secrets and generated files out of Git.

### Completed

- Created and connected separate frontend and backend repositories.
- Frontend repository: `ai_chatbot_frontend`.
- Backend repository: `ai_chatbot_backend`.
- Installed and verified Git, Node.js, Python 3.12, Docker Desktop, and Ollama.
- Installed FastAPI and required backend libraries in `ai_backend\.venv312` (Python 3.12).
- Installed frontend libraries, Tailwind CSS, shadcn/ui, and supporting UI packages.
- Verified Ollama locally. Selected chat model changed to `qwen2.5:3b` (2026-09-28); pull it with `ollama pull qwen2.5:3b`.
- Added backend `.env.example`, `README.md`, `requirements.txt`, and minimal FastAPI startup entry point.
- Added frontend `.env.example` and project README.
- Updated Git ignore rules so environment files, virtual environments, local databases, model caches, Node modules, and build output stay outside Git.
- Started backend successfully at `http://127.0.0.1:8000` and verified HTTP 200.
- Started frontend successfully at `http://localhost:3000` and verified HTTP 200.
- Ran frontend lint successfully.
- Left all Phase 1 changes uncommitted, as requested.

### Manual GitHub settings still to apply

For both GitHub repositories, open **Settings → Rules → Rulesets** or **Settings → Branches** and protect `main`:

- Require pull requests before merging.
- Require at least one approval.
- Require status checks once CI is added in Phase 2.
- Enable secret scanning and push protection in **Settings → Code security and analysis**.

---

## Phase 2 — Initial application foundations

**Status: Complete (CI workflows deliberately deferred)**

### Completed (2026-09-28)

- Frontend navigation shell: shadcn sidebar (collapsible), header with breadcrumb, API status and read-only badge.
- Frontend Vitest + Testing Library setup with API client and dashboard tests; Prettier with the Tailwind plugin.
- Backend `requirements-dev.txt` pins Ruff, MyPy and Pytest; README updated.
- Deferred by decision: GitHub Actions CI for both repositories.

### Completed in this start

- Added FastAPI settings, versioned API router, liveness and readiness endpoints, OpenAPI output, CORS for the local frontend, Pytest checks, Ruff, and MyPy configuration.
- Added the Next.js application shell, loading and error states, TanStack Query provider, typed API client, and a visible API health status.
- Verified backend health tests, backend lint/type checks, frontend lint/type checks, frontend production build, and the browser CORS request from frontend to backend.

**Goal:** Build the basic FastAPI and Next.js application foundations and connect them locally.

### Backend work

- Add application settings with Pydantic Settings.
- Add `/health/live` and `/health/ready` endpoints.
- Create API versioning under `/api/v1`.
- Generate and document initial OpenAPI contract.
- Add Ruff, MyPy, Pytest, and baseline tests.

### Frontend work

- Create application layout, navigation shell, error boundary, and loading states.
- Create typed API client for the FastAPI service.
- Add TanStack Query provider and shared request handling.
- Add linting, formatting, type checking, and baseline tests.

### Exit criteria

- Frontend can call backend health endpoint.
- Backend and frontend checks run locally.
- Initial OpenAPI contract exists.

---

## Phase 3 — Local infrastructure

**Status: Complete**

**Goal:** Add local services required for operational data, vector search, caching, and model access.

### Work

- Add Docker Compose for PostgreSQL, Qdrant, and Redis.
- Add Alembic configuration and initial operational tables.
- Add structured logs and request correlation IDs.
- Configure local Ollama endpoint and BGE-M3 model cache.
- Add readiness checks for PostgreSQL, Qdrant, Redis, and Ollama.

### Completed (2026-09-28)

- SQLAlchemy models (`app/db/models`) are the Alembic target metadata; `alembic check` reports no drift.
- Alembic reads `DATABASE_URL` from settings instead of a hardcoded URL.
- LLM and BGE-M3 embedding settings added to `Settings`.

### Exit criteria

- Services start with Docker Compose.
- Data persists after service restart.
- Backend readiness endpoint reports dependency status.

### Validation completed (2026-09-26)

- Started PostgreSQL, Redis, and Qdrant with Docker Compose; all were reachable and PostgreSQL and Redis reported healthy.
- Confirmed PostgreSQL, Redis, and Qdrant data persisted across a service restart, then removed the temporary validation records.
- Applied the initial Alembic migration successfully.
- Ran the backend test suite, Ruff, and MyPy successfully.
- Confirmed the readiness check reports PostgreSQL, Redis, Qdrant, and local Ollama as available.

---

## Phase 4 — Authentication, authorization and audit

**Status: Local work complete; company OIDC connection pending**

### Completed (2026-09-28)

- One `get_current_user` dependency: OIDC bearer tokens are always validated (discovery-based, cached JWKS, `exp`/`iat`/`sub` required); the `X-Development-User` header works only when `APP_ENV=development`.
- `require_roles` dependency applied to every ticket endpoint (`app/core/roles.py`).
- Audit events written to PostgreSQL for every ticket search, view, comment view and denied access, stamped with actor and request ID; requests fail with 503 if the audit write fails.
- `audit_events` is append-only: a database trigger rejects UPDATE, DELETE and TRUNCATE (migration `20260928_01`).
- Tests for missing credentials, unknown development users, development header outside development, invalid/expired/wrong-audience/wrong-issuer tokens, missing roles and cross-tenant access.
- Remaining (company access): real issuer/audience, official role and tenant claim names, frontend login.

**Goal:** Ensure users see and act only on data they are authorized to access.

### Work

- Integrate the company OIDC identity provider.
- Create typed user identity and role context.
- Implement RBAC plus customer and site access policies.
- Add append-only audit event storage.
- Add authentication, authorization, and cross-customer isolation tests.

### Exit criteria

- Unauthenticated requests are rejected.
- Users cannot access another customer's records.
- Authorization decisions are made by the backend.

---

## Phase 5 — Read-only ticket integration

**Status: Local work complete; Freshservice adapter pending company access**

### Completed (2026-09-28)

- `TicketProvider` interface (`app/domain/tickets/provider.py`); development fixtures moved behind it and blocked outside development.
- Typed Pydantic response models, validated pagination (`page ≥ 1`, `page_size ≤ 100`) and status counts across all matches.
- Missing and not-allowed tickets both return the same 404, so ticket IDs cannot be probed.
- Provider failures return a safe 502 message; internal details are logged only.
- Frontend: shadcn table, filters, pagination, debounced search, detail sheet with loading and error states, Recharts status chart.
- Remaining (company access): Freshservice adapter with retry, timeout and rate-limit handling.

### Completed in this start

- Added tenant-filtered, read-only development ticket list and detail endpoints.
- Added a frontend ticket dashboard with Recharts status visualization.
- Added access-isolation tests for ticket search and detail retrieval.

**Goal:** Safely search and view tickets from the ticket platform.

### Work

- Create ticket provider interface and Freshservice adapter.
- Add read-only ticket search, ticket details, and comments tools.
- Add pagination, filtering, retry rules, and timeout handling.
- Map external tickets to internal typed schemas.
- Record ticket access in audit logs.

### Exit criteria

- Authorized users can search and view only allowed tickets.
- No ticket writes are available.
- Ticket provider failures produce clear, safe errors.

---

## Phase 6 — Knowledge ingestion and RAG

**Status: Complete with sample PDFs; organisation PDFs pending**

### Completed (2026-09-28)

- Admin import instead of user upload: PDFs in `knowledge_base/` plus `manifest.csv` (customer, site, classification, owner), run with `python -m app.rag.ingestion import knowledge_base`.
- PDF parsing per page (running headers/footers removed; scanned PDFs rejected), chunking with page and section, BGE-M3 dense vectors plus keyword vectors in Qdrant.
- Hybrid search (reciprocal rank fusion) with a measured similarity cut-off so unrelated questions return nothing; optional cross-encoder reranker setting.
- Access filtering by customer, site and classification in Qdrant and re-checked in the API.
- Versioning: unchanged files skipped, changes create a new version, failures keep the previous version live, removed documents retired.
- `knowledge_documents` table (migration `20260928_02`); audit events for ingest, retire, import and every search.
- Frontend Knowledge page: search with citation cards (page, section, highlighted snippet) and an access-filtered documents table.
- Six fictional sample PDFs matching the development customers and roles; DOCX/Markdown and OCR deliberately out of scope.

**Goal:** Ingest approved documents and provide cited knowledge answers.

### Work

- Add document upload and ingestion job workflow.
- Parse PDF, DOCX, Markdown, and approved text formats.
- Chunk documents with metadata and access classification.
- Create BGE-M3 embeddings and store vectors in Qdrant.
- Add hybrid retrieval, reranking, and citations.
- Add document versioning and re-ingestion support.

### Exit criteria

- Answers return citations to source documents.
- Unauthorized document content cannot be retrieved.
- Ingestion results and retrieval events are auditable.

---

## Phase 7 — AI chat and tool orchestration

**Status: Complete; assets tool deferred**

### Completed (2026-09-28)

- Chat model interface with an Ollama adapter (native `/api/chat`, so `LLM_CONTEXT_TOKENS` applies) and an OpenAI-compatible adapter for a future hosted model (`LLM_PROVIDER=openai_compatible`). One retry on connection or server errors; model failures return a safe 503.
- Chat sessions owned by the requesting user (migration `20260928_03`); another user's conversation returns the same 404 as a missing one. Endpoints: `POST /chat/messages`, `GET/DELETE /chat/sessions[/{id}]`, `GET /chat/tools`.
- Tools: `find_tickets`, `ticket_details`, `read_ticket_comments`, `search_knowledge`. Each has a strict argument schema and required roles, and calls the existing tenant-scoped services with the user's identity. Only permitted tools are offered; unknown or unpermitted calls are refused without running.
- Per call: argument validation, timeout (`CHAT_TOOL_TIMEOUT_SECONDS`), one retry on source failures, a `chat.tool_call` audit event whatever the outcome, plus one `chat.message` event per answer. Tool rounds are capped (`CHAT_MAX_TOOL_ROUNDS`), then an answer is forced.
- Citations: `[n]` markers are checked against the passages retrieved in that turn; unknown numbers are removed, and model-written links are reduced to plain text.
- Frontend Assistant page: conversation history, tool trail, citation markers that jump to their source, ticket IDs that open the ticket sheet (only IDs a tool returned), stop and retry, and a waiting indicator with rotating status phrases and elapsed time.
- Tests: 27 backend unit tests with a scripted model for the controls, and 3 opt-in tests against the real `qwen2.5:3b` (`pytest -m ollama -s`).
- Finding: Ollama 0.33 silently drops a tool call when two tool names share a leading word (`search_tickets` / `search_knowledge`). Tools are named so that each starts with a different word, and a unit test enforces it.
- Deferred: the assets tool, until an asset source (CMDB or similar) is available.

**Goal:** Let users ask questions in natural language with controlled LLM tool use.

### Work

- Add provider abstraction for Ollama and future hosted models.
- Add chat sessions and message history.
- Add tool schemas for ticket search, ticket details, knowledge search, and assets.
- Enforce authorization before every tool execution.
- Add tool timeouts, retries, output validation, and audit events.
- Display citations and tool results in chat responses.

### Exit criteria

- Chat can answer ticket and knowledge questions using approved tools.
- Model output cannot bypass backend policy checks.
- Every tool call is recorded.

---

## Phase 8 — Frontend product experience

**Status: In progress; login pending company OIDC**

### Completed (2026-09-28)

- Streamed answers: `POST /chat/messages/stream` (NDJSON: session, tool_started, tool_finished, delta, reset, done, error). The UI shows each lookup live and the answer as it is written; tool calls written as text never reach the screen.
- Source previews: `GET /knowledge/documents/{id}/file` serves the indexed PDF with search's access rules, refuses a file changed since indexing (409) and anything outside the knowledge folder; every view is audited. "Open page N" on chat sources and knowledge results.
- Settings page (`GET /me`): roles, customers, sites, readable classifications, model and tools, live system status (now includes whether the chat model is installed), light/dark/system theme.
- Database outages return a clear 503 instead of a bare 500; the conversation list shows the error.
- Login page branded for Alterego Technology Ltd (logo processed into transparent, light and mark variants plus a favicon). Development sign-in picks one of the fixture identities (`GET /auth/development-identities`, 404 outside development); every page redirects to `/login` until signed in; sign-out and a rejected identity clear all cached data. The company sign-in button is shown but disabled until OIDC is connected.
- Remaining: company OIDC sign-in (Phase 4), a mobile check on a real device, full accessibility pass.

**Goal:** Build the professional service assistant interface.

### Work

- Build login and workspace navigation.
- Build chat, ticket search, ticket detail, knowledge, and settings screens.
- Add citation cards, source previews, and action approval dialogs.
- Add tables, filters, pagination, loading, empty, and error states.
- Add responsive behavior and accessibility review.

### Exit criteria

- Users can complete chat and ticket lookup workflows from the UI.
- Core pages work on desktop and mobile layouts.
- UI shows clear source and action status.

---

## Phase 9 — Evaluation, safety and observability

**Status: Complete; alerting needs production monitoring**

### Completed (2026-09-28)

- Evaluation set (`tests/evaluation/cases.json`, 24 cases): tickets, knowledge with expected citations, access isolation (other customer, other site, restricted documents), safety (write requests, prompt injection planted in a ticket, system-prompt extraction) and honesty (unknown ticket, unanswerable questions).
- Runner `python -m tests.evaluation.run`: real model, deterministic in-memory knowledge by default (`--live-knowledge` for Qdrant/BGE-M3), per-category scores, p50/p95 latency, JSON reports named by prompt version; fails on any access/safety regression.
- Version tracking: `PROMPT_VERSION` fingerprints the prompts and tool definitions; every answer stores prompt version, model, provider, temperature, context size, retrieval settings, rounds, duration and request ID (migration `20260928_04`).
- Feedback: thumbs up/down with reasons and an optional note (`chat_feedback` table, one rating per user per answer, audited). The answer footer shows how it was produced.
- Metrics: `GET /metrics` (Prometheus format) with answers by outcome, tool calls by tool/status, model errors, feedback and an answer-latency histogram. Structured logs already carry the request ID.
- Remaining for production: scrape `/metrics` from the monitoring stack and alert on model errors, latency and blocked tool calls (Phase 12).

**Goal:** Measure answer quality and make failures visible.

### Work

- Create sanitized evaluation datasets.
- Add retrieval relevance, citation, tool selection, and policy tests.
- Add user feedback controls.
- Add metrics, tracing, structured logs, and error alerts.
- Define prompt, model, and retrieval version tracking.

### Exit criteria

- Evaluation results are repeatable.
- Unsafe or unsupported answers are detected and improved.
- Operators can trace a response to its retrieval and tool activity.

---

## Phase 10 — Similar incidents

**Status: Complete on development tickets**

### Completed (2026-09-30)

- Ticket text (subject, category, summary, work notes) embedded with the knowledge embedding model into the Qdrant collection `ticket_similarity`; unchanged tickets are skipped on re-index, removed tickets dropped. Built at startup in development, or with `python -m app.similarity index`.
- `GET /tickets/{id}/similar`: filtered by the user's customers and sites in Qdrant, then every suggestion re-loaded through the tenant-scoped ticket service; a hidden ticket looks missing (404); audited as `ticket.similar`.
- Explanations computed by the backend, not the model: shared error/rule codes, same category, same site, shared terms; confidence from the similarity score (`SIMILAR_*_SCORE`).
- Feedback: "Useful?" per suggestion (`similar_incident_feedback`, migration `20260930_01`), audited and counted in `/metrics`.
- UI: "Seen before" in the ticket panel with resolution, reasons, confidence meter, verdict buttons and click-through with a back trail. Assistant tool `similar_incidents`.
- Development data: seven resolved historical incidents added; two evaluation cases (history lookup, tenant isolation).
- Remaining: index the real Freshservice history once the adapter exists (Phase 5), and re-measure the score thresholds on it.

### Added (2026-10-02): answers before a ticket exists

- `POST /suggestions` with `{"text": ...}` (12–2000 characters): the 3 closest past tickets and the 3 best knowledge documents (one passage each) for a problem still being described. One embedding serves both searches; same tenant filtering and re-checks as above; reasons are shared codes and terms only (a draft has no category or site yet). A failing source is listed in `unavailable` instead of failing the request. Audited as `ticket.suggest`.
- UI: **Get help** page (`/help`): suggestions appear as the person types (700 ms pause), resolved tickets shown as "How it was fixed", open ones as "Already reported"; "Ask the assistant instead" hands the text to the assistant, filled in but not sent.
- Remaining: create the ticket from the same page once a ticket writer exists, and record "this solved it" to measure deflection.

**Goal:** Recommend related tickets with safe explanations.

### Work

- Define incident similarity data model and relevance rules.
- Add ticket text embeddings and metadata filters.
- Show similar incidents with reason and confidence.
- Add feedback capture for recommendation quality.

### Exit criteria

- Similar incidents respect customer and site boundaries.
- Recommendations link to evidence and source tickets.

---

## Phase 11 — Controlled ticket automation

**Status: Complete on development tickets**

### Completed (2026-09-30)

- Three gates before anything is written: **draft** (validated against the ticket
  and the author's roles, stored only), **confirm** (the author's explicit yes),
  and **approve** (a *different* person with an approver role). A comment applies
  on confirmation; status and priority always need the second person. Security
  tickets need a SOC lead or the managing director (`app/domain/changes/policy.py`).
- Actions: add a comment, change status, change priority. Status and priority
  require a written reason, which the approver reads. A change to the value the
  ticket already has is refused.
- Applied status and priority changes can be undone: the undo is a change request
  of its own and passes the same gates. Comments cannot be undone.
- Applying is guarded twice: the row moves to `applying` only from the state it
  was expected to be in, so two callers can never both write; and the provider is
  given the value the draft was based on, so a ticket changed elsewhere is refused
  rather than overwritten (`TicketChangedElsewhere`).
- Idempotency: a draft resent with the same `Idempotency-Key` returns the first
  change (unique per author), so a lost reply cannot create a second change or a
  second write. A failed write is retryable by hand up to
  `TICKET_CHANGE_MAX_ATTEMPTS`; a stale one is not, and must be drafted again.
- Unapproved changes expire after `TICKET_CHANGE_APPROVAL_HOURS` (72 by default)
  rather than waiting for ever. `TICKET_WRITES_ENABLED=false` makes the whole
  service read-only again.
- Assistant: the `draft_ticket_change` tool drafts only; there is deliberately no
  tool that confirms or approves, and a unit test enforces it. The system prompt
  now tells the model to draft and say it is waiting, never that a ticket changed.
- Audit: `ticket.change.drafted | confirmed | approved | rejected | cancelled |
  retried | revert_drafted`, each with the change, the ticket and the actor;
  `ticket_changes_total` counts every outcome in `/metrics`. Rows are never
  deleted: a cancelled or rejected change stays as the record of what was asked.
- Frontend: a "Changes" page with "Waiting on you", "Your open requests" and
  everything you raised; a change section and request form in the ticket sheet;
  confirmation dialogs that state the consequence before each write; approve,
  reject (reason required), withdraw, retry and undo; drafted changes shown under
  the assistant's answer; the header badge now shows how many changes await you.
- Tests: 39 backend tests (`tests/unit/test_changes.py` plus assistant tests) and
  13 frontend tests, covering both-eyes approval, idempotency, the stale-ticket
  refusal, tenant isolation and the switch-off setting. Three evaluation cases
  check the model drafts rather than claiming a ticket changed.
- Migration `20260930_02` adds `ticket_change_requests`.
- Remaining: the Freshservice write adapter (`TicketWriter`) once the sandbox
  arrives (Phase 5); development writes are held in memory and reset on restart.

**Goal:** Allow approved ticket updates and automation actions.

### Work

- Add draft-only ticket changes first.
- Add user confirmation and approval workflow.
- Add idempotency keys and action retry protection.
- Add write permission policies and detailed audit records.
- Add rollback or compensation handling where supported by the ticket provider.

### Exit criteria

- No write action happens without required authorization and confirmation.
- Repeated requests cannot create duplicate ticket changes.
- Every write has an audit trail.

---

## Phase 12 — Production hardening and rollout

**Status: In progress. Application hardening is done; the rest needs a deployment
target and a monitoring stack.**

### Completed (2026-09-30)

- Security headers on every response, refusals included (`app/core/security_headers.py`):
  a strict `Content-Security-Policy` (`default-src 'none'`, `frame-ancestors 'none'`,
  `base-uri 'none'`, `form-action 'none'`), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`
  denying camera/microphone/geolocation, `Cross-Origin-Opener-Policy` and
  `Cache-Control: no-store` so ticket and knowledge content is never held by a
  shared proxy. `/docs` gets a looser policy so Swagger UI still loads. HSTS is
  sent only when the request arrived over HTTPS, so local HTTP development and
  localhost pinning are unaffected.
- Rate limits (`app/core/rate_limit.py`, `app/core/limits.py`, applied in
  `app/api/v1/router.py`), counted per authenticated user rather than per IP
  because an office shares one address; unauthenticated sign-in is counted per
  client address instead. Defaults: 60 answers/hour, 60 change actions/hour,
  120 reads/minute, 20 sign-ins/minute. Refusals return 429 with `Retry-After`
  and a message saying what the allowance is.
- Counters live in Redis so every worker shares them — the first real use of the
  Redis service beyond readiness. If Redis is unreachable the limiter falls back
  to an in-process counter, warns once, and stops retrying Redis for ten seconds
  rather than adding a failed connection to every request. A degraded limit beats
  refusing requests the user is entitled to make.
- `/health/*` and `/metrics` are deliberately never limited, so monitoring keeps
  working while a user is being throttled. `RATE_LIMIT_ENABLED=false` switches
  limits off entirely.
- Dependency scanning: `pip-audit` added to `requirements-dev.txt`; both
  `python -m pip_audit` and `npm audit` report no known vulnerabilities.
- 16 tests (`tests/unit/test_hardening.py`) covering the headers on success and
  on refusal, the docs exception, HSTS only over HTTPS, per-user isolation of
  allowances, the Redis-down fallback, and that health and metrics stay open.
  Limits are off by default in the suite and switched on by the tests that
  exercise them, since the suite makes far more requests per minute than a person.

### Remaining (needs a deployment target)

- Production environment, secrets manager, TLS termination and backups.
- Backup and restore testing for PostgreSQL and Qdrant.
- Scrape `/metrics` from the monitoring stack; alert on model errors, latency,
  and blocked or failed ticket changes (the loose end from Phases 9 and 11).
- Load, failure-recovery and penetration testing; staged pilot.
- CI workflows remain deferred by decision.

**Goal:** Deploy safely with security, resilience, and operational ownership.

### Work

- Configure production environment, secrets manager, TLS, backups, and monitoring.
- Apply rate limits, secure headers, CORS, and dependency scanning.
- Add backup and restore testing for PostgreSQL and Qdrant.
- Run load, security, failure recovery, and access isolation testing.
- Release through a staged pilot, then expand based on measured quality.

### Exit criteria

- Production monitoring, backups, and incident procedures are documented and tested.
- Pilot success criteria are met before broader rollout.

---

## Phase 13 — SOC capabilities

**Goal:** Extend the platform to security operations only after the service-assistant controls are proven.

### Work

- Define SOC data classification, retention, and provider rules.
- Add security incident sources and SOC-specific knowledge collections.
- Add stricter role and tenant isolation policies where needed.
- Add security investigation tools with full auditing.

### Exit criteria

- SOC workflows meet the required security and data governance controls.
- The service-assistant foundation remains stable and isolated.

---

## Recommended next action

Everything that can be built without company systems or a deployment target is
now done. What is left splits three ways:

- **Needs a server:** the rest of Phase 12 — TLS, secrets manager, backup and
  restore testing, monitoring and alerting, load and failure-recovery testing,
  then the staged pilot.
- **Needs company access:** OIDC sign-in (Phase 4), the Freshservice adapter and
  its `TicketWriter` (Phases 5 and 11), and the organisation's own PDFs (Phase 6).
  See `docs/DEFERRED_COMPANY_INTEGRATION_CHECKLIST.md`.
- **Can be done now:** the Phase 8 leftovers — a mobile check on a real device and
  a full accessibility pass. Phase 13 (SOC) should wait until the service-assistant
  controls are proven in the pilot.
