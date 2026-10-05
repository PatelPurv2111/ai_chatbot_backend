"""Phase 11: controlled ticket automation.

The rules these tests hold to: nothing is written without an explicit
confirmation; status and priority changes need a second person; the same request
sent twice changes one thing; and a ticket that moved on is never overwritten.
"""

import asyncio
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.development_identities import DEVELOPMENT_USERS
from app.core.metrics import TICKET_CHANGES
from app.domain.tickets.provider import TicketChangedElsewhere, TicketProviderError
from app.integrations.development import tickets as development_tickets
from app.integrations.development.tickets import DevelopmentTicketProvider
from app.main import app
from app.repositories.changes import MemoryChangeRepository
from app.services.changes import ChangeService, get_change_service, get_ticket_writer
from app.services.chat_tools import (
    DraftChangeArgs,
    SourceBook,
    ToolContext,
    draft_ticket_change,
)
from app.services.tickets import TicketService
from tests.conftest import MemoryAuditRecorder

CHANGES = "/api/v1/changes"


def as_user(name: str) -> dict[str, str]:
    return {"X-Development-User": name}


@pytest.fixture(autouse=True)
def clean_tickets() -> Iterator[None]:
    """Applied changes live in module state; no test may leak into the next."""
    development_tickets.reset_edits()
    yield
    development_tickets.reset_edits()


@pytest.fixture
def repository() -> MemoryChangeRepository:
    return MemoryChangeRepository()


class FailingWriter:
    """A provider that is down. ``stale`` makes it refuse instead."""

    def __init__(self, stale: bool = False) -> None:
        self.error = TicketChangedElsewhere if stale else TicketProviderError
        self.calls = 0

    async def add_comment(self, ticket_id: str, author: str, body: str) -> None:
        self.calls += 1
        raise self.error("boom")

    async def set_status(self, ticket_id: str, value: str, expected: str) -> None:
        self.calls += 1
        raise self.error("boom")

    async def set_priority(self, ticket_id: str, value: str, expected: str) -> None:
        self.calls += 1
        raise self.error("boom")


def build_service(
    repository: MemoryChangeRepository,
    writer: object | None = None,
    **overrides: object,
) -> ChangeService:
    settings = Settings(_env_file=None, **overrides)  # type: ignore[call-arg]
    provider = DevelopmentTicketProvider()
    return ChangeService(
        repository,
        TicketService(provider),
        writer if writer is not None else get_ticket_writer(provider, settings),
        settings,
    )


@pytest.fixture
def api(client: TestClient, repository: MemoryChangeRepository) -> Iterator[TestClient]:
    app.dependency_overrides[get_change_service] = lambda: build_service(repository)
    yield client
    app.dependency_overrides.pop(get_change_service, None)


