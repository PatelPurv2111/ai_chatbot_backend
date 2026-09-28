from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.core.auth import require_roles
from app.core.authorization import CurrentUser
from app.core.roles import TICKET_READ_ROLES
from app.schemas.tickets import Ticket, TicketCommentList, TicketFilters, TicketPage
from app.services.audit import Auditor, get_auditor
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
