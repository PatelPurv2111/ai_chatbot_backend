"""Read-only ticket provider interface.

Adapters (development fixtures now, Freshservice later) implement this protocol.
Providers only read; tenant access is enforced by ``TicketService``, never here.
"""

from collections.abc import Sequence
from typing import Protocol

from app.schemas.tickets import Ticket, TicketComment, TicketFilters


class TicketProviderError(Exception):
    """The ticket platform failed or timed out. The message is never shown to users."""


class TicketProvider(Protocol):
    async def search(
        self, filters: TicketFilters, customer_ids: frozenset[str]
    ) -> Sequence[Ticket]:
        """Return tickets matching ``filters`` for the given customers."""
        ...

    async def get(self, ticket_id: str) -> Ticket | None: ...

    async def comments(self, ticket_id: str) -> Sequence[TicketComment]: ...
