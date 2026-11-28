# API Quality, Status Code & Latency Optimization Plan

This roadmap provides a comprehensive audit and phase-wise engineering plan across all endpoints in `ai_chatbot_backend` and client consumers in `ai_chatbot_frontend`.

---

## 1. Audit Summary & Key Findings

| Area | Endpoint(s) | Current Behavior | Gap / Issue Identified | Target State |
| :--- | :--- | :--- | :--- | :--- |
| **Document Preview & Retrieval** | `GET /api/v1/knowledge/documents/{id}/file` | Always raises `HTTP 404 "PDF viewing and download are disabled"` | Fails unit tests (`test_knowledge_api.py`) and causes frontend PDF preview sheet in `ai_chatbot_frontend` to fail with 404 | Restore tenant-isolated `FileResponse` with path-traversal prevention, SHA-256 integrity validation, and `Cache-Control: private, no-store`. |
| **Knowledge Search Snippet** | `GET /api/v1/knowledge/search` | `KnowledgeSearchResult.snippet` has `Field(exclude=True)` | Excludes snippet from JSON response; breaks frontend highlight cards (`CitationCard`) and breaks `test_search_returns_cited_passage` | Re-enable `snippet: str` in `KnowledgeSearchResult` so search responses carry highlightable context while keeping internal raw `text` excluded. |
| **Audit Log Resilience** | `POST /api/v1/chat/messages` | Catch-all for `HTTPException` inside NDJSON generator logs error | If database or audit log drops mid-stream, client receives truncated stream with uninformative drop | Provide a typed `{"type": "error", "message": "..."}` stream event before stream termination so frontend can show recovery options. |
| **Error Format Normalization** | Global FastAPI Exception Handlers | Handlers in `app/main.py` return `{"detail": "..."}` but validation returns `{"detail": [...]}` | Frontend `errorMessage()` expects single string `detail`; raw pydantic arrays show as generic failure message | Add a unified `RequestValidationError` handler that formats pydantic field error messages into clear, human-readable strings (e.g., `"Field 'q' must be at least 2 characters"`). |
| **HTTP Status Code Precision** | Auth, Tickets, Changes, Users | Missing items return 404; unauthorized returns 401; forbidden returns 403; conflicts return 409 | Good baseline, but verify all IDs cannot be probed (tenant timing attacks) and ensure 204 No Content has no body | Standardize status code semantics across all endpoints; ensure consistent headers (`WWW-Authenticate`, `ETag`, `Cache-Control`). |
| **High-Throughput Read Caching** | `/api/v1/auth/roles`, `/api/v1/changes/policy` | Queries database/in-memory catalogs on every request | Policy and roles rarely change during runtime | Add `Cache-Control: public, max-age=300` headers and in-memory static response caching to eliminate repeated serialization. |

---

## 2. Phase-Wise Implementation Plan

### Phase 1: Knowledge API & Document Preview Restoration
- **Task 1.1**: In `app/schemas/knowledge.py`, change `snippet: str = Field(exclude=True)` to `snippet: str = ""` (keeping `text: str = Field(default="", exclude=True)` and `dense_similarity: float | None = Field(default=None, exclude=True)`).
- **Task 1.2**: In `app/api/v1/knowledge.py`, restore the full implementation of `document_file`:
  - Fetch verified document record via `service.document_file(user, document_id, settings.knowledge_base_dir)`.
  - Check file integrity via SHA-256 digest vs recorded hash (returns 409 Conflict if modified).
  - Return `FileResponse` with `application/pdf`, `inline`, and `Cache-Control: private, no-store`.
  - Handle `DocumentNotAvailable` with uniform 404 and security audit denial log.
- **Verification**: Run `PYTHONPATH=. .venv312/bin/pytest tests/unit/test_knowledge_api.py`.

### Phase 2: Error Format Normalization & Validation Handling
- **Task 2.1**: In `app/main.py`, add custom exception handlers for:
  - `RequestValidationError` (HTTP 422): Flatten Pydantic validation errors into clean user-facing sentences (`f"{err['loc'][-1]}: {err['msg']}"`).
  - `HTTPException`: Standardize structure with `{"detail": str, "code": status_code, "request_id": request_id}` while preserving backward compatibility.
- **Task 2.2**: In `ai_chatbot_frontend/src/lib/api/client.ts`, update `errorMessage()` to handle both string `detail` and array `detail` gracefully.
- **Verification**: Run all authentication, user creation, and change validation unit tests.

### Phase 3: Status Code Hardening & Information Leak Prevention
- **Task 3.1**: Audit all routes in:
  - `app/api/v1/tickets.py`: Confirm 404 is uniformly returned for missing vs unpermitted tickets.
  - `app/api/v1/chat.py`: Ensure feedback 404 does not leak whether a message ID exists in another user's session.
  - `app/api/v1/users.py`: Verify limited managers receive 404 when querying user IDs outside their customer/site scope.
- **Task 3.2**: Ensure DELETE / PUT 204 endpoints strictly return empty `Response(status_code=204)`.
- **Verification**: Run `test_tickets.py`, `test_chat.py`, `test_users.py`, `test_changes.py`.

### Phase 4: API Response Speed & Cache Headers
- **Task 4.1**: Add `Cache-Control` headers for static/catalog endpoints:
  - `/api/v1/auth/roles` -> `Cache-Control: private, max-age=3600`
  - `/api/v1/changes/policy` -> `Cache-Control: private, max-age=60`
  - `/api/v1/chat/tools` -> `Cache-Control: private, max-age=600`
- **Task 4.2**: In `app/api/v1/knowledge.py` and `app/api/v1/suggestions.py`, leverage the Phase 1 Redis Retrieval Cache so repeated suggestions and search queries return within **1–3 ms**.
- **Verification**: Run benchmark tests and frontend vitest suite.
