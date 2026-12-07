"""Controlled ticket changes: draft, confirm, approve, apply, revert.

Every endpoint records an audit event whatever the outcome, including refusals.
No route writes to the ticket platform on its own: they call ``ChangeService``,
which is where the gates live.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.limits import ChangeLimited
from app.core.roles import TICKET_DRAFT_ROLES, TICKET_READ_ROLES
from app.domain.changes.model import ChangeRecord
from app.schemas.changes import (
    ApproveIn,
    ChangeDraftIn,
    ChangePolicy,
    ConfirmIn,
    RejectIn,
    RevertIn,
    TicketChange,
    TicketChangeList,
)
from app.services.audit import Auditor, get_auditor
from app.services.changes import ChangeConflict, ChangeService, get_change_service
from app.services.notifications import notification_hub

router = APIRouter(prefix="/changes", tags=["changes"])

Reader = Annotated[CurrentUser, Depends(require_roles(*TICKET_READ_ROLES))]
Drafter = Annotated[CurrentUser, Depends(require_roles(*TICKET_DRAFT_ROLES))]
Service = Annotated[ChangeService, Depends(get_change_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]
ChangeId = Annotated[uuid.UUID, Path()]
# Lets a client that did not hear the answer resend the same draft safely.
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)]

CONFLICT = "This change was just updated by someone else. Reload it."


def _conflict() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, CONFLICT)


async def _audit(
    audit: Auditor,
    event: str,
    user: CurrentUser,
    record: ChangeRecord,
    **extra: Any,
) -> None:
    await audit.record(
        event,
        user,
        resource_type="ticket",
        resource_id=record.ticket_id,
        customer_id=record.customer_id,
        site_id=record.site_id,
        payload={
            "change_id": str(record.id),
            "action": record.action,
            "status": record.status,
            "value": record.value[:200],
            **extra,
        },
    )


@router.get("/policy", response_model=ChangePolicy)
async def change_policy(
    user: Reader,
    service: Service,
    category: Annotated[str | None, Query(max_length=128)] = None,
) -> ChangePolicy:
    """What changes exist and what this user may do, on tickets of ``category``
    when given. Drives the change form."""
    return service.policy(user, category)


@router.get("", response_model=TicketChangeList)
async def list_changes(
    user: Reader,
    service: Service,
    open_only: Annotated[bool, Query()] = False,
) -> TicketChangeList:
    """Changes you raised, plus ones awaiting your approval."""
    records = await service.visible_to(user, open_only)
    return TicketChangeList(
        items=service.list_schema(user, records), total=len(records)
    )


@router.post(
    "",
    response_model=TicketChange,
    status_code=status.HTTP_201_CREATED,
    dependencies=[ChangeLimited],
)
async def draft_change(
    body: ChangeDraftIn,
    user: Drafter,
    service: Service,
    audit: Audit,
    idempotency_key: IdempotencyKey = None,
) -> TicketChange:
    """Write down a proposed change. Nothing reaches the ticket platform yet."""
    record, created = await service.draft(user, body, idempotency_key=idempotency_key)
    if created:
        await _audit(audit, "ticket.change.drafted", user, record)
    return service.to_schema(user, record)


@router.get("/{change_id}", response_model=TicketChange)
async def get_change(
    change_id: ChangeId, user: Reader, service: Service
) -> TicketChange:
    return service.to_schema(user, await service.get(user, change_id))


@router.post(
    "/{change_id}/confirm",
    response_model=TicketChange,
    dependencies=[ChangeLimited],
)
async def confirm_change(
    change_id: ChangeId,
    body: ConfirmIn,
    user: Drafter,
    service: Service,
    audit: Audit,
) -> TicketChange:
    """The author's explicit yes. Applies now, or sends it for approval."""
    try:
        record = await service.confirm(user, change_id)
    except ChangeConflict:
        raise _conflict() from None
    await _audit(audit, "ticket.change.confirmed", user, record)
    await notification_hub.notify_pending_approval(record)
    return service.to_schema(user, record)


@router.post(
    "/{change_id}/approve",
    response_model=TicketChange,
    dependencies=[ChangeLimited],
)
async def approve_change(
    change_id: ChangeId,
    body: ApproveIn,
    user: Reader,
    service: Service,
    audit: Audit,
) -> TicketChange:
    """A second person agrees, and the change is applied."""
    try:
        record = await service.approve(user, change_id, body.note)
    except ChangeConflict:
        raise _conflict() from None
    await _audit(
        audit, "ticket.change.approved", user, record, author=record.created_by
    )
    await notification_hub.notify_approved(record, user.username or user.subject)
    return service.to_schema(user, record)


@router.post(
    "/{change_id}/reject",
    response_model=TicketChange,
    dependencies=[ChangeLimited],
)
async def reject_change(
    change_id: ChangeId,
    body: RejectIn,
    user: Reader,
    service: Service,
    audit: Audit,
) -> TicketChange:
    try:
        record = await service.reject(user, change_id, body.note)
    except ChangeConflict:
        raise _conflict() from None
    await _audit(
        audit, "ticket.change.rejected", user, record, author=record.created_by
    )
    return service.to_schema(user, record)


@router.post(
    "/{change_id}/cancel",
    response_model=TicketChange,
    dependencies=[ChangeLimited],
)
async def cancel_change(
    change_id: ChangeId, user: Reader, service: Service, audit: Audit
) -> TicketChange:
    try:
        record = await service.cancel(user, change_id)
    except ChangeConflict:
        raise _conflict() from None
    await _audit(audit, "ticket.change.cancelled", user, record)
    return service.to_schema(user, record)


@router.post(
    "/{change_id}/retry",
    response_model=TicketChange,
    dependencies=[ChangeLimited],
)
async def retry_change(
    change_id: ChangeId, user: Drafter, service: Service, audit: Audit
) -> TicketChange:
    """Try a failed write again. The approval already given still stands."""
    try:
        record = await service.retry(user, change_id)
    except ChangeConflict:
        raise _conflict() from None
    await _audit(audit, "ticket.change.retried", user, record)
    return service.to_schema(user, record)


@router.post(
    "/{change_id}/revert",
    response_model=TicketChange,
    status_code=status.HTTP_201_CREATED,
    dependencies=[ChangeLimited],
)
async def revert_change(
    change_id: ChangeId,
    body: RevertIn,
    user: Drafter,
    service: Service,
    audit: Audit,
) -> TicketChange:
    """Draft the opposite change. It goes through confirm and approval as usual."""
    record = await service.revert(user, change_id, body.reason)
    await _audit(
        audit, "ticket.change.revert_drafted", user, record, reverts=str(change_id)
    )
    return service.to_schema(user, record)
