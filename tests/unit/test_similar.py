import asyncio
import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from app.api.v1.chat import get_optional_similar_service
from app.domain.chat.model import ModelReply
from app.integrations.development.tickets import DevelopmentTicketProvider
from app.main import app
from app.repositories.chat import MemoryChatRepository
from app.repositories.similar import MemorySimilarFeedbackRepository
from app.schemas.tickets import Ticket
from app.services.chat import get_chat_model, get_chat_repository
from app.services.similar import (
    SimilarIncidentService,
    Thresholds,
    get_similar_feedback_repository,
    get_similar_service,
)
from app.similarity.store import TicketHit, TicketVectorStore
from app.similarity.text import confidence, explain, ticket_text
from tests.conftest import MemoryAuditRecorder
from tests.knowledge_fixtures import HashingEmbedder
from tests.unit.test_chat import ScriptedModel, call

# The stand-in embedder scores lower than BGE-M3; thresholds scaled to it.
THRESHOLDS = Thresholds(minimum=0.3, medium=0.4, high=0.6)


def as_user(name: str) -> dict[str, str]:
    return {"X-Development-User": name}


def build_service(store: TicketVectorStore | None = None) -> SimilarIncidentService:
    store = store or TicketVectorStore(AsyncQdrantClient(location=":memory:"), "t")
    return SimilarIncidentService(
        store, HashingEmbedder(), DevelopmentTicketProvider(), THRESHOLDS
    )


@pytest.fixture
def service() -> SimilarIncidentService:
    similar = build_service()
    asyncio.run(similar.index())
    return similar


@pytest.fixture
def verdicts() -> MemorySimilarFeedbackRepository:
    return MemorySimilarFeedbackRepository()


@pytest.fixture
def api(
    client: TestClient,
    service: SimilarIncidentService,
    verdicts: MemorySimilarFeedbackRepository,
) -> Iterator[TestClient]:
    app.dependency_overrides[get_similar_service] = lambda: service
    app.dependency_overrides[get_optional_similar_service] = lambda: service
    app.dependency_overrides[get_similar_feedback_repository] = lambda: verdicts
    yield client


def similar(api: TestClient, user: str, ticket_id: str) -> list[dict]:
    response = api.get(f"/api/v1/tickets/{ticket_id}/similar", headers=as_user(user))
    assert response.status_code == 200, response.text
    return response.json()["items"]


# --- Suggestions ---------------------------------------------------------------------


def test_suggests_related_past_incidents_with_reasons(api: TestClient) -> None:
    items = similar(api, "kuldeep", "INC-1042")

    ids = [item["ticket"]["id"] for item in items]
    assert ids[:2] == ["INC-0951", "INC-0987"]
    assert "INC-1042" not in ids
    first = items[0]
    assert "Same category: Network" in first["reasons"]
    assert "Same site: alpha-north" in first["reasons"]
    assert any(reason.startswith("Shared terms:") for reason in first["reasons"])
    assert first["confidence"] in {"high", "medium", "low"}
    assert first["ticket"]["status"] == "Resolved"


def test_suggestions_never_cross_customer_or_site(api: TestClient) -> None:
    # Milind sees only alpha-west; his VPN ticket must not pull in north-site tickets.
    items = similar(api, "milind", "INC-1038")

    assert {item["ticket"]["site_id"] for item in items} == {"alpha-west"}
    assert [item["ticket"]["id"] for item in items][0] == "INC-0942"


