import uuid
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.core.authorization import CurrentUser
from app.rag.retrieval.cache import RetrievalCache
from app.schemas.knowledge import (
    Citation,
    KnowledgeSearchResponse,
    KnowledgeSearchResult,
)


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
    mock_redis.get.return_value = None
    key = await cache.key(mock_user, "vpn error 809", 5)
    await cache.set(key, response)
    mock_redis.set.assert_awaited_once()

    # Simulate Cache get
    set_args = mock_redis.set.await_args[0]
    cached_json = set_args[1]
    mock_redis.get.return_value = cached_json

    hit = await cache.get(key)
    assert hit is not None
    assert hit.query == "vpn error 809"
    assert hit.results[0].snippet == "Check UDP port 500."
    assert hit.results[0].citation.title == "VPN Guide"
    assert hit.results[0].text == response.results[0].text
    assert hit.results[0].dense_similarity == 0.88


@pytest.mark.asyncio
async def test_retrieval_cache_keys_respect_access_and_response_shape(
    mock_user: CurrentUser,
) -> None:
    cache = RetrievalCache(redis_url="redis://fake:6379/0")
    cache._client = AsyncMock()
    cache._client.get.return_value = None

    query = "vpn error 809"
    key = await cache.key(mock_user, query, 5)
    assert key != await cache.key(mock_user, query, 4)
    assert key != await cache.key(mock_user, query, 5, snippet_length=600)
    assert key != await cache.key(
        replace(mock_user, site_ids=frozenset({"alpha-south"})), query, 5
    )
    assert key != await cache.key(
        replace(mock_user, customer_ids=frozenset({"customer-beta"})), query, 5
    )


@pytest.mark.asyncio
async def test_retrieval_cache_clear_all_rotates_generation(
    mock_user: CurrentUser,
) -> None:
    cache = RetrievalCache(redis_url="redis://fake:6379/0")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    cache._client = mock_redis
    key_before_import = await cache.key(mock_user, "vpn", 5)

    await cache.clear_all()
    generation_key, generation = mock_redis.set.await_args.args
    assert generation_key.endswith(":generation")
    mock_redis.get.return_value = generation.encode()
    assert await cache.key(mock_user, "vpn", 5) != key_before_import
