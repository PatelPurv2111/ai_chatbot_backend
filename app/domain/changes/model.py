"""The stored ticket-change request and its lifecycle."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.domain.changes.policy import ChangeAction

ChangeStatus = Literal[
    "draft",
    "pending_approval",
    "applying",
    "applied",
    "rejected",
    "cancelled",
    "expired",
    "failed",
]

# Nothing more happens to a change in these states (except a revert of an applied one).
FINAL_STATUSES: frozenset[str] = frozenset(
    {"applied", "rejected", "cancelled", "expired"}
)
OPEN_STATUSES: frozenset[str] = frozenset({"draft", "pending_approval"})


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    id: uuid.UUID
    ticket_id: str
    ticket_subject: str
    customer_id: str
    site_id: str
    category: str
    action: ChangeAction
    # Comment text, or the new status or priority.
    value: str
    # The status or priority when drafted; the applier refuses if it has moved since.
    previous_value: str | None
    reason: str | None
    status: ChangeStatus
    created_by: str
    created_by_name: str | None
    created_via: str
    idempotency_key: str | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None = None
    expires_at: datetime | None = None
    decided_by: str | None = None
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    applied_by: str | None = None
    applied_at: datetime | None = None
    attempts: int = 0
    error: str | None = None
    retryable: bool = False
    reverts_id: uuid.UUID | None = None
    reverted_by_id: uuid.UUID | None = None
