"""Similar-incident feedback: Postgres implementation and protocol."""

import uuid
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import SimilarIncidentFeedback
from app.db.session import get_sessionmaker


class SimilarFeedbackRepository(Protocol):
    async def set(
        self,
        owner_id: str,
        ticket_id: str,
        suggested_ticket_id: str,
        useful: bool,
        score: float | None,
    ) -> None: ...

    async def verdicts(self, owner_id: str, ticket_id: str) -> dict[str, bool]:
        """Suggested ticket ID -> this user's verdict, for one ticket."""
        ...


class SqlSimilarFeedbackRepository:
    def __init__(self, database_url: str) -> None:
        self._sessions = get_sessionmaker(database_url)

    async def set(
        self,
        owner_id: str,
        ticket_id: str,
        suggested_ticket_id: str,
        useful: bool,
        score: float | None,
    ) -> None:
        now = datetime.now(UTC)
        statement = insert(SimilarIncidentFeedback).values(
            id=uuid.uuid4(),
            owner_id=owner_id,
            ticket_id=ticket_id,
            suggested_ticket_id=suggested_ticket_id,
            useful=useful,
            score=score,
            created_at=now,
            updated_at=now,
        )
        async with self._sessions() as session, session.begin():
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["owner_id", "ticket_id", "suggested_ticket_id"],
                    set_={"useful": useful, "score": score, "updated_at": now},
                )
            )

    async def verdicts(self, owner_id: str, ticket_id: str) -> dict[str, bool]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(SimilarIncidentFeedback).where(
                    SimilarIncidentFeedback.owner_id == owner_id,
                    SimilarIncidentFeedback.ticket_id == ticket_id,
                )
            )
            return {row.suggested_ticket_id: row.useful for row in rows}


class MemorySimilarFeedbackRepository:
    """In-memory repository for tests."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], tuple[bool, float | None]] = {}

    async def set(
        self,
        owner_id: str,
        ticket_id: str,
        suggested_ticket_id: str,
        useful: bool,
        score: float | None,
    ) -> None:
        self.rows[(owner_id, ticket_id, suggested_ticket_id)] = (useful, score)

    async def verdicts(self, owner_id: str, ticket_id: str) -> dict[str, bool]:
        return {
            suggested: useful
            for (owner, ticket, suggested), (useful, _) in self.rows.items()
            if owner == owner_id and ticket == ticket_id
        }
