from collections.abc import Sequence

from fastapi.testclient import TestClient

from app.domain.tickets.provider import TicketProviderError
from app.main import app
from app.schemas.tickets import Ticket, TicketComment, TicketFilters
from app.services.tickets import get_ticket_provider
from tests.conftest import MemoryAuditRecorder

ROHAN = {"X-Development-User": "rohan"}
NIKUNJ = {"X-Development-User": "nikunj"}


def test_ticket_search_is_limited_to_development_user_tenant(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/tickets", headers=ROHAN)

    assert response.status_code == 200
    assert response.json()["total"] == 3
    items = response.json()["items"]
    assert {item["customer_id"] for item in items} == {"customer-bravo"}
    assert items[0]["id"] == "INC-1035"


def test_ticket_search_filters_by_site_as_well_as_customer(client: TestClient) -> None:
    # Milind can see customer-alpha but only the alpha-west site.
    response = client.get("/api/v1/tickets", headers={"X-Development-User": "milind"})

    ids = [item["id"] for item in response.json()["items"]]
    assert ids == ["INC-DEMO-2001", "INC-1038", "INC-0968", "INC-0942"]
    assert {item["site_id"] for item in response.json()["items"]} == {"alpha-west"}


def test_other_customers_ticket_looks_the_same_as_a_missing_one(
    client: TestClient,
) -> None:
    other_customer = client.get("/api/v1/tickets/INC-1042", headers=ROHAN)
    missing = client.get("/api/v1/tickets/INC-0000", headers=ROHAN)

    assert other_customer.status_code == missing.status_code == 404
    assert other_customer.json() == missing.json()


def test_comments_of_another_customers_ticket_are_hidden(client: TestClient) -> None:
    response = client.get("/api/v1/tickets/INC-1042/comments", headers=ROHAN)

    assert response.status_code == 404


def test_ticket_search_supports_accessible_filters_and_comments(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/v1/tickets?ticket_status=Open&priority=Critical", headers=NIKUNJ
    )
    comments = client.get("/api/v1/tickets/INC-1035/comments", headers=NIKUNJ)

    assert response.json()["items"][0]["id"] == "INC-1035"
    assert comments.status_code == 200
    assert len(comments.json()["items"]) == 2


def test_ticket_search_paginates(client: TestClient) -> None:
    first = client.get("/api/v1/tickets?page=1&page_size=3", headers=NIKUNJ).json()
    second = client.get("/api/v1/tickets?page=2&page_size=3", headers=NIKUNJ).json()

    assert first["total"] == second["total"] == 12
    assert len(first["items"]) == len(second["items"]) == 3
    assert {i["id"] for i in first["items"]}.isdisjoint(
        i["id"] for i in second["items"]
    )
    assert second["status_counts"] == {"Open": 2, "In progress": 2, "Resolved": 8}


def test_invalid_pagination_is_rejected(client: TestClient) -> None:
    for params in ("page=0", "page=-1", "page_size=0", "page_size=101"):
        response = client.get(f"/api/v1/tickets?{params}", headers=NIKUNJ)
        assert response.status_code == 422, params


def test_ticket_endpoints_are_read_only(client: TestClient) -> None:
    for method in ("post", "put", "patch", "delete"):
        response = getattr(client, method)("/api/v1/tickets/INC-1035", headers=NIKUNJ)
        assert response.status_code == 405, method


def test_ticket_access_is_audited(
    client: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    client.get("/api/v1/tickets?query=SIEM", headers=NIKUNJ)
    client.get("/api/v1/tickets/INC-1035", headers=NIKUNJ)
    client.get("/api/v1/tickets/INC-1035/comments", headers=NIKUNJ)
    client.get(
        "/api/v1/tickets/INC-1042", headers={**ROHAN, "X-Request-ID": "req-denied"}
    )

    search, view, comments, denied = audit_log.events
    assert search.event_type == "ticket.search"
    assert search.actor_id == "dev-nikunj"
    assert search.payload["returned_ids"] == ["INC-1035"]
    assert search.payload["filters"] == {"query": "SIEM"}
    assert (view.event_type, view.resource_id, view.customer_id) == (
        "ticket.view",
        "INC-1035",
        "customer-bravo",
    )
    assert comments.event_type == "ticket.comments.view"
    assert (denied.outcome, denied.actor_id, denied.request_id) == (
        "denied",
        "dev-rohan",
        "req-denied",
    )


def test_request_fails_when_audit_cannot_be_written(client: TestClient) -> None:
    class BrokenRecorder:
        async def record(self, event: object) -> None:
            raise OSError("database down")

    from app.services.audit import get_audit_recorder

    app.dependency_overrides[get_audit_recorder] = BrokenRecorder
    response = client.get("/api/v1/tickets", headers=NIKUNJ)

    assert response.status_code == 503
    assert response.json() == {"detail": "Audit log unavailable"}


class FailingProvider:
    async def search(
        self, filters: TicketFilters, customer_ids: frozenset[str]
    ) -> Sequence[Ticket]:
        raise TicketProviderError("timeout calling https://internal.example/api")

    async def get(self, ticket_id: str) -> Ticket | None:
        raise TicketProviderError("boom")

    async def comments(self, ticket_id: str) -> Sequence[TicketComment]:
        raise TicketProviderError("boom")


def test_provider_failure_returns_safe_error(client: TestClient) -> None:
    app.dependency_overrides[get_ticket_provider] = FailingProvider
    response = client.get("/api/v1/tickets", headers=NIKUNJ)

    assert response.status_code == 502
    assert response.json() == {"detail": "Ticket system is temporarily unavailable"}
    assert "internal.example" not in response.text


def test_development_tickets_are_disabled_outside_development(
    client: TestClient, use_settings, monkeypatch
) -> None:
    from app.core.auth import get_current_user
    from app.core.authorization import CurrentUser

    use_settings(app_env="production")
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        subject="u1",
        username=None,
        roles=frozenset({"support"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-north"}),
    )
    response = client.get("/api/v1/tickets")

    assert response.status_code == 503
