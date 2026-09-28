"""Read-only development ticket provider pending approved provider access."""

from collections.abc import Sequence
from datetime import datetime

from app.schemas.tickets import Ticket, TicketComment, TicketFilters


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


TICKETS: tuple[Ticket, ...] = (
    Ticket(
        id="INC-1042",
        subject="Network latency at north site",
        status="Open",
        priority="High",
        customer_id="customer-alpha",
        site_id="alpha-north",
        category="Network",
        updated_at=_at("2026-09-26T08:30:00Z"),
        requester="Operations",
        summary="Intermittent latency reported by users.",
    ),
    Ticket(
        id="INC-1038",
        subject="VPN access request",
        status="In progress",
        priority="Medium",
        customer_id="customer-alpha",
        site_id="alpha-west",
        category="Access",
        updated_at=_at("2026-09-25T12:15:00Z"),
        requester="Aastha",
        summary="Reviewing access request and device compliance.",
    ),
    Ticket(
        id="INC-1035",
        subject="SIEM alert review",
        status="Open",
        priority="Critical",
        customer_id="customer-bravo",
        site_id="bravo-central",
        category="Security",
        updated_at=_at("2026-09-26T06:05:00Z"),
        requester="SOC",
        summary="Suspicious authentication pattern requires review.",
    ),
    Ticket(
        id="INC-1029",
        subject="Wireless coverage check",
        status="Resolved",
        priority="Low",
        customer_id="customer-alpha",
        site_id="alpha-north",
        category="Network",
        updated_at=_at("2026-09-24T15:40:00Z"),
        requester="Facilities",
        summary="Coverage survey completed.",
    ),
)

COMMENTS: dict[str, tuple[TicketComment, ...]] = {
    "INC-1042": (
        TicketComment(
            author="Kuldeep",
            body="NOC is reviewing the affected uplink.",
            created_at=_at("2026-09-26T08:42:00Z"),
        ),
    ),
    "INC-1035": (
        TicketComment(
            author="Rohan",
            body="Initial indicators have been triaged.",
            created_at=_at("2026-09-26T06:20:00Z"),
        ),
        TicketComment(
            author="Tanmay",
            body="Continue monitoring while investigation proceeds.",
            created_at=_at("2026-09-26T07:10:00Z"),
        ),
    ),
}


class DevelopmentTicketProvider:
    async def search(
        self, filters: TicketFilters, customer_ids: frozenset[str]
    ) -> Sequence[Ticket]:
        needle = filters.query.casefold() if filters.query else ""
        return [
            ticket
            for ticket in TICKETS
            if ticket.customer_id in customer_ids
            and needle in f"{ticket.id} {ticket.subject} {ticket.category}".casefold()
            and (
                filters.status is None
                or ticket.status.casefold() == filters.status.casefold()
            )
            and (
                filters.priority is None
                or ticket.priority.casefold() == filters.priority.casefold()
            )
        ]

    async def get(self, ticket_id: str) -> Ticket | None:
        return next((ticket for ticket in TICKETS if ticket.id == ticket_id), None)

    async def comments(self, ticket_id: str) -> Sequence[TicketComment]:
        return COMMENTS.get(ticket_id, ())
