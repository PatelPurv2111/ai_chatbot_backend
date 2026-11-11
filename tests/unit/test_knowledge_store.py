import math
import uuid

import pytest
import pytest_asyncio
from qdrant_client import AsyncQdrantClient, models

from app.rag.retrieval.store import KnowledgeStore, StoredChunk

pytestmark = pytest.mark.asyncio

ALLOW_ALL = models.Filter()


def chunk(text: str, customer: str = "customer-alpha") -> StoredChunk:
    return StoredChunk(
        document_id=str(uuid.uuid4()),
        document_key=f"{text[:8]}.pdf",
        title=text,
        version=1,
        chunk_index=0,
        page=1,
        section=None,
        text=text,
        customer_id=customer,
        site_id="*",
        classification="internal",
    )


def unit(*values: float) -> list[float]:
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


@pytest_asyncio.fixture
async def store() -> KnowledgeStore:
    knowledge = KnowledgeStore(AsyncQdrantClient(location=":memory:"), "t")
    await knowledge.ensure_collection(dimension=2)
    await knowledge.upsert(
        [chunk("uplink failover runbook"), chunk("uplink cafeteria menu")],
        [unit(1, 0), unit(0, 1)],
    )
    return knowledge


async def test_keyword_match_without_meaning_match_is_dropped(
    store: KnowledgeStore,
) -> None:
    # Both chunks contain "uplink"; only the first is close in meaning.
    results = await store.hybrid_search(unit(1, 0.1), "uplink", ALLOW_ALL, 5, 0.5)

    assert [r.chunk.title for r in results] == ["uplink failover runbook"]


async def test_nothing_is_returned_when_nothing_is_similar(
    store: KnowledgeStore,
) -> None:
    assert await store.hybrid_search(unit(-1, -1), "pizza", ALLOW_ALL, 5, 0.5) == []


async def test_without_a_cut_off_both_keyword_matches_are_returned(
    store: KnowledgeStore,
) -> None:
    results = await store.hybrid_search(unit(1, 0.1), "uplink", ALLOW_ALL, 5)

    assert len(results) == 2


async def test_candidate_count_can_fetch_more_than_the_final_limit(
    store: KnowledgeStore,
) -> None:
    results = await store.hybrid_search(
        unit(1, 0.1), "uplink", ALLOW_ALL, 1, candidate_count=2
    )

    assert len(results) == 2


async def test_collection_with_other_dimensions_is_refused(
    store: KnowledgeStore,
) -> None:
    with pytest.raises(RuntimeError, match="does not match"):
        await store.ensure_collection(dimension=1024)
