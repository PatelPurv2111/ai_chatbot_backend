from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.metrics import SIMILAR_FEEDBACK
from app.core.roles import TICKET_READ_ROLES
from app.repositories.similar import SimilarFeedbackRepository
from app.schemas.changes import TicketChangeList
from app.schemas.tickets import (
    SimilarFeedbackIn,
    SimilarIncidentList,
    Ticket,
    TicketCommentList,
    TicketFilters,
    TicketPage,
)
from app.services.audit import Auditor, get_auditor
from app.services.changes import ChangeService, get_change_service
from app.services.similar import (
    SimilarIncidentService,
    get_similar_feedback_repository,
    get_similar_service,
)
from app.services.tickets import TicketNotAccessible, TicketService, get_ticket_service

router = APIRouter(prefix="/tickets", tags=["tickets"])

TicketReader = Annotated[CurrentUser, Depends(require_roles(*TICKET_READ_ROLES))]
Service = Annotated[TicketService, Depends(get_ticket_service)]
Audit = Annotated[Auditor, Depends(get_auditor)]
TicketId = Annotated[
    str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
]

NOT_FOUND = "Ticket not found"


async def _load_ticket(
    ticket_id: str, user: CurrentUser, service: TicketService, audit: Auditor
) -> Ticket:
    try:
        return await service.get(user, ticket_id)
    except TicketNotAccessible:
        await audit.record(
            "ticket.view",
            user,
            outcome="denied",
            resource_type="ticket",
            resource_id=ticket_id,
        )
        # Same response for "missing" and "not yours" so ticket IDs cannot be probed.
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None


@router.get("", response_model=TicketPage)
async def list_tickets(
    user: TicketReader,
    service: Service,
    audit: Audit,
    query: Annotated[str | None, Query(max_length=200)] = None,
    ticket_status: Annotated[str | None, Query(max_length=64)] = None,
    priority: Annotated[str | None, Query(max_length=64)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TicketPage:
    filters = TicketFilters(query=query, status=ticket_status, priority=priority)
    result = await service.search(user, filters, page, page_size)
    await audit.record(
        "ticket.search",
        user,
        resource_type="ticket",
        payload={
            "filters": filters.model_dump(exclude_none=True),
            "page": page,
            "page_size": page_size,
            "total": result.total,
            "returned_ids": [ticket.id for ticket in result.items],
        },
    )
    return result


@router.get("/{ticket_id}", response_model=Ticket)
async def ticket_detail(
    ticket_id: TicketId, user: TicketReader, service: Service, audit: Audit
) -> Ticket:
    ticket = await _load_ticket(ticket_id, user, service, audit)
    await audit.record(
        "ticket.view",
        user,
        resource_type="ticket",
        resource_id=ticket.id,
        customer_id=ticket.customer_id,
        site_id=ticket.site_id,
    )
    return ticket


@router.get("/{ticket_id}/comments", response_model=TicketCommentList)
async def ticket_comments(
    ticket_id: TicketId, user: TicketReader, service: Service, audit: Audit
) -> TicketCommentList:
    ticket = await _load_ticket(ticket_id, user, service, audit)
    comments = await service.comments(user, ticket.id)
    await audit.record(
        "ticket.comments.view",
        user,
        resource_type="ticket",
        resource_id=ticket.id,
        customer_id=ticket.customer_id,
        site_id=ticket.site_id,
        payload={"count": len(comments)},
    )
    return TicketCommentList(items=comments)


Changes = Annotated[ChangeService, Depends(get_change_service)]


@router.get("/{ticket_id}/changes", response_model=TicketChangeList)
async def ticket_changes(
    ticket_id: TicketId, user: TicketReader, changes: Changes
) -> TicketChangeList:
    """Every change requested on this ticket, newest first."""
    records = await changes.for_ticket(user, ticket_id)
    return TicketChangeList(
        items=changes.list_schema(user, records), total=len(records)
    )


Similar = Annotated[SimilarIncidentService, Depends(get_similar_service)]
Verdicts = Annotated[
    SimilarFeedbackRepository, Depends(get_similar_feedback_repository)
]


@router.get("/{ticket_id}/similar", response_model=SimilarIncidentList)
async def similar_incidents(
    ticket_id: TicketId,
    user: TicketReader,
    similar: Similar,
    verdicts: Verdicts,
    audit: Audit,
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> SimilarIncidentList:
    """Related tickets within the caller's customers and sites, with reasons."""
    try:
        result = await similar.similar(user, ticket_id, limit)
    except TicketNotAccessible:
        await audit.record(
            "ticket.similar",
            user,
            outcome="denied",
            resource_type="ticket",
            resource_id=ticket_id,
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None
    given = await verdicts.verdicts(user.subject, result.ticket_id)
    for item in result.items:
        item.useful = given.get(item.ticket.id)
    await audit.record(
        "ticket.similar",
        user,
        resource_type="ticket",
        resource_id=result.ticket_id,
        payload={
            "returned": [
                {"id": item.ticket.id, "score": item.score} for item in result.items
            ],
            "indexed": result.indexed,
        },
    )
    return result


@router.put(
    "/{ticket_id}/similar/{suggested_id}/feedback",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def rate_similar_incident(
    ticket_id: TicketId,
    suggested_id: TicketId,
    body: SimilarFeedbackIn,
    user: TicketReader,
    service: Service,
    verdicts: Verdicts,
    audit: Audit,
) -> Response:
    """Record whether a suggestion helped. Both tickets must be visible to you."""
    source = await _load_ticket(ticket_id, user, service, audit)
    suggested = await _load_ticket(suggested_id, user, service, audit)
    await verdicts.set(user.subject, source.id, suggested.id, body.useful, None)
    await audit.record(
        "ticket.similar.feedback",
        user,
        resource_type="ticket",
        resource_id=source.id,
        customer_id=source.customer_id,
        site_id=source.site_id,
        payload={"suggested": suggested.id, "useful": body.useful},
    )
    SIMILAR_FEEDBACK.inc(useful=str(body.useful).lower())
    return Response(status_code=status.HTTP_204_NO_CONTENT)