def draft(
    api: TestClient,
    user: str,
    *,
    ticket_id: str = "INC-1042",
    action: str = "add_comment",
    value: str = "Checked the uplink; still investigating.",
    reason: str | None = None,
    key: str | None = None,
) -> dict:
    body = {"ticket_id": ticket_id, "action": action, "value": value}
    if reason is not None:
        body["reason"] = reason
    headers = as_user(user) | ({"Idempotency-Key": key} if key else {})
    response = api.post(CHANGES, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def status_draft(api: TestClient, user: str, **kwargs: object) -> dict:
    return draft(
        api,
        user,
        action="set_status",
        value="Resolved",
        reason="Uplink replaced and latency is back to normal.",
        **kwargs,  # type: ignore[arg-type]
    )


def ticket_status(api: TestClient, user: str, ticket_id: str) -> str:
    response = api.get(f"/api/v1/tickets/{ticket_id}", headers=as_user(user))
    assert response.status_code == 200, response.text
    return response.json()["status"]


# --- Drafting ------------------------------------------------------------------------


def test_a_draft_changes_nothing_on_the_ticket(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")

    assert change["status"] == "draft"
    assert change["previous_value"] == "Open"
    assert change["requires_approval"] is True
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


def test_comment_draft_needs_no_approval(api: TestClient) -> None:
    change = draft(api, "kuldeep")

    assert change["requires_approval"] is False
    assert change["can"]["confirm"] is True
    assert change["can"]["approve"] is False


def test_cannot_draft_against_another_customers_ticket(api: TestClient) -> None:
    response = api.post(
        CHANGES,
        json={
            "ticket_id": "INC-1035",
            "action": "add_comment",
            "value": "Not mine to comment on.",
        },
        headers=as_user("kuldeep"),
    )

    # The same 404 as reading it: a ticket ID cannot be probed through drafting.
    assert response.status_code == 404


def test_status_change_requires_a_reason(api: TestClient) -> None:
    response = api.post(
        CHANGES,
        json={"ticket_id": "INC-1042", "action": "set_status", "value": "Resolved"},
        headers=as_user("kuldeep"),
    )

    assert response.status_code == 422
    assert "reason" in response.json()["detail"].casefold()


def test_rejects_a_status_that_is_not_allowed(api: TestClient) -> None:
    response = api.post(
        CHANGES,
        json={
            "ticket_id": "INC-1042",
            "action": "set_status",
            "value": "Deleted",
            "reason": "Trying an invented status.",
        },
        headers=as_user("kuldeep"),
    )

    assert response.status_code == 422
    assert "Open" in response.json()["detail"]


def test_rejects_a_change_to_the_value_it_already_has(api: TestClient) -> None:
    response = api.post(
        CHANGES,
        json={
            "ticket_id": "INC-1042",
            "action": "set_status",
            "value": "Open",
            "reason": "It is already open.",
        },
        headers=as_user("kuldeep"),
    )

    assert response.status_code == 422


# --- Confirmation ----------------------------------------------------------------


def test_nothing_is_written_until_the_author_confirms(api: TestClient) -> None:
    change = draft(api, "kuldeep")
    before = api.get("/api/v1/tickets/INC-1042/comments", headers=as_user("kuldeep"))

    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )
    after = api.get("/api/v1/tickets/INC-1042/comments", headers=as_user("kuldeep"))

    assert len(after.json()["items"]) == len(before.json()["items"]) + 1
    assert after.json()["items"][-1]["body"].startswith("Checked the uplink")


def test_another_user_cannot_confirm_someone_elses_change(api: TestClient) -> None:
    change = draft(api, "kuldeep")

    response = api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("nikunj"),
    )

    assert response.status_code == 403


def test_confirming_a_status_change_only_asks_for_approval(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")

    confirmed = api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    ).json()

    assert confirmed["status"] == "pending_approval"
    assert confirmed["expires_at"] is not None
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


def test_confirming_twice_applies_once(api: TestClient) -> None:
    change = draft(api, "kuldeep")
    url = f"{CHANGES}/{change['id']}/confirm"

    first = api.post(url, json={"confirm": True}, headers=as_user("kuldeep"))
    second = api.post(url, json={"confirm": True}, headers=as_user("kuldeep"))

    assert first.status_code == 200
    assert second.status_code == 409
    comments = api.get(
        "/api/v1/tickets/INC-1042/comments", headers=as_user("kuldeep")
    ).json()
    assert [c["body"] for c in comments["items"]].count(
        "Checked the uplink; still investigating."
    ) == 1


# --- Approval --------------------------------------------------------------------


def test_the_author_cannot_approve_their_own_change(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    response = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    assert response.status_code == 403
    assert "your own" in response.json()["detail"].casefold()
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


def test_a_role_without_approval_rights_cannot_approve(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    # Aastha is support: she can read the ticket, but not approve a status change.
    response = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("aastha"),
    )

    assert response.status_code == 403
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


def test_a_second_person_approves_and_the_ticket_changes(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    approved = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True, "note": "Agreed, the fix is verified."},
        headers=as_user("nikunj"),
    )

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applied"
    assert approved.json()["decided_by_name"] == "Nikunj Mateida"
    assert ticket_status(api, "kuldeep", "INC-1042") == "Resolved"


