"""Ticket change requests: Postgres implementation, protocol and a test double.

Every state move goes through ``transition``, which updates the row only while it
is still in the expected state. Two callers racing to apply the same change means
one of them updates nothing and is told so, which is what makes applying safe.
"""

import uuid
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import or_, select, update

from app.db.models import TicketChangeRequest
from app.db.session import get_sessionmaker
from app.domain.changes.model import ChangeRecord, ChangeStatus

_COLUMNS = tuple(ChangeRecord.__slots__)


def _to_record(row: TicketChangeRequest) -> ChangeRecord:
    return ChangeRecord(**{name: getattr(row, name) for name in _COLUMNS})


class ChangeRepository(Protocol):
    async def create(self, record: ChangeRecord) -> ChangeRecord: ...

    async def get(self, change_id: uuid.UUID) -> ChangeRecord | None: ...

    async def by_idempotency_key(
        self, created_by: str, key: str
    ) -> ChangeRecord | None: ...

    async def for_ticket(self, ticket_id: str) -> Sequence[ChangeRecord]:
        """Every change on one ticket, newest first."""
        ...

    async def visible_to(
        self, actor_id: str, customer_ids: frozenset[str], only_open: bool
    ) -> Sequence[ChangeRecord]:
        """Changes the actor raised, plus open ones in their customers to approve."""
        ...

    async def transition(
        self,
        change_id: uuid.UUID,
        expected: frozenset[str],
        status: ChangeStatus,
        **fields: Any,
    ) -> ChangeRecord | None:
        """Move the change to ``status`` only while it is in one of ``expected``.

        Returns the updated record, or ``None`` if the change had moved on.
        """
        ...


class SqlChangeRepository:
    def __init__(self, database_url: str) -> None:
        self._sessions = get_sessionmaker(database_url)

    async def create(self, record: ChangeRecord) -> ChangeRecord:
        async with self._sessions() as session, session.begin():
            session.add(TicketChangeRequest(**asdict(record)))
        return record

    async def get(self, change_id: uuid.UUID) -> ChangeRecord | None:
        async with self._sessions() as session:
            row = await session.get(TicketChangeRequest, change_id)
            return _to_record(row) if row else None

    async def by_idempotency_key(
        self, created_by: str, key: str
    ) -> ChangeRecord | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(TicketChangeRequest).where(
                    TicketChangeRequest.created_by == created_by,
                    TicketChangeRequest.idempotency_key == key,
                )
            )
            return _to_record(row) if row else None

    async def for_ticket(self, ticket_id: str) -> Sequence[ChangeRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(TicketChangeRequest)
                .where(TicketChangeRequest.ticket_id == ticket_id)
                .order_by(TicketChangeRequest.created_at.desc())
            )
            return [_to_record(row) for row in rows]

    async def visible_to(
        self, actor_id: str, customer_ids: frozenset[str], only_open: bool
    ) -> Sequence[ChangeRecord]:
        open_in_my_customers = TicketChangeRequest.customer_id.in_(customer_ids) & (
            TicketChangeRequest.status == "pending_approval"
        )
        query = select(TicketChangeRequest).where(
            or_(TicketChangeRequest.created_by == actor_id, open_in_my_customers)
        )
        if only_open:
            query = query.where(
                TicketChangeRequest.status.in_(("draft", "pending_approval"))
            )
        async with self._sessions() as session:
            rows = await session.scalars(
                query.order_by(TicketChangeRequest.created_at.desc()).limit(100)
            )
            return [_to_record(row) for row in rows]

    async def transition(
        self,
        change_id: uuid.UUID,
        expected: frozenset[str],
        status: ChangeStatus,
        **fields: Any,
    ) -> ChangeRecord | None:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                update(TicketChangeRequest)
                .where(
                    TicketChangeRequest.id == change_id,
                    TicketChangeRequest.status.in_(expected),
                )
                .values(status=status, updated_at=datetime.now(UTC), **fields)
                .returning(TicketChangeRequest)
            )
            return _to_record(row) if row else None


class MemoryChangeRepository:
    """In-memory repository for tests."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ChangeRecord] = {}

    async def create(self, record: ChangeRecord) -> ChangeRecord:
        self.rows[record.id] = record
        return record

    async def get(self, change_id: uuid.UUID) -> ChangeRecord | None:
        return self.rows.get(change_id)

    async def by_idempotency_key(
        self, created_by: str, key: str
    ) -> ChangeRecord | None:
        return next(
            (
                row
                for row in self.rows.values()
                if row.created_by == created_by and row.idempotency_key == key
            ),
            None,
        )

    async def for_ticket(self, ticket_id: str) -> Sequence[ChangeRecord]:
        return sorted(
            (row for row in self.rows.values() if row.ticket_id == ticket_id),
            key=lambda row: row.created_at,
            reverse=True,
        )

    async def visible_to(
        self, actor_id: str, customer_ids: frozenset[str], only_open: bool
    ) -> Sequence[ChangeRecord]:
        found = [
            row
            for row in self.rows.values()
            if (
                row.created_by == actor_id
                or (
                    row.customer_id in customer_ids and row.status == "pending_approval"
                )
            )
            and (not only_open or row.status in ("draft", "pending_approval"))
        ]
        return sorted(found, key=lambda row: row.created_at, reverse=True)

    async def transition(
        self,
        change_id: uuid.UUID,
        expected: frozenset[str],
        status: ChangeStatus,
        **fields: Any,
    ) -> ChangeRecord | None:
        row = self.rows.get(change_id)
        if row is None or row.status not in expected:
            return None
        updated = replace(row, status=status, updated_at=datetime.now(UTC), **fields)
        self.rows[change_id] = updated
        return updated
