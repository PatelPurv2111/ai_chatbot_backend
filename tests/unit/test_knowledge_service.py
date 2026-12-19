import uuid
from unittest.mock import AsyncMock

import pytest

from app.core.development_identities import DEVELOPMENT_USERS
from app.rag.reranking.reranker import NoopReranker
from app.rag.retrieval.cache import RetrievalCache
from app.rag.retrieval.store import ScoredChunk, StoredChunk
from app.repositories.knowledge import MemoryDocumentRepository
from app.services.knowledge import KnowledgeService


class StubEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


class StubStore:
    def __init__(self, results: list[ScoredChunk]) -> None:
        self.results = results
        self.candidate_count: int | None = None

    async def hybrid_search(
        self,
        dense_query: list[float],
        text_query: str,
        access_filter: object,
        limit: int,
        min_similarity: float | None = None,
        candidate_count: int | None = None,
    ) -> list[ScoredChunk]:
        self.candidate_count = candidate_count
        return self.results


def result(document_id: str, title: str, page: int, text: str) -> ScoredChunk:
    return ScoredChunk(
        StoredChunk(
            document_id=document_id,
            document_key=f"{title}.pdf",
            title=title,
            version=1,
            chunk_index=page,
            page=page,
            section=None,
            text=text,
            customer_id="*",
            site_id="*",
            classification="public",
        ),
        score=1.0,
        dense_similarity=0.75,
    )


@pytest.mark.asyncio
async def test_search_overfetches_then_deduplicates_same_document_page() -> None:
    document_a = str(uuid.uuid4())
    document_b = str(uuid.uuid4())
    passage = "Inline IPS checks permitted network packets for malicious traffic."
    store = StubStore(
        [
            result(document_a, "Guide A", 60, passage),
            result(document_a, "Guide A", 60, passage),
            result(document_a, "Guide A", 7, "Promiscuous IDS mode copies packets."),
            result(document_b, "Guide B", 60, passage),
        ]
    )
    service = KnowledgeService(
        store,  # type: ignore[arg-type]
        StubEmbedder(),
        NoopReranker(),
        MemoryDocumentRepository(),
        min_similarity=0.4,
        candidate_count=40,
        max_chunks_per_page=1,
    )

    response = await service.search(DEVELOPMENT_USERS["nikunj"], "inline IPS", limit=3)

    assert store.candidate_count == 40
    assert [(item.citation.title, item.citation.page) for item in response.results] == [
        ("Guide A", 60),
        ("Guide A", 7),
        ("Guide B", 60),
    ]
    assert response.results[0].text == passage
    assert response.results[0].dense_similarity == 0.75
    assert "text" not in response.model_dump()["results"][0]
    assert "dense_similarity" not in response.model_dump()["results"][0]


@pytest.mark.asyncio
async def test_repeat_search_skips_the_embedder_and_vector_store() -> None:
    user = DEVELOPMENT_USERS["nikunj"]
    candidate = result(str(uuid.uuid4()), "VPN Guide", 2, "Restart the VPN client.")
    store = AsyncMock(spec=StubStore)
    store.hybrid_search.return_value = [candidate]
    embedder = AsyncMock(spec=StubEmbedder)
    embedder.embed.return_value = [[1.0, 0.0]]
    redis_values: dict[str, bytes] = {}

    async def store_value(key: str, value: str, **kwargs: object) -> None:
        redis_values[key] = value.encode()

    cache = RetrievalCache("redis://fake:6379/0")
    redis = AsyncMock()
    redis.get.side_effect = redis_values.get
    redis.set.side_effect = store_value
    cache._client = redis
    service = KnowledgeService(
        store, embedder, NoopReranker(), MemoryDocumentRepository(), cache=cache
    )

    first = await service.search(user, "vpn client", limit=4)
    cached = await service.search(user, "vpn client", limit=4)

    assert first.results == cached.results
    assert first.query == cached.query and first.terms == cached.terms
    assert cached.diagnostics["cache_hit"] is True
    assert cached.results[0].text == candidate.chunk.text
    embedder.embed.assert_awaited_once()
    store.hybrid_search.assert_awaited_once()

    await cache.clear_all()
    await service.search(user, "vpn client", limit=4)
    assert store.hybrid_search.await_count == 2


@pytest.mark.asyncio
async def test_reranker_never_receives_an_unauthorized_candidate():
    from dataclasses import replace
    from unittest.mock import AsyncMock

    candidate = result(str(uuid.uuid4()), "SIEM", 1, "SIEM response procedure")
    denied = replace(
        candidate,
        chunk=replace(
            candidate.chunk,
            customer_id="customer-bravo",
            site_id="bravo-central",
            classification="restricted",
        ),
    )
    reranker = AsyncMock()
    reranker.rerank.return_value = []
    service = KnowledgeService(
        StubStore([denied]), StubEmbedder(), reranker, MemoryDocumentRepository()
    )
    response = await service.search(DEVELOPMENT_USERS["kuldeep"], "SIEM", 4)
    reranker.rerank.assert_awaited_once_with("SIEM", [])
    assert response.results == []