def test_a_security_ticket_needs_a_security_approver(api: TestClient) -> None:
    change = draft(
        api,
        "rohan",
        ticket_id="INC-1035",
        action="set_priority",
        value="High",
        reason="Downgrading after triage; no successful sign-in.",
    )
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("rohan"),
    )

    # Tushar is a regional delivery manager: an approver, but not for security.
    refused = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("tushar"),
    )
    # Tanmay is the SOC lead.
    allowed = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("tanmay"),
    )

    assert refused.status_code == 403
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "applied"


def test_rejecting_leaves_the_ticket_alone(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    rejected = api.post(
        f"{CHANGES}/{change['id']}/reject",
        json={"note": "The root cause is not confirmed yet."},
        headers=as_user("nikunj"),
    )

    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["decision_note"] == "The root cause is not confirmed yet."
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


# --- Idempotency -------------------------------------------------------------------


def test_the_same_idempotency_key_drafts_one_change(api: TestClient) -> None:
    first = draft(api, "kuldeep", key="abc-123")
    second = draft(api, "kuldeep", key="abc-123")

    assert first["id"] == second["id"]


def test_the_same_key_from_another_user_is_a_separate_change(api: TestClient) -> None:
    mine = draft(api, "kuldeep", key="abc-123")
    theirs = draft(api, "nikunj", key="abc-123")

    assert mine["id"] != theirs["id"]


def test_a_repeated_submit_cannot_apply_twice(api: TestClient) -> None:
    change = draft(api, "kuldeep", key="abc-123")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    # The client did not hear the answer and resends the identical draft.
    again = draft(api, "kuldeep", key="abc-123")

    assert again["id"] == change["id"]
    assert again["status"] == "applied"
    comments = api.get(
        "/api/v1/tickets/INC-1042/comments", headers=as_user("kuldeep")
    ).json()
    assert [c["body"] for c in comments["items"]].count(
        "Checked the uplink; still investigating."
    ) == 1


# --- Failures ----------------------------------------------------------------------


def test_a_provider_failure_is_retryable_and_writes_nothing(
    client: TestClient, repository: MemoryChangeRepository
) -> None:
    writer = FailingWriter()
    app.dependency_overrides[get_change_service] = lambda: build_service(
        repository, writer
    )
    change = draft(client, "kuldeep")

    failed = client.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    ).json()

    assert failed["status"] == "failed"
    assert failed["can"]["retry"] is True
    assert "try again" in failed["error"].casefold()
    app.dependency_overrides.pop(get_change_service, None)


def test_a_ticket_changed_elsewhere_is_never_overwritten(
    client: TestClient, repository: MemoryChangeRepository
) -> None:
    writer = FailingWriter(stale=True)
    app.dependency_overrides[get_change_service] = lambda: build_service(
        repository, writer
    )
    change = draft(client, "kuldeep")

    failed = client.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    ).json()

    assert failed["status"] == "failed"
    # Nothing to retry: the draft was made against a ticket that has moved on.
    assert failed["can"]["retry"] is False
    assert "draft it again" in failed["error"].casefold()
    app.dependency_overrides.pop(get_change_service, None)


def test_a_stale_status_change_is_refused_by_the_provider(api: TestClient) -> None:
    first = status_draft(api, "kuldeep")
    second = draft(
        api,
        "kuldeep",
        action="set_status",
        value="In progress",
        reason="Picking this up now.",
    )
    for change in (first, second):
        api.post(
            f"{CHANGES}/{change['id']}/confirm",
            json={"confirm": True},
            headers=as_user("kuldeep"),
        )

    applied = api.post(
        f"{CHANGES}/{first['id']}/approve",
        json={"confirm": True},
        headers=as_user("nikunj"),
    ).json()
    # Both were drafted against "Open"; the second is now stale.
    stale = api.post(
        f"{CHANGES}/{second['id']}/approve",
        json={"confirm": True},
        headers=as_user("nikunj"),
    ).json()

    assert applied["status"] == "applied"
    assert stale["status"] == "failed"
    assert ticket_status(api, "kuldeep", "INC-1042") == "Resolved"


# --- Cancel, revert and listing ----------------------------------------------------


