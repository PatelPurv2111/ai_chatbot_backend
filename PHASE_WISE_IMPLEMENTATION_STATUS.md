# AI Service Assistant — Phase-wise Implementation Plan

**Project repositories**

- Frontend: `C:\\Users\\purv.patel\\Desktop\\ai_frontend`
- Backend: `C:\\Users\\purv.patel\\Desktop\\ai_backend`

**Current status: Phase 0 and Phase 4 in progress; Phases 1–3 complete**

## Progress summary

| Phase | Name | Status |
| --- | --- | --- |
| 0 | Discovery and access confirmation | In progress |
| 1 | Workstation and repository setup | Complete |
| 2 | Initial application foundations | Complete |
| 3 | Local infrastructure | Complete |
| 4 | Authentication, authorization and audit | In progress |
| 5 | Read-only ticket integration | Not started |
| 6 | Knowledge ingestion and RAG | Not started |
| 7 | AI chat and tool orchestration | Not started |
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
- Verified Ollama and local `qwen3:8b` model.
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

**Status: In progress**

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

**Status: In progress**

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

Start Phase 2: create FastAPI settings and health endpoints, then add the Next.js application shell and typed API client.
