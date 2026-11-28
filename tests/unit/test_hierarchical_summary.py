from unittest.mock import AsyncMock

import pytest

from app.rag.retrieval.store import KnowledgeStore


@pytest.mark.asyncio
async def test_summary_indexing_and_hierarchical_lookup() -> None:
    client = AsyncMock()
    client.collection_exists.return_value = False

    store = KnowledgeStore(client, "knowledge_chunks")

    doc_id = "11111111-1111-1111-1111-111111111111"
    await store.upsert_summary(
        document_id=doc_id,
        document_key="test.pdf",
        title="Network Guide",
        summary_text="Document: Network Guide. Overview: Routing protocols.",
        customer_id="*",
        site_id="*",
        classification="public",
        dense_vector=[0.1, 0.2, 0.3, 0.4],
    )

    client.create_collection.assert_awaited_once()
    client.upsert.assert_awaited_once()

    # Search summaries
    client.collection_exists.return_value = True
    mock_point = AsyncMock()
    mock_point.payload = {"document_id": doc_id}
    client.query_points.return_value = AsyncMock(points=[mock_point])

    access_filter = AsyncMock()
    docs = await store.search_summaries([0.1, 0.2, 0.3, 0.4], access_filter, limit=3)
    assert docs == [doc_id]
