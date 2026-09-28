# AI Service Assistant — Phase-wise Implementation Plan

**Project repositories**

- Frontend: `C:\\Users\\purv.patel\\Desktop\\ai_frontend`
- Backend: `C:\\Users\\purv.patel\\Desktop\\ai_backend`

**Current status (2026-09-28): Phases 1–3 complete; Phases 4–5 complete locally, waiting on company access; Phase 6 complete with sample PDFs; Phase 7 complete (assets tool deferred); Phase 0 in progress. Next: Phase 8.**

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
| 8 | Frontend product experience | Not started |
| 9 | Evaluation, safety and observability | Not started |
| 10 | Similar incidents | Not started |
| 11 | Controlled ticket automation | Not started |
| 12 | Production hardening and rollout | Not started |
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
- Installed FastAPI and required backend libraries in `ai_backend\.venv`.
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

Start Phase 8 (frontend product experience). On CPU, `qwen2.5:3b` takes roughly 10–100 s per answer; consider a GPU host or streaming responses before the pilot. Replace the sample PDFs when the organisation provides documents. Connect company OIDC (Phase 4) and the Freshservice sandbox (Phase 5) when access arrives; see `docs/DEFERRED_COMPANY_INTEGRATION_CHECKLIST.md`.
