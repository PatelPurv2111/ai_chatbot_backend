"""Tenant-scoped, read-only ticket access on top of a ``TicketProvider``."""

from collections import Counter

from fastapi import Depends, HTTPException, status

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.core.roles import READ, ticket_access
from app.domain.tickets.provider import TicketProvider
from app.integrations.development.tickets import DevelopmentTicketProvider
from app.schemas.tickets import Ticket, TicketComment, TicketFilters, TicketPage


class TicketNotAccessible(Exception):
    """The ticket does not exist or the user may not see it (deliberately merged)."""


def can_access(user: CurrentUser, ticket: Ticket) -> bool:
    return (
        ticket.customer_id in user.customer_ids
        and ticket.site_id in user.site_ids
        and ticket_access(user.roles, ticket.category) >= READ
    )


class TicketService:
    def __init__(self, provider: TicketProvider) -> None:
        self._provider = provider

    async def search(
        self,
        user: CurrentUser,
        filters: TicketFilters,
        page: int,
        page_size: int,
        *,
        sort_by_id: bool = False,
    ) -> TicketPage:
        candidates = await self._provider.search(filters, user.customer_ids)
        # Re-check every result: the provider's customer filter is not trusted alone.
        allowed = [ticket for ticket in candidates if can_access(user, ticket)]
        if page < 1 or page_size < 1 or page_size > 100:
            raise ValueError("Invalid ticket pagination")
        if sort_by_id:
            allowed.sort(key=lambda ticket: ticket.id)
        start = (page - 1) * page_size
        return TicketPage(
            items=allowed[start : start + page_size],
            total=len(allowed),
            page=page,
            page_size=page_size,
            status_counts=dict(Counter(ticket.status for ticket in allowed)),
        )

    async def get(self, user: CurrentUser, ticket_id: str) -> Ticket:
        ticket = await self._provider.get(ticket_id)
        if ticket is None or not can_access(user, ticket):
            raise TicketNotAccessible(ticket_id)
        return ticket

    async def comments(self, user: CurrentUser, ticket_id: str) -> list[TicketComment]:
        await self.get(user, ticket_id)
        return list(await self._provider.comments(ticket_id))


def get_ticket_provider(settings: Settings = Depends(get_settings)) -> TicketProvider:
    if settings.ticket_provider == "development":
        if not settings.is_development:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Development ticket data is disabled outside development",
            )
        return DevelopmentTicketProvider()
    raise HTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE, "Ticket provider is not configured"
    )


def get_ticket_service(
    provider: TicketProvider = Depends(get_ticket_provider),
) -> TicketService:
    return TicketService(provider)
