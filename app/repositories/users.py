"""User accounts: Postgres implementation, protocol and a test double."""

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import delete as sa_delete, select, update
from sqlalchemy.exc import IntegrityError

from app.db.models import UserAccount
from app.db.session import get_sessionmaker
from app.domain.users.model import UserRecord

_COLUMNS = tuple(UserRecord.__slots__)


class EmailTaken(Exception):
    """Another account already uses this email address."""


def _to_record(row: UserAccount) -> UserRecord:
    values = {name: getattr(row, name) for name in _COLUMNS}
    values["customer_ids"] = tuple(row.customer_ids)
    values["site_ids"] = tuple(row.site_ids)
    return UserRecord(**values)


class UserRepository(Protocol):
    async def get(self, user_id: uuid.UUID) -> UserRecord | None: ...

    async def by_email(self, email: str) -> UserRecord | None:
        """``email`` must already be lower-cased."""
        ...

    async def list(self) -> Sequence[UserRecord]:
        """Every account, by display name."""
        ...

    async def create(self, record: UserRecord) -> UserRecord:
        """Raises ``EmailTaken`` if the email is in use."""
        ...

    async def update(self, user_id: uuid.UUID, **fields: Any) -> UserRecord | None:
        """Raises ``EmailTaken`` if the new email is in use."""
        ...


class SqlUserRepository:
    def __init__(self, database_url: str) -> None:
        self._sessions = get_sessionmaker(database_url)

    async def get(self, user_id: uuid.UUID) -> UserRecord | None:
        async with self._sessions() as session:
            row = await session.get(UserAccount, user_id)
            return _to_record(row) if row else None

    async def by_email(self, email: str) -> UserRecord | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(UserAccount).where(UserAccount.email == email)
            )
            return _to_record(row) if row else None

    async def list(self) -> Sequence[UserRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(UserAccount).order_by(UserAccount.display_name)
            )
            return [_to_record(row) for row in rows]

    async def create(self, record: UserRecord) -> UserRecord:
        values = {name: getattr(record, name) for name in _COLUMNS}
        values["customer_ids"] = list(record.customer_ids)
        values["site_ids"] = list(record.site_ids)
        try:
            async with self._sessions() as session, session.begin():
                session.add(UserAccount(**values))
        except IntegrityError as exc:
            raise EmailTaken(record.email) from exc
        return record

    async def update(self, user_id: uuid.UUID, **fields: Any) -> UserRecord | None:
        for name in ("customer_ids", "site_ids"):
            if name in fields:
                fields[name] = list(fields[name])
        try:
            async with self._sessions() as session, session.begin():
                row = await session.scalar(
                    update(UserAccount)
                    .where(UserAccount.id == user_id)
                    .values(updated_at=datetime.now(UTC), **fields)
                    .returning(UserAccount)
                )
                return _to_record(row) if row else None
        except IntegrityError as exc:
            raise EmailTaken(str(fields.get("email"))) from exc

    async def delete(self, user_id: uuid.UUID) -> UserRecord | None:
        try:
            async with self._sessions() as session, session.begin():
                row = await session.scalar(
                    sa_delete(UserAccount)
                    .where(UserAccount.id == user_id)
                    .returning(UserAccount)
                )
                return _to_record(row) if row else None
        except IntegrityError as exc:
            raise ValueError("User has existing references") from exc


class MemoryUserRepository:
    """In-memory repository for tests."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, UserRecord] = {}

    async def get(self, user_id: uuid.UUID) -> UserRecord | None:
        return self.rows.get(user_id)

    async def by_email(self, email: str) -> UserRecord | None:
        return next((row for row in self.rows.values() if row.email == email), None)

    async def list(self) -> Sequence[UserRecord]:
        return sorted(self.rows.values(), key=lambda row: row.display_name)

    async def create(self, record: UserRecord) -> UserRecord:
        if await self.by_email(record.email) is not None:
            raise EmailTaken(record.email)
        self.rows[record.id] = record
        return record

    async def update(self, user_id: uuid.UUID, **fields: Any) -> UserRecord | None:
        row = self.rows.get(user_id)
        if row is None:
            return None
        email = fields.get("email")
        if email is not None and email != row.email and await self.by_email(email):
            raise EmailTaken(email)
        for name in ("customer_ids", "site_ids"):
            if name in fields:
                fields[name] = tuple(fields[name])
        updated = replace(row, updated_at=datetime.now(UTC), **fields)
        self.rows[user_id] = updated
        return updated

    async def delete(self, user_id: uuid.UUID) -> UserRecord | None:
        return self.rows.pop(user_id, None)
