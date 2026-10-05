"""Append-only audit trail.

Endpoints record events through ``Auditor``. If an event cannot be stored the
request fails with 503: access to protected data is never served unaudited.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError

from app.core.authorization import CurrentUser
from app.core.config import Settings, get_settings
from app.db.models import AuditEvent
from app.db.session import get_sessionmaker

logger = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class AuditRecord:
    event_type: str
    actor_id: str | None
    outcome: str
    resource_type: str | None = None
    resource_id: str | None = None
    customer_id: str | None = None
    site_id: str | None = None
    request_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


class AuditRecorder(Protocol):
    async def record(self, event: AuditRecord) -> None: ...


class DatabaseAuditRecorder:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    async def record(self, event: AuditRecord) -> None:
        async with get_sessionmaker(self._database_url)() as session:
            session.add(
                AuditEvent(
                    event_type=event.event_type,
                    actor_id=event.actor_id,
                    outcome=event.outcome,
                    resource_type=event.resource_type,
                    resource_id=event.resource_id,
                    customer_id=event.customer_id,
                    site_id=event.site_id,
                    request_id=event.request_id,
                    payload_json=event.payload,
                )
            )
            await session.commit()


def get_audit_recorder(settings: Settings = Depends(get_settings)) -> AuditRecorder:
    return DatabaseAuditRecorder(settings.database_url)


class Auditor:
    """Request-scoped audit helper that stamps each event with the request ID."""

    def __init__(self, recorder: AuditRecorder, request_id: str | None) -> None:
        self._recorder = recorder
        self._request_id = request_id

    @property
    def request_id(self) -> str | None:
        return self._request_id

    async def record(
        self,
        event_type: str,
        user: CurrentUser | None,
        *,
        outcome: str = "success",
        resource_type: str | None = None,
        resource_id: str | None = None,
        customer_id: str | None = None,
        site_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        event = AuditRecord(
            event_type=event_type,
            actor_id=user.subject if user else None,
            outcome=outcome,
            resource_type=resource_type,
            resource_id=resource_id,
            customer_id=customer_id,
            site_id=site_id,
            request_id=self._request_id,
            payload=payload or {},
        )
        try:
            await self._recorder.record(event)
        except (SQLAlchemyError, OSError) as exc:
            logger.error("audit_write_failed", event_type=event_type, error=str(exc))
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "Audit log unavailable"
            ) from exc
        logger.info(
            "audit_event",
            event_type=event_type,
            actor_id=user.subject if user else None,
            outcome=outcome,
            resource_id=resource_id,
        )


def get_auditor(
    request: Request, recorder: AuditRecorder = Depends(get_audit_recorder)
) -> Auditor:
    return Auditor(recorder, getattr(request.state, "request_id", None))
