"""Access-filtered hybrid search over imported knowledge, with citations."""

import hashlib
import re
import uuid
from collections import Counter
from pathlib import Path

from fastapi import Depends

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.rag.citations.snippets import SNIPPET_LENGTH, query_terms, snippet
from app.rag.embeddings.dense import Embedder, get_sentence_transformer_embedder
from app.rag.reranking.reranker import (
    NoopReranker,
    Reranker,
    get_cross_encoder_reranker,
)
from app.rag.retrieval.access import can_read, qdrant_filter
from app.rag.retrieval.cache import RetrievalCache
from app.rag.retrieval.expansion import DomainDictionary
from app.rag.retrieval.store import (
    KnowledgeStore,
    ScoredChunk,
    get_qdrant_client,
)
from app.repositories.knowledge import (
    READY,
    DocumentRecord,
    DocumentRepository,
    SqlDocumentRepository,
)
from app.schemas.knowledge import (
    Citation,
    KnowledgeDocumentOut,
    KnowledgeSearchResponse,
    KnowledgeSearchResult,
)


class KnowledgeUnavailable(Exception):
    """Qdrant or the embedding model failed. Details are logged, never returned."""


class DocumentNotAvailable(Exception):
    """Missing, retired, superseded or not readable by this user (merged on purpose)."""


class DocumentChanged(Exception):
    """The PDF on disk is no longer the version that was indexed and cited."""


class KnowledgeService:
    def __init__(
        self,
        store: KnowledgeStore,
        embedder: Embedder,
        reranker: Reranker,
        repository: DocumentRepository,
        min_similarity: float | None = None,
        candidate_count: int | None = None,
        max_chunks_per_page: int = 2,
        dictionary: DomainDictionary | None = None,
        enable_query_expansion: bool = False,
        cache: RetrievalCache | None = None,
    ) -> None:
        self._store = store
        self._min_similarity = min_similarity
        self._embedder = embedder
        self._reranker = reranker
        self._repository = repository
        self._candidate_count = candidate_count
        self._max_chunks_per_page = max_chunks_per_page
        self._dictionary = dictionary or DomainDictionary()
        self._enable_query_expansion = enable_query_expansion
        self._cache = cache or RetrievalCache()

    async def search(
        self,
        user: CurrentUser,
        query: str,
        limit: int,
        snippet_length: int = SNIPPET_LENGTH,
        dense: list[float] | None = None,
    ) -> KnowledgeSearchResponse:
        """``dense``: the query's embedding, when the caller already has it."""
        # 1. Check Redis retrieval cache (1-2ms response on hit)
        cached = await self._cache.get(user, query, limit)
        if cached is not None:
            return cached

        try:
            if dense is None:
                [dense] = await self._embedder.embed([query])
            candidates = await self._store.hybrid_search(
                dense,
                query,
                qdrant_filter(user),
                limit,
                self._min_similarity,
                self._candidate_count,
            )

            # Alternate query expansion: retrieve additional candidates if enabled
            if self._enable_query_expansion and len(candidates) < limit * 2:
                alternates = self._dictionary.generate_alternate_queries(query)
                if alternates:
                    alt_vectors = await self._embedder.embed(alternates)
                    for alt_q, alt_vec in zip(alternates, alt_vectors, strict=True):
                        alt_candidates = await self._store.hybrid_search(
                            alt_vec,
                            alt_q,
                            qdrant_filter(user),
                            limit,
                            self._min_similarity,
                            self._candidate_count,
                        )
                        existing_ids = {c.chunk.point_id() for c in candidates}
                        for cand in alt_candidates:
                            if cand.chunk.point_id() not in existing_ids:
                                candidates.append(cand)
                                existing_ids.add(cand.chunk.point_id())
        except Exception as exc:
            raise KnowledgeUnavailable(f"{type(exc).__name__}: {exc}") from exc
        # Defence in depth: never return a chunk the policy would deny, even if the
        # Qdrant filter were wrong.
        allowed = [
            result
            for result in candidates
            if can_read(
                user,
                result.chunk.customer_id,
                result.chunk.site_id,
                result.chunk.classification,
            )
        ]
        ranked = self._diversify(
            await self._reranker.rerank(query, allowed), limit
        )
        terms = query_terms(query)
        return KnowledgeSearchResponse(
            query=query,
            terms=terms,
            results=[
                KnowledgeSearchResult(
                    citation=Citation(
                        document_id=uuid.UUID(result.chunk.document_id),
                        title=result.chunk.title,
                        version=result.chunk.version,
                        page=result.chunk.page,
                        section=result.chunk.section,
                    ),
                    snippet=snippet(result.chunk.text, terms, snippet_length),
                    score=round(result.score, 4),
                    classification=result.chunk.classification,
                    text=result.chunk.text,
                    dense_similarity=(
                        round(result.dense_similarity, 4)
                        if result.dense_similarity is not None
                        else None
                    ),
                )
                for result in ranked
            ],
        )
        # Store in Redis retrieval cache for instant hits
        await self._cache.set(user, query, limit, response)
        return response

    def _diversify(
        self, ranked: list[ScoredChunk], limit: int
    ) -> list[ScoredChunk]:
        """Drop repeated chunks from one page while keeping separate passages."""
        selected: list[ScoredChunk] = []
        page_counts: Counter[tuple[str, int]] = Counter()
        selected_tokens: list[tuple[str, set[str]]] = []
        for result in ranked:
            source_page = (result.chunk.document_id, result.chunk.page)
            if page_counts[source_page] >= self._max_chunks_per_page:
                continue
            tokens = set(re.findall(r"\w+", result.chunk.text.casefold()))
            is_repeated = any(
                document_id == result.chunk.document_id
                and tokens
                and previous_tokens
                and len(tokens & previous_tokens) / len(tokens | previous_tokens)
                >= 0.9
                for document_id, previous_tokens in selected_tokens
            )
            if is_repeated:
                continue
            selected.append(result)
            selected_tokens.append((result.chunk.document_id, tokens))
            page_counts[source_page] += 1
            if len(selected) == limit:
                break
        return selected

    async def document_file(
        self, user: CurrentUser, document_id: uuid.UUID, base_dir: Path
    ) -> tuple[DocumentRecord, Path]:
        """The indexed PDF of a document version the user may read."""
        record = next(
            (
                r
                for r in await self._repository.visible()
                if r.id == document_id and r.status == READY
            ),
            None,
        )
        if record is None or not can_read(
            user, record.customer_id, record.site_id, record.classification
        ):
            raise DocumentNotAvailable(str(document_id))
        base = base_dir.resolve()
        path = (base / record.file_name).resolve()
        # file_name comes from the manifest; never serve anything outside the folder.
        if not path.is_relative_to(base) or not path.is_file():
            raise DocumentNotAvailable(str(document_id))
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != record.sha256:
                raise DocumentChanged(record.file_name)
        return record, path

    async def documents(self, user: CurrentUser) -> list[KnowledgeDocumentOut]:
        return [
            KnowledgeDocumentOut(
                id=record.id,
                title=record.title,
                file_name=record.file_name,
                version=record.version,
                status=record.status,
                classification=record.classification,
                customer_id=record.customer_id,
                site_id=record.site_id,
                owner=record.owner,
                page_count=record.page_count,
                chunk_count=record.chunk_count,
                updated_at=record.updated_at,
                error=record.error,
            )
            for record in await self._repository.visible()
            if can_read(user, record.customer_id, record.site_id, record.classification)
        ]


