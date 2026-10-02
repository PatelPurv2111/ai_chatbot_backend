import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rag.reranking.reranker import NoopReranker
from app.rag.retrieval.store import KnowledgeStore
from app.services.knowledge import (
    get_document_repository,
    get_embedder,
    get_knowledge_store,
    get_reranker,
)
from app.services.similar import SimilarIncidentService, get_similar_service
from tests.conftest import MemoryAuditRecorder
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness
from tests.unit.test_similar import build_service

URL = "/api/v1/suggestions"
VPN_DRAFT = "VPN error VPN-809, the client cannot reach the gateway"


@pytest.fixture(scope="module")
def harness() -> KnowledgeHarness:
    knowledge = KnowledgeHarness()
    asyncio.run(knowledge.importer.import_folder(SAMPLES))
    return knowledge


@pytest.fixture(scope="module")
def similar() -> SimilarIncidentService:
    service = build_service()
    asyncio.run(service.index())
    return service


@pytest.fixture
def api(
    client: TestClient, harness: KnowledgeHarness, similar: SimilarIncidentService
) -> Iterator[TestClient]:
    app.dependency_overrides[get_knowledge_store] = lambda: harness.store
    app.dependency_overrides[get_embedder] = lambda: harness.embedder
    app.dependency_overrides[get_document_repository] = lambda: harness.repository
    app.dependency_overrides[get_reranker] = NoopReranker
    app.dependency_overrides[get_similar_service] = lambda: similar
    yield client


def suggest(api: TestClient, user: str, text: str) -> dict:
    response = api.post(URL, json={"text": text}, headers={"X-Development-User": user})
    assert response.status_code == 200, response.text
    return response.json()


def test_draft_finds_the_fix_and_the_procedure(api: TestClient) -> None:
    body = suggest(api, "milind", VPN_DRAFT)

    first = body["tickets"][0]
    assert first["ticket"]["id"] == "INC-0968"
    assert first["ticket"]["status"] == "Resolved"
    assert first["reasons"][0] == "Same code: VPN-809"
    titles = [result["citation"]["title"] for result in body["articles"]]
    assert "VPN Access Procedure - West Site" in titles
    assert body["indexed"] is True
    assert body["unavailable"] == []


def test_suggestions_stay_within_customers_and_sites(api: TestClient) -> None:
    west = suggest(api, "milind", "uplink down at the north site, LTE backup on")
    bravo = suggest(api, "rohan", VPN_DRAFT)

    assert {item["ticket"]["site_id"] for item in west["tickets"]} <= {"alpha-west"}
    assert "Network Troubleshooting Runbook - North Site" not in {
        result["citation"]["title"] for result in west["articles"]
    }
    assert {item["ticket"]["customer_id"] for item in bravo["tickets"]} <= {
        "customer-bravo"
    }


def test_one_article_per_document(api: TestClient) -> None:
    body = suggest(api, "kuldeep", "LNK-DOWN-17 uplink failover latency north site")

    ids = [result["citation"]["document_id"] for result in body["articles"]]
    assert ids and len(ids) == len(set(ids))
    assert len(body["tickets"]) <= 3 and len(ids) <= 3


def test_short_fragments_are_refused(api: TestClient) -> None:
    response = api.post(
        URL, json={"text": "  vpn    down "}, headers={"X-Development-User": "milind"}
    )

    assert response.status_code == 422


def test_failing_knowledge_still_returns_tickets(
    api: TestClient, harness: KnowledgeHarness
) -> None:
    class BrokenStore(KnowledgeStore):
        async def hybrid_search(self, *args, **kwargs):
            raise ConnectionError("qdrant at 10.0.0.9 refused")

    broken = BrokenStore(harness.client, "test_knowledge")
    app.dependency_overrides[get_knowledge_store] = lambda: broken

    response = api.post(
        URL, json={"text": VPN_DRAFT}, headers={"X-Development-User": "milind"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["unavailable"] == ["articles"]
    assert body["tickets"][0]["ticket"]["id"] == "INC-0968"
    assert "10.0.0.9" not in response.text


def test_failing_embedder_degrades_safely(api: TestClient) -> None:
    class BrokenEmbedder:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("model at /srv/models/bge-m3 missing")

    app.dependency_overrides[get_embedder] = BrokenEmbedder

    response = api.post(
        URL, json={"text": VPN_DRAFT}, headers={"X-Development-User": "milind"}
    )

    assert response.status_code == 200
    assert response.json()["unavailable"] == ["tickets", "articles"]
    assert "/srv/models" not in response.text


def test_suggestions_are_audited(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    body = suggest(api, "milind", VPN_DRAFT)

    event = audit_log.events[-1]
    assert event.event_type == "ticket.suggest"
    assert event.payload["text"] == VPN_DRAFT
    assert event.payload["tickets"] == [
        item["ticket"]["id"] for item in body["tickets"]
    ]
