"""Which ticket changes exist and who may draft, confirm and approve them.

Pure functions, so the rules are easy to read and test. The backend decides;
the frontend only mirrors the answers it is given.
"""

from dataclasses import dataclass
from typing import Literal

from app.core.roles import (
    SECURITY_TICKET_APPROVER_ROLES,
    TICKET_APPROVER_ROLES,
    TICKET_DRAFT_ROLES,
)
from app.schemas.tickets import Ticket

ChangeAction = Literal["add_comment", "set_status", "set_priority"]

STATUSES: tuple[str, ...] = ("Open", "In progress", "Resolved")
PRIORITIES: tuple[str, ...] = ("Critical", "High", "Medium", "Low")

COMMENT_MAX_LENGTH = 2000
REASON_MIN_LENGTH = 5
REASON_MAX_LENGTH = 500


@dataclass(frozen=True, slots=True)
class ActionPolicy:
    action: ChangeAction
    label: str
    description: str
    # False: the author's own confirmation is enough. True: a second person with an
    # approver role must approve before anything is written.
    requires_approval: bool
    reversible: bool
    draft_roles: tuple[str, ...]


POLICIES: dict[ChangeAction, ActionPolicy] = {
    "add_comment": ActionPolicy(
        action="add_comment",
        label="Add a comment",
        description="Adds a work note. Comments cannot be removed afterwards.",
        requires_approval=False,
        reversible=False,
        draft_roles=TICKET_DRAFT_ROLES,
    ),
    "set_status": ActionPolicy(
        action="set_status",
        label="Change status",
        description=(
            "Moves the ticket to another status. Needs a second person's approval."
        ),
        requires_approval=True,
        reversible=True,
        draft_roles=TICKET_DRAFT_ROLES,
    ),
    "set_priority": ActionPolicy(
        action="set_priority",
        label="Change priority",
        description="Changes the ticket priority. Needs a second person's approval.",
        requires_approval=True,
        reversible=True,
        draft_roles=TICKET_DRAFT_ROLES,
    ),
}


def options(action: ChangeAction) -> tuple[str, ...]:
    return {"set_status": STATUSES, "set_priority": PRIORITIES}.get(action, ())


def canonical_value(action: ChangeAction, value: str) -> str | None:
    """The allowed spelling of ``value`` for a status or priority, else ``None``."""
    for option in options(action):
        if option.casefold() == value.strip().casefold():
            return option
    return None


def current_value(action: ChangeAction, ticket: Ticket) -> str | None:
    if action == "set_status":
        return ticket.status
    if action == "set_priority":
        return ticket.priority
    return None


def may_draft(action: ChangeAction, roles: frozenset[str]) -> bool:
    return bool(roles & set(POLICIES[action].draft_roles))


def approver_roles(action: ChangeAction, category: str) -> tuple[str, ...]:
    """Roles that may approve; empty when the action needs no approval."""
    if not POLICIES[action].requires_approval:
        return ()
    if category.casefold() == "security":
        return SECURITY_TICKET_APPROVER_ROLES
    return TICKET_APPROVER_ROLES


def may_approve(
    action: ChangeAction,
    category: str,
    roles: frozenset[str],
    *,
    is_author: bool,
) -> bool:
    """Never the author: a second pair of eyes is the point of approval."""
    return not is_author and bool(roles & set(approver_roles(action, category)))