def test_the_author_can_cancel_a_pending_change(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    cancelled = api.post(f"{CHANGES}/{change['id']}/cancel", headers=as_user("kuldeep"))

    assert cancelled.json()["status"] == "cancelled"
    assert ticket_status(api, "kuldeep", "INC-1042") == "Open"


def test_reverting_drafts_the_opposite_change(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )
    api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("nikunj"),
    )

    undo = api.post(
        f"{CHANGES}/{change['id']}/revert", json={}, headers=as_user("kuldeep")
    )

    assert undo.status_code == 201, undo.text
    assert undo.json()["value"] == "Open"
    assert undo.json()["status"] == "draft"
    assert undo.json()["reverts_id"] == change["id"]
    # The undo is only a draft: the ticket stays as it was applied.
    assert ticket_status(api, "kuldeep", "INC-1042") == "Resolved"


def test_a_comment_cannot_be_reverted(api: TestClient) -> None:
    change = draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    response = api.post(
        f"{CHANGES}/{change['id']}/revert", json={}, headers=as_user("kuldeep")
    )

    assert response.status_code == 409


def test_the_queue_shows_mine_and_the_ones_i_can_approve(api: TestClient) -> None:
    mine = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{mine['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    queue = api.get(f"{CHANGES}?open_only=true", headers=as_user("nikunj")).json()

    ids = [item["id"] for item in queue["items"]]
    assert mine["id"] in ids
    assert next(item for item in queue["items"] if item["id"] == mine["id"])["can"][
        "approve"
    ]


def test_a_change_on_another_customers_ticket_is_not_visible(
    api: TestClient, repository: MemoryChangeRepository
) -> None:
    hidden = draft(api, "rohan", ticket_id="INC-1035", value="SOC note, bravo only.")

    queue = api.get(CHANGES, headers=as_user("kuldeep")).json()
    direct = api.get(f"{CHANGES}/{hidden['id']}", headers=as_user("kuldeep"))

    assert [item["id"] for item in queue["items"]] == []
    assert direct.status_code == 404


def test_an_unknown_change_is_a_404(api: TestClient) -> None:
    response = api.get(f"{CHANGES}/{uuid.uuid4()}", headers=as_user("kuldeep"))

    assert response.status_code == 404


# --- Policy and audit ----------------------------------------------------------------


def test_the_policy_says_what_this_user_may_do(api: TestClient) -> None:
    support = api.get(f"{CHANGES}/policy", headers=as_user("aastha")).json()
    lead = api.get(f"{CHANGES}/policy", headers=as_user("nikunj")).json()

    assert support["enabled"] is True
    assert support["can_approve"] is False
    assert lead["can_approve"] is True
    statuses = next(a for a in lead["actions"] if a["action"] == "set_status")
    assert statuses["options"] == ["Open", "In progress", "Resolved"]
    assert statuses["requires_approval"] is True


def test_writes_can_be_switched_off_entirely(
    client: TestClient, repository: MemoryChangeRepository
) -> None:
    app.dependency_overrides[get_change_service] = lambda: build_service(
        repository, None, ticket_writes_enabled=False
    )

    policy = client.get(f"{CHANGES}/policy", headers=as_user("kuldeep")).json()
    response = client.post(
        CHANGES,
        json={"ticket_id": "INC-1042", "action": "add_comment", "value": "Hello."},
        headers=as_user("kuldeep"),
    )

    assert policy["enabled"] is False
    assert response.status_code == 503
    app.dependency_overrides.pop(get_change_service, None)


def test_every_step_is_audited(api: TestClient, audit_log: MemoryAuditRecorder) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )
    api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("nikunj"),
    )

    events = [event.event_type for event in audit_log.events]
    assert "ticket.change.drafted" in events
    assert "ticket.change.confirmed" in events
    assert "ticket.change.approved" in events
    approval = next(
        event
        for event in audit_log.events
        if event.event_type == "ticket.change.approved"
    )
    assert approval.actor_id == "dev-nikunj"
    assert approval.payload["author"] == "dev-kuldeep"
    assert approval.resource_id == "INC-1042"


