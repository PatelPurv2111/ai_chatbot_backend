"""Knowledge document versions: Postgres implementation and protocol."""

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select, update

from app.db.models import KnowledgeDocument
from app.db.session import get_sessionmaker

PROCESSING = "processing"
READY = "ready"
FAILED = "failed"
SUPERSEDED = "superseded"
RETIRED = "retired"
HIDDEN_STATUSES = (SUPERSEDED, RETIRED)


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: uuid.UUID
    document_key: str
    version: int
    title: str
    file_name: str
    sha256: str
    fingerprint: str
    customer_id: str
    site_id: str
    classification: str
    owner: str | None
    status: str
    error: str | None
    page_count: int
    chunk_count: int
    is_active: bool
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class NewDocument:
    document_key: str
    title: str
    file_name: str
    sha256: str
    fingerprint: str
    customer_id: str
    site_id: str
    classification: str
    owner: str | None


class DocumentRepository(Protocol):
    async def active(self, document_key: str) -> DocumentRecord | None: ...
    async def active_keys(self) -> set[str]: ...
    async def create_version(self, document: NewDocument) -> DocumentRecord: ...
    async def mark_failed(self, document_id: uuid.UUID, error: str) -> None: ...
    async def activate(
        self, document_id: uuid.UUID, page_count: int, chunk_count: int
    ) -> None: ...
    async def retire(self, document_key: str) -> DocumentRecord | None: ...
    async def visible(self) -> list[DocumentRecord]: ...


def _record(row: KnowledgeDocument) -> DocumentRecord:
    return DocumentRecord(
        **{name: getattr(row, name) for name in DocumentRecord.__slots__}
    )


class SqlDocumentRepository:
    def __init__(self, database_url: str) -> None:
        self._sessions = get_sessionmaker(database_url)

    async def active(self, document_key: str) -> DocumentRecord | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.document_key == document_key,
                    KnowledgeDocument.is_active,
                )
            )
            return _record(row) if row else None

    async def active_keys(self) -> set[str]:
        async with self._sessions() as session:
            keys = await session.scalars(
                select(KnowledgeDocument.document_key).where(
                    KnowledgeDocument.is_active
                )
            )
            return set(keys)

    async def create_version(self, document: NewDocument) -> DocumentRecord:
        async with self._sessions() as session, session.begin():
            latest = await session.scalar(
                select(func.max(KnowledgeDocument.version)).where(
                    KnowledgeDocument.document_key == document.document_key
                )
            )
            row = KnowledgeDocument(
                **{name: getattr(document, name) for name in NewDocument.__slots__},
                version=(latest or 0) + 1,
                status=PROCESSING,
                page_count=0,
                chunk_count=0,
                is_active=False,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return _record(row)

    async def mark_failed(self, document_id: uuid.UUID, error: str) -> None:
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == document_id)
                .values(status=FAILED, error=error[:2000])
            )

    async def activate(
        self, document_id: uuid.UUID, page_count: int, chunk_count: int
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.get_one(KnowledgeDocument, document_id)
            # Deactivate first: the partial unique index allows one active version.
            await session.execute(
                update(KnowledgeDocument)
                .where(
                    KnowledgeDocument.document_key == row.document_key,
                    KnowledgeDocument.id != document_id,
                    KnowledgeDocument.status.not_in(HIDDEN_STATUSES),
                )
                .values(status=SUPERSEDED, is_active=False)
            )
            await session.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == document_id)
                .values(
                    status=READY,
                    error=None,
                    is_active=True,
                    page_count=page_count,
                    chunk_count=chunk_count,
                )
            )

    async def retire(self, document_key: str) -> DocumentRecord | None:
        async with self._sessions() as session, session.begin():
            rows = (
                await session.scalars(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.document_key == document_key,
                        KnowledgeDocument.status.not_in(HIDDEN_STATUSES),
                    )
                )
            ).all()
            active = next((row for row in rows if row.is_active), None)
            for row in rows:
                row.status = RETIRED
                row.is_active = False
            return _record(active) if active else None

    async def visible(self) -> list[DocumentRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(KnowledgeDocument)
                .where(KnowledgeDocument.status.not_in(HIDDEN_STATUSES))
                .order_by(KnowledgeDocument.title)
            )
            return [_record(row) for row in rows]


class MemoryDocumentRepository:
    """In-memory repository for tests and dry runs."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, DocumentRecord] = {}

    def _set(self, record: DocumentRecord, **changes: object) -> None:
        self.rows[record.id] = replace(record, updated_at=datetime.now(UTC), **changes)  # type: ignore[arg-type]

    async def active(self, document_key: str) -> DocumentRecord | None:
        return next(
            (
                r
                for r in self.rows.values()
                if r.document_key == document_key and r.is_active
            ),
            None,
        )

    async def active_keys(self) -> set[str]:
        return {r.document_key for r in self.rows.values() if r.is_active}

    async def create_version(self, document: NewDocument) -> DocumentRecord:
        latest = max(
            (
                r.version
                for r in self.rows.values()
                if r.document_key == document.document_key
            ),
            default=0,
        )
        record = DocumentRecord(
            id=uuid.uuid4(),
            **{name: getattr(document, name) for name in NewDocument.__slots__},
            version=latest + 1,
            status=PROCESSING,
            error=None,
            page_count=0,
            chunk_count=0,
            is_active=False,
            updated_at=datetime.now(UTC),
        )
        self.rows[record.id] = record
        return record

    async def mark_failed(self, document_id: uuid.UUID, error: str) -> None:
        self._set(self.rows[document_id], status=FAILED, error=error)

    async def activate(
        self, document_id: uuid.UUID, page_count: int, chunk_count: int
    ) -> None:
        target = self.rows[document_id]
        for record in list(self.rows.values()):
            if (
                record.document_key == target.document_key
                and record.id != document_id
                and record.status not in HIDDEN_STATUSES
            ):
                self._set(record, status=SUPERSEDED, is_active=False)
        self._set(
            target,
            status=READY,
            error=None,
            is_active=True,
            page_count=page_count,
            chunk_count=chunk_count,
        )

    async def retire(self, document_key: str) -> DocumentRecord | None:
        active = await self.active(document_key)
        for record in list(self.rows.values()):
            if (
                record.document_key == document_key
                and record.status not in HIDDEN_STATUSES
            ):
                self._set(record, status=RETIRED, is_active=False)
        return active

    async def visible(self) -> list[DocumentRecord]:
        return sorted(
            (r for r in self.rows.values() if r.status not in HIDDEN_STATUSES),
            key=lambda r: r.title,
        )
