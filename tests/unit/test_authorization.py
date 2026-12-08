"""The role rule book (``app/core/roles.py``) and how every path enforces it."""

import pytest
from fastapi import HTTPException

from app.core.authorization import CurrentUser, require_resource_access
from app.core.development_identities import DEVELOPMENT_USERS
from app.core.roles import (
    MANAGE_USERS,
    ROLES,
    TicketAccess,
    assignable_roles,
    has_permission,
    roles_with_access,
    ticket_access,
)
from app.services.tickets import can_access

READ, COMMENT, WORK, MANAGE = (
    TicketAccess.READ,
    TicketAccess.COMMENT,
    TicketAccess.WORK,
    TicketAccess.MANAGE,
)


def user_with(role: str) -> CurrentUser:
    return CurrentUser(
        subject="u1",
        username=None,
        roles=frozenset({role}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-north"}),
    )


# --- The rule book ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "network", "security", "access"),
    [
        ("managing_director", MANAGE, MANAGE, MANAGE),
        ("project_head", MANAGE, READ, MANAGE),
        ("project_coordinator", COMMENT, COMMENT, COMMENT),
        ("noc_team_lead", MANAGE, READ, MANAGE),
        ("soc_team_lead", READ, MANAGE, READ),
        ("regional_delivery_manager", MANAGE, READ, MANAGE),
        ("support", COMMENT, READ, WORK),
        ("junior_network_engineer", WORK, READ, READ),
        ("soc_analyst", READ, WORK, READ),
        ("it_ot_specialist", WORK, READ, WORK),
    ],
)
def test_each_role_has_its_access_per_category(
    role: str, network: TicketAccess, security: TicketAccess, access: TicketAccess
) -> None:
    roles = {role}

    assert ticket_access(roles, "Network") == network
    assert ticket_access(roles, "Security") == security
    assert ticket_access(roles, "Access") == access


def test_category_names_are_matched_without_case() -> None:
    assert ticket_access({"noc_team_lead"}, "  network ") == MANAGE


def test_an_unlisted_category_is_read_only_except_for_the_director() -> None:
    assert ticket_access({"noc_team_lead"}, "Hardware") == READ
    assert ticket_access({"managing_director"}, "Hardware") == MANAGE


def test_an_unknown_role_has_no_access() -> None:
    assert ticket_access({"guest"}, "Network") == TicketAccess.NONE
    assert not has_permission({"guest"}, MANAGE_USERS)


def test_several_roles_take_the_highest_access() -> None:
    assert ticket_access({"soc_analyst", "noc_team_lead"}, "Security") == WORK
    assert ticket_access({"soc_analyst", "noc_team_lead"}, "Network") == MANAGE


def test_who_may_manage_users() -> None:
    assert [key for key in ROLES if has_permission({key}, MANAGE_USERS)] == [
        "managing_director",
        "project_head",
        "noc_team_lead",
        "soc_team_lead",
    ]


def test_only_the_director_may_assign_every_role() -> None:
    assert assignable_roles({"managing_director"}) == list(ROLES)
    assert assignable_roles({"soc_team_lead"}) == ["soc_analyst", "soc_intern"]
    assert "managing_director" not in assignable_roles({"project_head"})
    # A permission is needed too: a role without one assigns nothing.
    assert assignable_roles({"support"}) == []


def test_security_approvers_are_the_soc_lead_and_the_director() -> None:
    assert roles_with_access("Security", MANAGE) == (
        "managing_director",
        "soc_team_lead",
    )


def test_a_category_with_no_access_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.roles import RoleDefinition
    from app.integrations.development.tickets import TICKETS

    monkeypatch.setitem(
        ROLES,
        "network_only",
        RoleDefinition(
            key="network_only",
            label="Network only",
            description="",
            tickets={"Network": READ},
        ),
    )
    tickets = {ticket.id: ticket for ticket in TICKETS}
    user = user_with("network_only")

    assert can_access(user, tickets["INC-1042"])  # Network
    assert not can_access(user, tickets["INC-1038"])  # Access, not in its table


# --- Tenant scope still applies on top ----------------------------------------------


def test_tenant_policy_rejects_another_customer() -> None:
    with pytest.raises(HTTPException, match="Customer access denied"):
        require_resource_access(user_with("managing_director"), "customer-b")


def test_development_soc_analyst_cannot_access_noc_customer() -> None:
    rohan = DEVELOPMENT_USERS["rohan"]

    with pytest.raises(HTTPException, match="Customer access denied"):
        require_resource_access(rohan, "customer-alpha")
