# Remaining RAG Action Items — Phase-Wise Implementation Roadmap

This document outlines the remaining action items from the RAG challenges analysis, based on direct inspection of `ai_chatbot_backend` and `ai_chatbot_frontend`.

---

## Executive Status Overview

| Status | Total Items |
| :--- | :---: |
| **Completed & Verified** (Hybrid search, Cross-Encoder Reranker, Top-50 candidates, Grounded citations, Metadata filters, Document-level SHA-256 versioning, Boundary chunking, Synonym expansion) | **23** |
| **Partially Implemented** (Document-level vs. section-level diffing, Structural vs. statistical semantic chunking, Search-time vs. pre-index deduplication) | **4** |
| **Completely Remaining** (OCR pipeline, DOCX/XLSX/PPTX parsers, Multi-level hierarchical indexing, Document summaries, LLM multi-query generation) | **5** |

---

## Phase 1: Multi-Format Parsing & Ingestion Expansion

> **Goal:** Expand document ingestion beyond clean PDFs to support Office formats and extract content from scanned documents.

### Action Items
1. **Multi-Format Parsers (DOCX, PPTX, XLSX)**
   - Add parsers under `app/rag/parsers/`:
     - `docx.py` (via `python-docx`)
     - `xlsx.py` (via `openpyxl`)
   - Update `manifest.csv` validation in `app/rag/ingestion/manifest.py` to permit `.docx`, `.xlsx`, and `.pptx` extensions.
   - Map all output to the standardized `ParsedPage` structure to preserve document key, section headers, and metadata.

2. **OCR Fallback Pipeline for Scanned PDFs**
   - Replace the outright rejection in `app/rag/parsers/pdf.py` (`PDF has no extractable text; it may be scanned`) with an OCR engine fallback (e.g. `pytesseract` or `PaddleOCR`).
   - Add OCR confidence validation threshold (skip or flag chunks with confidence < 0.60).
   - Sanitize and normalize OCR-extracted text before feeding into the chunker.

### Acceptance Criteria
- Uploading a `.docx` or a scanned image-only `.pdf` succeeds without parse errors.
- Extracted text accurately appears in `knowledge_documents` and search results with citations.

---

## Phase 2: Ingestion Efficiency & Section-Level Diffing

> **Goal:** Optimize indexing speed and eliminate full-document re-processing overhead on minor edits.

### Action Items
1. **Section-Level Incremental Indexing**
   - Enhance `app/rag/chunking/chunker.py` and `app/rag/ingestion/importer.py` to generate SHA-256 hashes per section instead of solely a whole-file fingerprint.
   - When a document is re-imported:
     - Compare hashes of individual sections against existing Qdrant points.
     - Delete and re-embed only modified/added sections; keep untouched sections untouched.

2. **Parallelized Chunking and Embedding Jobs**
   - Ingest multiple manifest entries concurrently using `asyncio.gather()` or worker task pools rather than a sequential `for entry in manifest:` loop.
   - Utilize existing batched embedding generation (`batch_size = 16`) across parallel document streams.

3. **Pre-Index Duplicate Chunk Suppression**
   - Before inserting vector points into Qdrant, calculate a content hash per chunk.
   - Discard identical boilerplate chunks (e.g., identical copyright or disclaimers repeated across multiple documents).

### Acceptance Criteria
- Modifying a single sentence in a 40-page PDF re-embeds only that section, reducing re-indexing time by > 75%.
- Ingestion of multiple documents executes in parallel.

---

## Phase 3: Advanced Query Expansion & LLM Multi-Query

> **Goal:** Eliminate vocabulary mismatch through model-driven query generation and business term mapping.

### Action Items
1. **LLM Multi-Query Generation**
   - In `app/services/knowledge.py`, add an optional pre-retrieval step:
     - Prompts the LLM (or a lightweight local model) to generate 3 alternative formulations of the user's question from different angles.
   - Execute hybrid retrieval across the original question + generated query variants.
   - Merge candidate pools using Reciprocal Rank Fusion (RRF) before cross-encoder reranking.

2. **Custom Domain / Organization Term Dictionary**
   - Support a configurable `synonyms.json` or database table for organization-specific acronyms (e.g., department codes, proprietary software names) that administrators can edit without code changes.

### Acceptance Criteria
- Colloquial or vaguely worded queries retrieve relevant technical runbooks without requiring exact keyword matches.
- All retrieved candidate pools maintain access boundary filters (customer, site, classification).

---

## Phase 4: Hierarchical & Summary-First Search Architecture

> **Goal:** Reduce search latency on large corpuses by filtering at the document/summary level before diving into fine-grained chunks.

### Action Items
1. **Document-Level Summaries at Ingestion**
   - During ingestion of documents exceeding 10 pages, generate a concise document summary (purpose, scope, covered topics).
   - Store summaries in a dedicated Qdrant collection (`knowledge_summaries`).

2. **Two-Stage Hierarchical Retrieval (Document Summary → Chunk)**
   - **Stage 1**: Search `knowledge_summaries` to identify top 3–5 most relevant documents.
   - **Stage 2**: Restrict chunk-level hybrid search to `document_id`s identified in Stage 1.
   - Keeps vector search fast and scalable even as the corpus grows to thousands of documents.

### Acceptance Criteria
- Search latency remains sub-50ms on large document libraries.
- The chatbot references the overall document context alongside specific page/section citations.
