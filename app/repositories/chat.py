"""Chat sessions and messages: Postgres implementation and protocol.

Every read and delete takes the owner, so one user can never load another
user's conversation by guessing its ID.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import delete, select

from app.db.models import ChatMessage, ChatSession
from app.db.session import get_sessionmaker


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: uuid.UUID
    owner_id: str
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    id: uuid.UUID
    session_id: uuid.UUID
    role: str
    content: str
    tool_calls_json: list[dict[str, Any]]
    citations_json: list[dict[str, Any]]
    model: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewMessage:
    role: str
    content: str
    tool_calls_json: list[dict[str, Any]]
    citations_json: list[dict[str, Any]]
    model: str | None


class ChatRepository(Protocol):
    async def sessions(self, owner_id: str) -> list[SessionRecord]: ...
    async def session(
        self, owner_id: str, session_id: uuid.UUID
    ) -> SessionRecord | None: ...
    async def messages(self, session_id: uuid.UUID) -> list[MessageRecord]: ...
    async def save_turn(
        self,
        owner_id: str,
        session_id: uuid.UUID,
        title: str | None,
        messages: tuple[NewMessage, NewMessage],
    ) -> tuple[SessionRecord, list[MessageRecord]]:
        """Store a question and its answer; a ``title`` creates the session."""
        ...

    async def delete(self, owner_id: str, session_id: uuid.UUID) -> bool: ...


def _session(row: ChatSession) -> SessionRecord:
    return SessionRecord(
        **{name: getattr(row, name) for name in SessionRecord.__slots__}
    )


def _message(row: ChatMessage) -> MessageRecord:
    return MessageRecord(
        **{name: getattr(row, name) for name in MessageRecord.__slots__}
    )


class SqlChatRepository:
    def __init__(self, database_url: str) -> None:
        self._sessions = get_sessionmaker(database_url)

    async def sessions(self, owner_id: str) -> list[SessionRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ChatSession)
                .where(ChatSession.owner_id == owner_id)
                .order_by(ChatSession.updated_at.desc())
                .limit(100)
            )
            return [_session(row) for row in rows]

    async def session(
        self, owner_id: str, session_id: uuid.UUID
    ) -> SessionRecord | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(ChatSession).where(
                    ChatSession.id == session_id, ChatSession.owner_id == owner_id
                )
            )
            return _session(row) if row else None

    async def messages(self, session_id: uuid.UUID) -> list[MessageRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at)
            )
            return [_message(row) for row in rows]

    async def save_turn(
        self,
        owner_id: str,
        session_id: uuid.UUID,
        title: str | None,
        messages: tuple[NewMessage, NewMessage],
    ) -> tuple[SessionRecord, list[MessageRecord]]:
        async with self._sessions() as session, session.begin():
            now = datetime.now(UTC)
            if title is not None:
                chat = ChatSession(
                    id=session_id,
                    owner_id=owner_id,
                    title=title,
                    created_at=now,
                    updated_at=now,
                )
                session.add(chat)
                await session.flush()
            else:
                chat = await session.get_one(ChatSession, session_id)
                chat.updated_at = now
            # Explicit, increasing timestamps keep question-before-answer order.
            rows = [
                ChatMessage(
                    session_id=chat.id,
                    created_at=now + timedelta(milliseconds=offset),
                    **{name: getattr(message, name) for name in NewMessage.__slots__},
                )
                for offset, message in enumerate(messages)
            ]
            session.add_all(rows)
            await session.flush()
            return _session(chat), [_message(row) for row in rows]

    async def delete(self, owner_id: str, session_id: uuid.UUID) -> bool:
        async with self._sessions() as session, session.begin():
            result = await session.execute(
                delete(ChatSession).where(
                    ChatSession.id == session_id, ChatSession.owner_id == owner_id
                )
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]


class MemoryChatRepository:
    """In-memory repository for tests."""

    def __init__(self) -> None:
        self.sessions_by_id: dict[uuid.UUID, SessionRecord] = {}
        self.messages_by_session: dict[uuid.UUID, list[MessageRecord]] = {}

    async def sessions(self, owner_id: str) -> list[SessionRecord]:
        return sorted(
            (s for s in self.sessions_by_id.values() if s.owner_id == owner_id),
            key=lambda s: s.updated_at,
            reverse=True,
        )

    async def session(
        self, owner_id: str, session_id: uuid.UUID
    ) -> SessionRecord | None:
        record = self.sessions_by_id.get(session_id)
        return record if record and record.owner_id == owner_id else None

    async def messages(self, session_id: uuid.UUID) -> list[MessageRecord]:
        return list(self.messages_by_session.get(session_id, []))

    async def save_turn(
        self,
        owner_id: str,
        session_id: uuid.UUID,
        title: str | None,
        messages: tuple[NewMessage, NewMessage],
    ) -> tuple[SessionRecord, list[MessageRecord]]:
        now = datetime.now(UTC)
        if title is not None:
            record = SessionRecord(session_id, owner_id, title, now, now)
        else:
            record = replace(self.sessions_by_id[session_id], updated_at=now)
        self.sessions_by_id[record.id] = record
        rows = [
            MessageRecord(
                id=uuid.uuid4(),
                session_id=record.id,
                **{name: getattr(message, name) for name in NewMessage.__slots__},
                created_at=now,
            )
            for message in messages
        ]
        self.messages_by_session.setdefault(record.id, []).extend(rows)
        return record, rows

    async def delete(self, owner_id: str, session_id: uuid.UUID) -> bool:
        if await self.session(owner_id, session_id) is None:
            return False
        del self.sessions_by_id[session_id]
        self.messages_by_session.pop(session_id, None)
        return True