def test_applied_changes_are_counted(api: TestClient) -> None:
    before = TICKET_CHANGES.value(action="add_comment", outcome="applied")
    change = draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    assert TICKET_CHANGES.value(action="add_comment", outcome="applied") == before + 1


def test_a_reader_without_a_draft_role_is_refused(
    api: TestClient, use_settings: object
) -> None:
    response = api.post(
        CHANGES,
        json={"ticket_id": "INC-1042", "action": "add_comment", "value": "Hello."},
        headers={"X-Development-User": "unknown-person"},
    )

    assert response.status_code == 401


def test_the_ticket_shows_its_own_change_history(api: TestClient) -> None:
    change = draft(api, "kuldeep")

    history = api.get(
        "/api/v1/tickets/INC-1042/changes", headers=as_user("kuldeep")
    ).json()

    assert [item["id"] for item in history["items"]] == [change["id"]]


def test_change_history_of_an_unreachable_ticket_is_a_404(api: TestClient) -> None:
    response = api.get("/api/v1/tickets/INC-1035/changes", headers=as_user("kuldeep"))

    assert response.status_code == 404


# --- Category access (app/core/roles.py) ---------------------------------------------


def test_read_only_category_can_be_read_but_not_changed(api: TestClient) -> None:
    # Tushar (regional delivery manager) reaches bravo-central's security tickets.
    ticket = api.get("/api/v1/tickets/INC-1035", headers=as_user("tushar"))
    comment = api.post(
        CHANGES,
        json={"ticket_id": "INC-1035", "action": "add_comment", "value": "Noted."},
        headers=as_user("tushar"),
    )

    assert ticket.status_code == 200
    assert comment.status_code == 403
    assert "Security" in comment.json()["detail"]


def test_a_coordinator_comments_but_cannot_change_status(api: TestClient) -> None:
    comment = draft(api, "coordinator")
    status_change = api.post(
        CHANGES,
        json={
            "ticket_id": "INC-1042",
            "action": "set_status",
            "value": "Resolved",
            "reason": "Customer confirmed it works.",
        },
        headers=as_user("coordinator"),
    )

    assert comment["status"] == "draft"
    assert status_change.status_code == 403


def test_the_soc_lead_cannot_approve_a_network_change(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")
    api.post(
        f"{CHANGES}/{change['id']}/confirm",
        json={"confirm": True},
        headers=as_user("kuldeep"),
    )

    refused = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("tanmay"),
    )
    allowed = api.post(
        f"{CHANGES}/{change['id']}/approve",
        json={"confirm": True},
        headers=as_user("projecthead"),
    )

    assert refused.status_code == 403
    assert allowed.status_code == 200, allowed.text


def test_approver_list_follows_the_category(api: TestClient) -> None:
    change = status_draft(api, "kuldeep")

    assert change["approver_roles"] == [
        "managing_director",
        "project_head",
        "noc_team_lead",
        "regional_delivery_manager",
    ]


def test_the_policy_for_one_category(api: TestClient) -> None:
    network = api.get(
        f"{CHANGES}/policy", params={"category": "Network"}, headers=as_user("kuldeep")
    ).json()
    security = api.get(
        f"{CHANGES}/policy", params={"category": "Security"}, headers=as_user("kuldeep")
    ).json()

    assert network["access"] == "manage"
    assert network["can_approve"] is True
    assert all(action["allowed"] for action in network["actions"])
    assert security["access"] == "read"
    assert security["can_approve"] is False
    assert not any(action["allowed"] for action in security["actions"])


def test_the_assistant_cannot_draft_outside_the_users_access(
    repository: MemoryChangeRepository,
) -> None:
    context = ToolContext(
        user=DEVELOPMENT_USERS["tushar"],
        tickets=None,
        knowledge=None,
        sources=SourceBook(),
        changes=build_service(repository),
    )

    outcome = asyncio.run(
        draft_ticket_change(
            context,
            DraftChangeArgs(
                ticket_id="INC-1035", action="add_comment", value="From chat."
            ),
        )
    )

    assert outcome.status == "error"
    assert "Security" in outcome.data["error"]
