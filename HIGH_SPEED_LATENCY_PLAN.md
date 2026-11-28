# High-Speed Latency Optimization — Phase-Wise Implementation Plan

This roadmap outlines the exact, practical engineering steps to bring our chatbot's response latency down to sub-second performance (mirroring techniques used by ChatGPT, Gemini, and Claude) without relying on specialized GPU hardware.

---

## Phase 1: Redis Semantic & Retrieval Caching (Target: 1–5 ms retrieval)

> **Goal:** Eliminate repeated vector lookups and embedding computations by leveraging our existing Redis container.

### Concrete Implementation Tasks
1. **Query Fingerprinting & Tenant Isolation**
   - In `app/services/knowledge.py`, generate a cache key combining normalized query text, customer scope, site scope, and allowed classifications:
     `kcache:{customer_id}:{site_id}:{classification_hash}:{query_sha256}`
2. **Redis Context Storage & TTL**
   - Store serialized `KnowledgeSearchResult` lists in Redis with a configurable TTL (e.g., 30 minutes).
   - On incoming search requests, query Redis first. If present (cache hit), return chunks in **< 2ms** without invoking SentenceTransformers or Qdrant.
3. **Cache Invalidation on Ingestion**
   - When a new document version is imported via `KnowledgeImporter`, flush relevant keys (`kcache:*`) so stale document chunks are never served.

---

## Phase 2: In-Memory LLM Keep-Alive & Embedding Warmup

> **Goal:** Eliminate the 5–15 second "cold start" delay when Ollama or PyTorch loads models from disk.

### Concrete Implementation Tasks
1. **Ollama Memory-Locking (`keep_alive: -1`)**
   - In `app/integrations/llm/ollama.py`, add `"keep_alive": -1` to the `/api/chat` payload so Ollama never unloads weights from RAM between queries.
2. **Background Embedding Warmup**
   - Ensure `embedding_warmup = True` in `app/core/config.py` runs a dummy embedding pass during FastAPI startup (`@app.on_event("startup")`) so the very first user turn is instant.

---

## Phase 3: Prompt Caching & Fast Inference Routing (KV Cache Reuse)

> **Goal:** Avoid re-reading large prompt runbooks on every conversation turn.

### Concrete Implementation Tasks
1. **Static System Prompt Separation**
   - Restructure the prompt assembly in `app/services/chat.py` to keep the large, invariant instructions (role definitions, tool schemas, safety rules) strictly at the head of the prompt.
2. **API Provider Prefix Caching**
   - For OpenAI-compatible / hosted endpoints (Gemini / Claude / vLLM), format messages to match provider prefix-cache specifications, enabling 80% faster time-to-first-token.

---

## Phase 4: Frontend Speculative UI & Optimistic Streaming

> **Goal:** Minimize perceived latency so the user sees immediate feedback within 100 ms of hitting enter.

### Concrete Implementation Tasks
1. **Optimistic Message Rendering**
   - Immediately render the user's message in `src/components/assistant/message-thread.tsx` with an active shimmer state.
2. **Instant Tool State Indicators**
   - When `tool_started` arrives over NDJSON, display a subtle pulse indicator showing the exact source being fetched while tokens stream in.
