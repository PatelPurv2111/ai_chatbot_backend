import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.changes.model import ChangeStatus
from app.domain.changes.policy import (
    COMMENT_MAX_LENGTH,
    REASON_MAX_LENGTH,
    ChangeAction,
)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ChangeDraftIn(Strict):
    ticket_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    action: ChangeAction
    # Comment text, or the new status or priority.
    value: str = Field(min_length=1, max_length=COMMENT_MAX_LENGTH)
    # Required for status and priority changes: why it is being done.
    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


class ConfirmIn(Strict):
    # An explicit yes: a request without it never changes anything.
    confirm: Literal[True]


class ApproveIn(Strict):
    confirm: Literal[True]
    note: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


class RejectIn(Strict):
    note: str = Field(min_length=3, max_length=REASON_MAX_LENGTH)


class RevertIn(Strict):
    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


class ChangePermissions(BaseModel):
    """What the current user may do with this change right now."""

    confirm: bool
    approve: bool
    reject: bool
    cancel: bool
    retry: bool
    revert: bool


class TicketChange(BaseModel):
    id: uuid.UUID
    ticket_id: str
    ticket_subject: str
    customer_id: str
    site_id: str
    action: ChangeAction
    value: str
    previous_value: str | None
    reason: str | None
    status: ChangeStatus
    requires_approval: bool
    approver_roles: list[str]
    created_by: str
    created_by_name: str | None
    created_via: str
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    expires_at: datetime | None
    decided_by_name: str | None
    decided_at: datetime | None
    decision_note: str | None
    applied_at: datetime | None
    attempts: int
    error: str | None
    reverts_id: uuid.UUID | None
    reverted_by_id: uuid.UUID | None
    is_mine: bool
    can: ChangePermissions


class TicketChangeList(BaseModel):
    items: list[TicketChange]
    total: int


class ActionOption(BaseModel):
    action: ChangeAction
    label: str
    description: str
    requires_approval: bool
    reversible: bool
    # New status or priority values; empty for comments.
    options: list[str]
    # Whether the current user may draft this action.
    allowed: bool


class ChangePolicy(BaseModel):
    """What ticket changes exist and who may do what; drives the change form."""

    enabled: bool
    approval_hours: int
    actions: list[ActionOption]
    can_approve: bool
    # For a policy asked about one category: none, read, comment, work or manage.
    access: str | None = None