def get_embedder(settings: Settings = Depends(get_settings)) -> Embedder:
    return get_sentence_transformer_embedder(
        settings.embedding_model,
        settings.embedding_device,
        settings.embedding_batch_size,
        settings.embedding_local_files_only,
    )


def get_reranker(settings: Settings = Depends(get_settings)) -> Reranker:
    if not settings.reranker_model:  # unset or empty in .env
        return NoopReranker()
    return get_cross_encoder_reranker(
        settings.reranker_model,
        settings.embedding_device,
        settings.embedding_local_files_only,
    )


def get_knowledge_store(settings: Settings = Depends(get_settings)) -> KnowledgeStore:
    return KnowledgeStore(
        get_qdrant_client(settings.qdrant_url), settings.knowledge_collection
    )


def get_document_repository(
    settings: Settings = Depends(get_settings),
) -> DocumentRepository:
    return SqlDocumentRepository(settings.database_url)


from functools import lru_cache


@lru_cache(maxsize=4)
def _build_retrieval_cache(redis_url: str | None) -> RetrievalCache:
    return RetrievalCache(redis_url=redis_url)


def get_retrieval_cache(
    settings: Settings = Depends(get_settings),
) -> RetrievalCache:
    return _build_retrieval_cache(settings.redis_url)


def get_knowledge_service(
    store: KnowledgeStore = Depends(get_knowledge_store),
    embedder: Embedder = Depends(get_embedder),
    reranker: Reranker = Depends(get_reranker),
    repository: DocumentRepository = Depends(get_document_repository),
    cache: RetrievalCache = Depends(get_retrieval_cache),
    settings: Settings = Depends(get_settings),
) -> KnowledgeService:
    return KnowledgeService(
        store,
        embedder,
        reranker,
        repository,
        settings.knowledge_min_similarity,
        settings.knowledge_candidate_count,
        enable_query_expansion=settings.knowledge_query_expansion,
        cache=cache,
    )
