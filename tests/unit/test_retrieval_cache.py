import uuid
from unittest.mock import AsyncMock

import pytest

from app.core.authorization import CurrentUser
from app.rag.retrieval.cache import RetrievalCache
from app.schemas.knowledge import Citation, KnowledgeSearchResponse, KnowledgeSearchResult


@pytest.fixture
def mock_user() -> CurrentUser:
    return CurrentUser(
        subject="user-1",
        username="Test User",
        email="test@example.com",
        roles=frozenset({"tier1_support"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-north"}),
    )


@pytest.mark.asyncio
async def test_retrieval_cache_set_and_get(mock_user: CurrentUser) -> None:
    cache = RetrievalCache(redis_url="redis://fake:6379/0")
    mock_redis = AsyncMock()
    cache._client = mock_redis

    response = KnowledgeSearchResponse(
        query="vpn error 809",
        terms=["vpn", "error", "809"],
        results=[
            KnowledgeSearchResult(
                citation=Citation(
                    document_id=uuid.uuid4(),
                    title="VPN Guide",
                    version=1,
                    page=2,
                    section="Troubleshooting",
                ),
                snippet="Check UDP port 500.",
                score=0.95,
                classification="internal",
                text="Full text of UDP port 500.",
                dense_similarity=0.88,
            )
        ],
    )

    # Cache set
    await cache.set(mock_user, "vpn error 809", 5, response)
    mock_redis.set.assert_awaited_once()

    # Simulate Cache get
    set_args = mock_redis.set.await_args[0]
    cached_json = set_args[1]
    mock_redis.get.return_value = cached_json

    hit = await cache.get(mock_user, "vpn error 809", 5)
    assert hit is not None
    assert hit.query == "vpn error 809"
    assert hit.results[0].snippet == "Check UDP port 500."
    assert hit.results[0].citation.title == "VPN Guide"


@pytest.mark.asyncio
async def test_retrieval_cache_clear_all() -> None:
    cache = RetrievalCache(redis_url="redis://fake:6379/0")
    mock_redis = AsyncMock()
    mock_redis.scan.return_value = (b"0", [b"kcache:1", b"kcache:2"])
    cache._client = mock_redis

    await cache.clear_all()
    mock_redis.delete.assert_awaited_once_with(b"kcache:1", b"kcache:2")
