import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rag.reranking.reranker import NoopReranker
from app.services.knowledge import (
    get_document_repository,
    get_embedder,
    get_knowledge_store,
    get_reranker,
)
from tests.conftest import MemoryAuditRecorder
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

SEARCH = "/api/v1/knowledge/search"
DOCUMENTS = "/api/v1/knowledge/documents"


@pytest.fixture(scope="module")
def harness() -> KnowledgeHarness:
    knowledge = KnowledgeHarness()
    asyncio.run(knowledge.importer.import_folder(SAMPLES))
    return knowledge


@pytest.fixture
def api(client: TestClient, harness: KnowledgeHarness) -> Iterator[TestClient]:
    app.dependency_overrides[get_knowledge_store] = lambda: harness.store
    app.dependency_overrides[get_embedder] = lambda: harness.embedder
    app.dependency_overrides[get_document_repository] = lambda: harness.repository
    app.dependency_overrides[get_reranker] = NoopReranker
    yield client


def as_user(name: str) -> dict[str, str]:
    return {"X-Development-User": name}


def search(api: TestClient, user: str, q: str) -> list[dict]:
    response = api.get(SEARCH, params={"q": q}, headers=as_user(user))
    assert response.status_code == 200, response.text
    return response.json()["results"]


def titles(results: list[dict]) -> set[str]:
    return {result["citation"]["title"] for result in results}


def test_search_returns_cited_passage(api: TestClient) -> None:
    results = search(api, "kuldeep", "LNK-DOWN-17 uplink failover")

    assert (
        results[0]["citation"]["title"]
        == "Network Troubleshooting Runbook - North Site"
    )
    diagnosis = next(r for r in results if r["citation"]["section"] == "3 Diagnosis")
    assert diagnosis["citation"]["page"] == 2
    assert diagnosis["citation"]["version"] == 1
    assert "LNK-DOWN-17" in diagnosis["snippet"]


def test_other_customers_documents_are_never_returned(api: TestClient) -> None:
    # Rohan (SOC, customer-bravo) searches for alpha-only content.
    results = search(api, "rohan", "LNK-DOWN-17 uplink latency north site")

    assert "Network Troubleshooting Runbook - North Site" not in titles(results)
    assert titles(results) <= {"SIEM Alert Triage Playbook", "IT Acceptable Use Policy"}


def test_site_scope_is_enforced(api: TestClient) -> None:
    # Milind is alpha-west only: sees the west VPN procedure, not the north runbook.
    results = search(api, "milind", "VPN-809 gateway error uplink LNK-DOWN-17")

    assert "VPN Access Procedure - West Site" in titles(results)
    assert "Network Troubleshooting Runbook - North Site" not in titles(results)


def test_restricted_documents_need_a_restricted_role(api: TestClient) -> None:
    query = "firewall rule change CAB approval rollback"

    assert "Firewall Change Procedure" in titles(search(api, "kuldeep", query))
    # Same customer, but support and junior roles cannot read restricted documents.
    assert "Firewall Change Procedure" not in titles(search(api, "aastha", query))
    assert "Firewall Change Procedure" not in titles(search(api, "milind", query))


def test_public_documents_reach_every_customer(api: TestClient) -> None:
    query = "password multi-factor authentication policy"

    for user in ("rohan", "aastha", "milind"):
        assert "IT Acceptable Use Policy" in titles(search(api, user, query)), user


def test_document_list_is_access_filtered(api: TestClient) -> None:
    rohan = api.get(DOCUMENTS, headers=as_user("rohan")).json()["items"]
    nikunj = api.get(DOCUMENTS, headers=as_user("nikunj")).json()["items"]

    assert {doc["title"] for doc in rohan} == {
        "SIEM Alert Triage Playbook",
        "IT Acceptable Use Policy",
    }
    assert len(nikunj) == 6
    assert all(doc["status"] == "ready" and doc["page_count"] >= 1 for doc in nikunj)


def test_search_is_audited(api: TestClient, audit_log: MemoryAuditRecorder) -> None:
    results = search(api, "rohan", "brute force sign-in")

    [event] = audit_log.events
    assert (event.event_type, event.actor_id) == ("knowledge.search", "dev-rohan")
    assert event.payload["query"] == "brute force sign-in"
    assert len(event.payload["results"]) == len(results)


def test_search_requires_authentication_and_valid_query(api: TestClient) -> None:
    assert api.get(SEARCH, params={"q": "vpn"}).status_code == 401
    assert (
        api.get(SEARCH, params={"q": "v"}, headers=as_user("nikunj")).status_code == 422
    )
    assert (
        api.get(SEARCH, params={"q": "vpn", "limit": 50}, headers=as_user("nikunj"))
    ).status_code == 422


def test_search_failure_returns_safe_error(api: TestClient) -> None:
    class BrokenEmbedder:
        dimension = 256

        async def embed(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("model file missing at C:\\secret\\path")

    app.dependency_overrides[get_embedder] = BrokenEmbedder
    response = api.get(SEARCH, params={"q": "vpn"}, headers=as_user("nikunj"))

    assert response.status_code == 503
    assert "secret" not in response.text
