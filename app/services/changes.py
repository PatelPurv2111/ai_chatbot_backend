"""Controlled ticket changes (Phase 11).

Nothing is written to the ticket platform until a change has passed every gate:

1. **Draft** — validated against the ticket and the author's roles. Stored only.
2. **Confirm** — the author says yes explicitly. A comment is applied here; a
   status or priority change goes to ``pending_approval`` instead.
3. **Approve** — a *different* person with an approver role agrees. Then it is
   applied.

Applying is guarded twice: the row moves to ``applying`` only from the state it
was expected to be in, so two callers can never both write; and the provider is
given the value the draft was based on, so a ticket changed elsewhere in the
meantime is refused rather than overwritten.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import Depends, HTTPException, status

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.metrics import TICKET_CHANGES
from app.core.roles import MANAGE, READ, TICKET_CATEGORIES, ticket_access
from app.domain.changes.model import ChangeRecord
from app.domain.changes.policy import (
    POLICIES,
    ActionPolicy,
    ChangeAction,
    approver_roles,
    canonical_value,
    current_value,
    may_approve,
    may_draft,
    options,
)
from app.domain.tickets.provider import (
    TicketChangedElsewhere,
    TicketProviderError,
    TicketWriter,
)
from app.repositories.changes import ChangeRepository, SqlChangeRepository
from app.schemas.changes import (
    ActionOption,
    ChangeDraftIn,
    ChangePermissions,
    ChangePolicy,
    TicketChange,
)
from app.schemas.tickets import Ticket
from app.services.tickets import (
    TicketNotAccessible,
    TicketService,
    get_ticket_provider,
    get_ticket_service,
)

logger = structlog.get_logger()

CHANGE_NOT_FOUND = "Change request not found"
WRITES_DISABLED = "Ticket changes are switched off"


class ChangeConflict(Exception):
    """The change was no longer in the state the caller acted on."""


class ChangeService:
    def __init__(
        self,
        repository: ChangeRepository,
        tickets: TicketService,
        writer: TicketWriter | None,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._tickets = tickets
        self._writer = writer
        self._settings = settings

    # --- Reading -------------------------------------------------------------------

    def policy(self, user: CurrentUser, category: str | None = None) -> ChangePolicy:
        """What this user may do on tickets of ``category``; with no category,
        on any ticket they can reach."""
        categories = (category,) if category else TICKET_CATEGORIES
        return ChangePolicy(
            enabled=self._settings.ticket_writes_enabled and self._writer is not None,
            approval_hours=self._settings.ticket_change_approval_hours,
            actions=[
                ActionOption(
                    action=policy.action,
                    label=policy.label,
                    description=policy.description,
                    requires_approval=policy.requires_approval,
                    reversible=policy.reversible,
                    options=list(options(policy.action)),
                    allowed=any(
                        may_draft(policy.action, name, user.roles)
                        for name in categories
                    ),
                )
                for policy in POLICIES.values()
            ],
            can_approve=any(
                ticket_access(user.roles, name) >= MANAGE for name in categories
            ),
            access=ticket_access(user.roles, category).label if category else None,
        )

    def can_see(self, user: CurrentUser, record: ChangeRecord) -> bool:
        """Same rule as reading the ticket itself."""
        return (
            record.customer_id in user.customer_ids
            and record.site_id in user.site_ids
            and ticket_access(user.roles, record.category) >= READ
        )

    async def get(self, user: CurrentUser, change_id: uuid.UUID) -> ChangeRecord:
        record = await self._repository.get(change_id)
        if record is None or not self.can_see(user, record):
            # Same answer for "missing" and "not yours", as everywhere else.
            raise HTTPException(status.HTTP_404_NOT_FOUND, CHANGE_NOT_FOUND)
        return await self._expire_if_due(record)

    async def for_ticket(self, user: CurrentUser, ticket_id: str) -> list[ChangeRecord]:
        await self._ticket_for(user, ticket_id)  # 404s if not accessible
        records = await self._repository.for_ticket(ticket_id)
        return [await self._expire_if_due(record) for record in records]

    async def visible_to(
        self, user: CurrentUser, only_open: bool
    ) -> list[ChangeRecord]:
        records = await self._repository.visible_to(
            user.subject, user.customer_ids, only_open
        )
        found = [
            await self._expire_if_due(record)
            for record in records
            if self.can_see(user, record)
        ]
        if only_open:
            return [record for record in found if record.status != "expired"]
        return found

    async def _expire_if_due(self, record: ChangeRecord) -> ChangeRecord:
        """An unapproved change goes stale rather than waiting for ever."""
        if record.status != "pending_approval" or record.expires_at is None:
            return record
        if record.expires_at > datetime.now(UTC):
            return record
        expired = await self._repository.transition(
            record.id, frozenset({"pending_approval"}), "expired"
        )
        if expired is not None:
            TICKET_CHANGES.inc(action=record.action, outcome="expired")
        return expired or record

    # --- Drafting ------------------------------------------------------------------

    async def draft(
        self,
        user: CurrentUser,
        request: ChangeDraftIn,
        *,
        idempotency_key: str | None,
        via: str = "ui",
    ) -> tuple[ChangeRecord, bool]:
        """Validate and store a draft. Returns the record and whether it is new."""
        self._require_writes()
        if idempotency_key:
            existing = await self._repository.by_idempotency_key(
                user.subject, idempotency_key
            )
            if existing is not None:
                # A retried submit returns the first change; it never makes a second.
                return existing, False

        ticket = await self._ticket_for(user, request.ticket_id)
        action: ChangeAction = request.action
        if not may_draft(action, ticket.category, user.roles):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your role cannot make this change on {ticket.category} tickets",
            )
        value, previous = self._validate_value(action, request.value, ticket)
        reason = (request.reason or "").strip() or None
        if POLICIES[action].requires_approval and reason is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A reason is required for this change",
            )

        now = datetime.now(UTC)
        record = ChangeRecord(
            id=uuid.uuid4(),
            ticket_id=ticket.id,
            ticket_subject=ticket.subject,
            customer_id=ticket.customer_id,
            site_id=ticket.site_id,
            category=ticket.category,
            action=action,
            value=value,
            previous_value=previous,
            reason=reason,
            status="draft",
            created_by=user.subject,
            created_by_name=user.username,
            created_via=via,
            idempotency_key=idempotency_key,
            created_at=now,
            updated_at=now,
        )
        await self._repository.create(record)
        TICKET_CHANGES.inc(action=action, outcome="drafted")
        return record, True

    def _validate_value(
        self, action: ChangeAction, raw: str, ticket: Ticket
    ) -> tuple[str, str | None]:
        if action == "add_comment":
            body = raw.strip()
            if not body:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "The comment is empty"
                )
            return body, None
        value = canonical_value(action, raw)
        if value is None:
            allowed = ", ".join(options(action))
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Choose one of: {allowed}"
            )
        previous = current_value(action, ticket)
        if value == previous:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"The ticket is already {value}",
            )
        return value, previous

    # --- Decisions -----------------------------------------------------------------

    async def confirm(self, user: CurrentUser, change_id: uuid.UUID) -> ChangeRecord:
        """The author says yes. Applies now, or asks for approval."""
        self._require_writes()
        record = await self.get(user, change_id)
        if record.created_by != user.subject:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only the author can confirm this change"
            )
        self._require_status(record, {"draft"})

        if not POLICIES[record.action].requires_approval:
            return await self._apply(user, record, expected=frozenset({"draft"}))

        now = datetime.now(UTC)
        moved = await self._repository.transition(
            record.id,
            frozenset({"draft"}),
            "pending_approval",
            submitted_at=now,
            expires_at=now
            + timedelta(hours=self._settings.ticket_change_approval_hours),
        )
        if moved is None:
            raise ChangeConflict(record.id)
        TICKET_CHANGES.inc(action=record.action, outcome="submitted")
        return moved

    async def approve(
        self, user: CurrentUser, change_id: uuid.UUID, note: str | None
    ) -> ChangeRecord:
        self._require_writes()
        record = await self.get(user, change_id)
        self._require_status(record, {"pending_approval"})
        self._require_approver(user, record)
        decided = await self._repository.transition(
            record.id,
            frozenset({"pending_approval"}),
            "pending_approval",
            decided_by=user.subject,
            decided_by_name=user.username,
            decided_at=datetime.now(UTC),
            decision_note=(note or "").strip() or None,
        )
        if decided is None:
            raise ChangeConflict(record.id)
        return await self._apply(
            user, decided, expected=frozenset({"pending_approval"})
        )

    async def reject(
        self, user: CurrentUser, change_id: uuid.UUID, note: str
    ) -> ChangeRecord:
        record = await self.get(user, change_id)
        self._require_status(record, {"pending_approval"})
        self._require_approver(user, record)
        rejected = await self._repository.transition(
            record.id,
            frozenset({"pending_approval"}),
            "rejected",
            decided_by=user.subject,
            decided_by_name=user.username,
            decided_at=datetime.now(UTC),
            decision_note=note.strip(),
        )
        if rejected is None:
            raise ChangeConflict(record.id)
        TICKET_CHANGES.inc(action=record.action, outcome="rejected")
        return rejected

    async def cancel(self, user: CurrentUser, change_id: uuid.UUID) -> ChangeRecord:
        record = await self.get(user, change_id)
        if record.created_by != user.subject:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only the author can cancel this change"
            )
        cancelled = await self._repository.transition(
            record.id,
            frozenset({"draft", "pending_approval", "failed"}),
            "cancelled",
            decided_by=user.subject,
            decided_by_name=user.username,
            decided_at=datetime.now(UTC),
        )
        if cancelled is None:
            raise ChangeConflict(record.id)
        TICKET_CHANGES.inc(action=record.action, outcome="cancelled")
        return cancelled

    async def retry(self, user: CurrentUser, change_id: uuid.UUID) -> ChangeRecord:
        """Try a failed write again. Only the author, and only if it may be retried."""
        self._require_writes()
        record = await self.get(user, change_id)
        if record.created_by != user.subject:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Only the author can retry this change"
            )
        self._require_status(record, {"failed"})
        if not record.retryable:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This change cannot be retried; draft it again.",
            )
        if record.attempts >= self._settings.ticket_change_max_attempts:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This change has failed too many times; draft it again.",
            )
        return await self._apply(user, record, expected=frozenset({"failed"}))

    async def revert(
        self, user: CurrentUser, change_id: uuid.UUID, reason: str | None
    ) -> ChangeRecord:
        """Undo an applied status or priority change by making the opposite one.

        The undo is a change request of its own, so it is confirmed, approved and
        audited exactly like any other write. Comments cannot be reverted.
        """
        self._require_writes()
        record = await self.get(user, change_id)
        if record.status != "applied":
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Only an applied change can be reverted"
            )
        if not POLICIES[record.action].reversible or record.previous_value is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This change cannot be undone"
            )
        if record.reverted_by_id is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This change was already reverted"
            )
        undo, _ = await self.draft(
            user,
            ChangeDraftIn(
                ticket_id=record.ticket_id,
                action=record.action,
                value=record.previous_value,
                reason=(reason or "").strip()
                or f"Undo of change {record.id} back to {record.previous_value}",
            ),
            idempotency_key=f"revert-{record.id}",
            via=record.created_via,
        )
        if undo.reverts_id is None:
            linked = await self._repository.transition(
                undo.id, frozenset({"draft"}), "draft", reverts_id=record.id
            )
            undo = linked or undo
            await self._repository.transition(
                record.id, frozenset({"applied"}), "applied", reverted_by_id=undo.id
            )
        return undo

    # --- Applying ------------------------------------------------------------------

    async def _apply(
        self, user: CurrentUser, record: ChangeRecord, expected: frozenset[str]
    ) -> ChangeRecord:
        """Write the change to the ticket platform, exactly once."""
        claimed = await self._repository.transition(
            record.id, expected, "applying", attempts=record.attempts + 1, error=None
        )
        if claimed is None:
            # Someone else already moved this change on: never write twice.
            raise ChangeConflict(record.id)

        try:
            await self._write(user, claimed)
        except TicketChangedElsewhere as exc:
            logger.info(
                "ticket_change_stale", change_id=str(claimed.id), error=str(exc)
            )
            return await self._fail(
                claimed,
                "The ticket changed since this was drafted. Draft it again.",
                retryable=False,
            )
        except (TicketProviderError, OSError) as exc:
            logger.error(
                "ticket_change_write_failed",
                change_id=str(claimed.id),
                error=str(exc),
            )
            return await self._fail(
                claimed,
                "The ticket system did not accept the change. You can try again.",
                retryable=True,
            )

        applied = await self._repository.transition(
            claimed.id,
            frozenset({"applying"}),
            "applied",
            applied_by=user.subject,
            applied_at=datetime.now(UTC),
            error=None,
            retryable=False,
        )
        if applied is None:
            raise ChangeConflict(claimed.id)
        TICKET_CHANGES.inc(action=applied.action, outcome="applied")
        return applied

    async def _write(self, user: CurrentUser, record: ChangeRecord) -> None:
        assert self._writer is not None
        if record.action == "add_comment":
            author = user.username or user.subject
            await self._writer.add_comment(record.ticket_id, author, record.value)
        elif record.action == "set_status":
            await self._writer.set_status(
                record.ticket_id, record.value, record.previous_value or ""
            )
        else:
            await self._writer.set_priority(
                record.ticket_id, record.value, record.previous_value or ""
            )

    async def _fail(
        self, record: ChangeRecord, message: str, *, retryable: bool
    ) -> ChangeRecord:
        failed = await self._repository.transition(
            record.id,
            frozenset({"applying"}),
            "failed",
            error=message,
            retryable=retryable
            and record.attempts < self._settings.ticket_change_max_attempts,
        )
        TICKET_CHANGES.inc(action=record.action, outcome="failed")
        return failed or record

    # --- Helpers -------------------------------------------------------------------

    def _require_writes(self) -> None:
        if not self._settings.ticket_writes_enabled or self._writer is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, WRITES_DISABLED)

    def _require_status(self, record: ChangeRecord, allowed: set[str]) -> None:
        if record.status not in allowed:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This change is {record.status.replace('_', ' ')}",
            )

    def _require_approver(self, user: CurrentUser, record: ChangeRecord) -> None:
        if not may_approve(
            record.action,
            record.category,
            user.roles,
            is_author=record.created_by == user.subject,
        ):
            detail = (
                "You cannot approve your own change"
                if record.created_by == user.subject
                else "Your role cannot approve this change"
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail)

    async def _ticket_for(self, user: CurrentUser, ticket_id: str) -> Ticket:
        try:
            return await self._tickets.get(user, ticket_id)
        except TicketNotAccessible:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ticket not found") from None

    # --- Presentation --------------------------------------------------------------

    def to_schema(self, user: CurrentUser, record: ChangeRecord) -> TicketChange:
        policy: ActionPolicy = POLICIES[record.action]
        is_author = record.created_by == user.subject
        approver = may_approve(
            record.action, record.category, user.roles, is_author=is_author
        )
        return TicketChange(
            id=record.id,
            ticket_id=record.ticket_id,
            ticket_subject=record.ticket_subject,
            customer_id=record.customer_id,
            site_id=record.site_id,
            action=record.action,
            value=record.value,
            previous_value=record.previous_value,
            reason=record.reason,
            status=record.status,
            requires_approval=policy.requires_approval,
            approver_roles=list(approver_roles(record.action, record.category)),
            created_by=record.created_by,
            created_by_name=record.created_by_name,
            created_via=record.created_via,
            created_at=record.created_at,
            updated_at=record.updated_at,
            submitted_at=record.submitted_at,
            expires_at=record.expires_at,
            decided_by_name=record.decided_by_name,
            decided_at=record.decided_at,
            decision_note=record.decision_note,
            applied_at=record.applied_at,
            attempts=record.attempts,
            error=record.error,
            reverts_id=record.reverts_id,
            reverted_by_id=record.reverted_by_id,
            is_mine=is_author,
            can=ChangePermissions(
                confirm=is_author and record.status == "draft",
                approve=approver and record.status == "pending_approval",
                reject=approver and record.status == "pending_approval",
                cancel=is_author
                and record.status in ("draft", "pending_approval", "failed"),
                retry=is_author and record.status == "failed" and record.retryable,
                revert=(
                    record.status == "applied"
                    and policy.reversible
                    and record.previous_value is not None
                    and record.reverted_by_id is None
                    and may_draft(record.action, record.category, user.roles)
                ),
            ),
        )

    def list_schema(
        self, user: CurrentUser, records: Sequence[ChangeRecord]
    ) -> list[TicketChange]:
        return [self.to_schema(user, record) for record in records]


def get_change_repository(
    settings: Settings = Depends(get_settings),
) -> ChangeRepository:
    return SqlChangeRepository(settings.database_url)


def get_ticket_writer(
    provider: object = Depends(get_ticket_provider),
    settings: Settings = Depends(get_settings),
) -> TicketWriter | None:
    """The provider's write half, when it has one and writes are switched on."""
    if not settings.ticket_writes_enabled:
        return None
    if all(
        hasattr(provider, name)
        for name in ("add_comment", "set_status", "set_priority")
    ):
        return provider  # type: ignore[return-value]
    return None


def get_change_service(
    repository: ChangeRepository = Depends(get_change_repository),
    tickets: TicketService = Depends(get_ticket_service),
    writer: TicketWriter | None = Depends(get_ticket_writer),
    settings: Settings = Depends(get_settings),
) -> ChangeService:
    return ChangeService(repository, tickets, writer, settings)
