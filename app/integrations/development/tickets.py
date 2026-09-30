"""Development ticket provider pending approved provider access.

Reads come from the fixtures below. Writes (Phase 11) are kept in memory in
``_EDITS`` and ``_ADDED_COMMENTS`` so approved changes are visible immediately;
they are lost on restart, which is fine for development data.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from app.domain.tickets.provider import TicketChangedElsewhere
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
    # Resolved past incidents: history for similar-incident suggestions.
    Ticket(
        id="INC-0987",
        subject="Uplink UPL-N1 down, north site traffic on LTE backup",
        status="Resolved",
        priority="High",
        customer_id="customer-alpha",
        site_id="alpha-north",
        category="Network",
        updated_at=_at("2026-08-14T10:20:00Z"),
        requester="Operations",
        summary=(
            "Alarm LNK-DOWN-17 on NSW-CORE-01 and latency above 150 ms. CRC errors "
            "rising every minute; the faulty SFP on the fibre uplink was replaced and "
            "latency returned below 80 ms."
        ),
    ),
    Ticket(
        id="INC-0951",
        subject="Slow file shares and dropped video calls at north site",
        status="Resolved",
        priority="Medium",
        customer_id="customer-alpha",
        site_id="alpha-north",
        category="Network",
        updated_at=_at("2026-07-02T14:05:00Z"),
        requester="Operations",
        summary=(
            "Network latency spikes during office hours. Uplink utilisation above 90 "
            "percent; NetFlow showed a backup job as top talker, which was moved to "
            "the night window."
        ),
    ),
    Ticket(
        id="INC-0921",
        subject="Weak Wi-Fi at the warehouse loading bay",
        status="Resolved",
        priority="Low",
        customer_id="customer-alpha",
        site_id="alpha-north",
        category="Network",
        updated_at=_at("2026-06-11T09:30:00Z"),
        requester="Facilities",
        summary=(
            "Scanners losing wireless coverage near the loading bays. Radar (DFS) "
            "events kept moving the access point; it was set to a non-DFS channel."
        ),
    ),
    Ticket(
        id="INC-0968",
        subject="VPN error VPN-809 for a remote engineer",
        status="Resolved",
        priority="Medium",
        customer_id="customer-alpha",
        site_id="alpha-west",
        category="Access",
        updated_at=_at("2026-08-02T18:45:00Z"),
        requester="Milind",
        summary=(
            "SecureTunnel VPN client could not reach the gateway from a hotel. UDP "
            "port 4500 was blocked by the hotel network; connecting through a mobile "
            "hotspot worked."
        ),
    ),
    Ticket(
        id="INC-0942",
        subject="VPN access request for a new contractor",
        status="Resolved",
        priority="Low",
        customer_id="customer-alpha",
        site_id="alpha-west",
        category="Access",
        updated_at=_at("2026-07-21T11:00:00Z"),
        requester="Aastha",
        summary=(
            "Manager approval received and the laptop passed the device compliance "
            "check (disk encryption, antivirus); the VPN access account was enabled."
        ),
    ),
    Ticket(
        id="INC-0975",
        subject="Brute-force alert AUTH-BRUTE-01 on a service account",
        status="Resolved",
        priority="Critical",
        customer_id="customer-bravo",
        site_id="bravo-central",
        category="Security",
        updated_at=_at("2026-08-09T03:15:00Z"),
        requester="SOC",
        summary=(
            "SIEM alert: suspicious authentication pattern with 20+ failed sign-ins "
            "in 5 minutes. No attempt succeeded; the source IP was blocked at the edge "
            "and the account password was rotated."
        ),
    ),
    Ticket(
        id="INC-0933",
        subject="Impossible travel alert for a finance user",
        status="Resolved",
        priority="High",
        customer_id="customer-bravo",
        site_id="bravo-central",
        category="Security",
        updated_at=_at("2026-07-15T07:40:00Z"),
        requester="SOC",
        summary=(
            "SIEM rule GEO-TRAVEL-02 fired for sign-ins from two countries. The user "
            "was travelling and on the corporate VPN; confirmed legitimate and closed."
        ),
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


# Applied changes, by ticket ID: {"status": ..., "priority": ...}.
_EDITS: dict[str, dict[str, str]] = {}
_ADDED_COMMENTS: dict[str, list[TicketComment]] = {}


def reset_edits() -> None:
    """Drop every applied change. Used by tests and by a development restart."""
    _EDITS.clear()
    _ADDED_COMMENTS.clear()


def _current(ticket: Ticket) -> Ticket:
    edits = _EDITS.get(ticket.id)
    return ticket.model_copy(update=edits) if edits else ticket


class DevelopmentTicketProvider:
    async def search(
        self, filters: TicketFilters, customer_ids: frozenset[str]
    ) -> Sequence[Ticket]:
        needle = filters.query.casefold() if filters.query else ""
        return [
            ticket
            for ticket in (_current(ticket) for ticket in TICKETS)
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
        found = next((t for t in TICKETS if t.id == ticket_id), None)
        return _current(found) if found else None

    async def comments(self, ticket_id: str) -> Sequence[TicketComment]:
        return (*COMMENTS.get(ticket_id, ()), *_ADDED_COMMENTS.get(ticket_id, ()))

    async def all(self) -> Sequence[Ticket]:
        return [_current(ticket) for ticket in TICKETS]

    # --- Writes (Phase 11) ---------------------------------------------------------

    async def add_comment(self, ticket_id: str, author: str, body: str) -> None:
        if await self.get(ticket_id) is None:
            raise TicketChangedElsewhere(ticket_id)
        _ADDED_COMMENTS.setdefault(ticket_id, []).append(
            TicketComment(author=author, body=body, created_at=datetime.now(UTC))
        )

    async def _set(self, ticket_id: str, field: str, value: str, expected: str) -> None:
        ticket = await self.get(ticket_id)
        if ticket is None:
            raise TicketChangedElsewhere(ticket_id)
        if getattr(ticket, field) != expected:
            # Someone else changed it after the draft was written: never overwrite.
            raise TicketChangedElsewhere(
                f"{ticket_id} {field} is {getattr(ticket, field)!r}, not {expected!r}"
            )
        _EDITS.setdefault(ticket_id, {})[field] = value
        _EDITS[ticket_id]["updated_at"] = datetime.now(UTC)  # type: ignore[assignment]

    async def set_status(self, ticket_id: str, value: str, expected: str) -> None:
        await self._set(ticket_id, "status", value, expected)

    async def set_priority(self, ticket_id: str, value: str, expected: str) -> None:
        await self._set(ticket_id, "priority", value, expected)
