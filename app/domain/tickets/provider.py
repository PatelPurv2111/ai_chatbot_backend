"""Ticket provider interfaces.

Adapters (development fixtures now, Freshservice later) implement these protocols.
Tenant access is enforced by ``TicketService``, never here; a writer is reached
only through an approved, confirmed change request (Phase 11).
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

    async def all(self) -> Sequence[Ticket]:
        """Every ticket, for building the similar-incidents index. Never exposed
        to users directly: results are always re-checked per user."""
        ...


class TicketWriter(Protocol):
    """The write half of a provider. Optional: a read-only adapter omits it.

    Every method takes the value the change was drafted against and must refuse,
    with ``TicketChangedElsewhere``, if the ticket has moved on since.
    """

    async def add_comment(self, ticket_id: str, author: str, body: str) -> None: ...

    async def set_status(self, ticket_id: str, value: str, expected: str) -> None: ...

    async def set_priority(self, ticket_id: str, value: str, expected: str) -> None: ...


class TicketChangedElsewhere(Exception):
    """The ticket moved on since the change was drafted; it was not written."""