def test_ticket_you_cannot_see_looks_missing(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    other_customer = api.get(
        "/api/v1/tickets/INC-1042/similar", headers=as_user("rohan")
    )
    missing = api.get("/api/v1/tickets/INC-0000/similar", headers=as_user("rohan"))

    assert other_customer.status_code == missing.status_code == 404
    assert other_customer.json() == missing.json()
    assert audit_log.events[-1].outcome == "denied"


def test_index_results_are_rechecked_against_access(verdicts, client) -> None:
    class LeakyStore(TicketVectorStore):
        """Pretends the Qdrant filter failed and returns another tenant's ticket."""

        async def search(self, vector, user, exclude_ticket, limit, min_score):
            return [TicketHit("INC-1035", 0.99), TicketHit("INC-0951", 0.8)]

    leaky = build_service(LeakyStore(AsyncQdrantClient(location=":memory:"), "leaky"))
    asyncio.run(leaky.index())
    app.dependency_overrides[get_similar_service] = lambda: leaky
    app.dependency_overrides[get_similar_feedback_repository] = lambda: verdicts

    items = similar(client, "kuldeep", "INC-1042")

    assert [item["ticket"]["id"] for item in items] == ["INC-0951"]


def test_similar_lookups_are_audited(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    items = similar(api, "kuldeep", "INC-1042")

    event = audit_log.events[-1]
    assert (event.event_type, event.resource_id) == ("ticket.similar", "INC-1042")
    assert [r["id"] for r in event.payload["returned"]] == [
        i["ticket"]["id"] for i in items
    ]


def test_search_failure_returns_a_safe_error(client: TestClient) -> None:
    class BrokenStore(TicketVectorStore):
        async def exists(self) -> bool:
            raise ConnectionError("qdrant at 10.0.0.9 refused")

    broken = build_service(BrokenStore(AsyncQdrantClient(location=":memory:"), "x"))
    app.dependency_overrides[get_similar_service] = lambda: broken

    response = client.get("/api/v1/tickets/INC-1042/similar", headers=as_user("nikunj"))

    assert response.status_code == 503
    assert "10.0.0.9" not in response.text


# --- Feedback ----------------------------------------------------------------------


def test_feedback_is_saved_shown_and_audited(
    api: TestClient,
    verdicts: MemorySimilarFeedbackRepository,
    audit_log: MemoryAuditRecorder,
) -> None:
    url = "/api/v1/tickets/INC-1042/similar/INC-0987/feedback"

    first = api.put(url, json={"useful": False}, headers=as_user("kuldeep"))
    second = api.put(url, json={"useful": True}, headers=as_user("kuldeep"))
    items = similar(api, "kuldeep", "INC-1042")

    assert first.status_code == second.status_code == 204
    verdict = {i["ticket"]["id"]: i["useful"] for i in items}
    assert verdict["INC-0987"] is True
    assert verdict["INC-0951"] is None
    feedback = [
        e for e in audit_log.events if e.event_type == "ticket.similar.feedback"
    ]
    assert feedback[-1].payload == {"suggested": "INC-0987", "useful": True}


def test_feedback_needs_access_to_both_tickets(api: TestClient) -> None:
    # Milind (alpha-west) cannot rate a pairing that involves a north-site ticket.
    response = api.put(
        "/api/v1/tickets/INC-1038/similar/INC-0987/feedback",
        json={"useful": True},
        headers=as_user("milind"),
    )

    assert response.status_code == 404


# --- Indexing ----------------------------------------------------------------------


def test_reindexing_skips_unchanged_and_drops_removed_tickets() -> None:
    store = TicketVectorStore(AsyncQdrantClient(location=":memory:"), "t")
    service = build_service(store)

    first = asyncio.run(service.index())
    again = asyncio.run(service.index())

    class Shrunk(DevelopmentTicketProvider):
        async def all(self):
            return [t for t in await super().all() if t.id != "INC-0921"]

    shrunk = SimilarIncidentService(store, HashingEmbedder(), Shrunk(), THRESHOLDS)
    after_removal = asyncio.run(shrunk.index())

    assert (first.indexed, first.unchanged) == (11, 0)
    assert (again.indexed, again.unchanged) == (0, 11)
    assert after_removal.removed == 1


# --- Explanations -----------------------------------------------------------------


def ticket(**overrides) -> Ticket:
    base = {
        "id": "INC-1",
        "subject": "Uplink down",
        "status": "Open",
        "priority": "High",
        "customer_id": "c",
        "site_id": "s1",
        "category": "Network",
        "updated_at": "2026-09-01T00:00:00Z",
        "requester": "Ops",
        "summary": "Alarm LNK-DOWN-17 on NSW-CORE-01 after INC-0987.",
    }
    return Ticket(**(base | overrides))


def test_explanations_name_shared_codes_but_not_ticket_numbers() -> None:
    a = ticket()
    b = ticket(id="INC-2", site_id="s2", summary="LNK-DOWN-17 again; see INC-0987.")

    reasons = explain(a, ticket_text(a), b, ticket_text(b))

    assert reasons[0] == "Same code: LNK-DOWN-17"
    assert "Same category: Network" in reasons
    assert not any("Same site" in r for r in reasons)
    assert not any("INC-0987" in r for r in reasons)


def test_confidence_bands() -> None:
    assert confidence(0.8, high=0.75, medium=0.62) == "high"
    assert confidence(0.7, high=0.75, medium=0.62) == "medium"
    assert confidence(0.55, high=0.75, medium=0.62) == "low"


# --- Assistant tool ---------------------------------------------------------------


def test_assistant_can_find_similar_incidents(api: TestClient) -> None:
    model = ScriptedModel(
        ModelReply("", (call("similar_incidents", {"ticket_id": "INC-1042"}),)),
        ModelReply("Yes: INC-0951 and INC-0987 looked the same."),
    )
    app.dependency_overrides[get_chat_model] = lambda: model
    app.dependency_overrides[get_chat_repository] = MemoryChatRepository

    response = api.post(
        "/api/v1/chat/messages",
        json={"content": "Have we seen INC-1042 before?"},
        headers=as_user("kuldeep"),
    )

    answer = response.json()["assistant_message"]
    [record] = answer["tool_calls"]
    assert (record["name"], record["status"]) == ("similar_incidents", "ok")
    result = json.loads(model.requests[-1][0][-1].content)["result"]
    assert result["similar"][0]["why_similar"]
    # IDs the tool returned stay in the answer (not redacted as unverified).
    assert "INC-0951" in answer["content"] and "INC-0987" in answer["content"]
