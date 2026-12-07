"""In-memory WebSocket notification hub for real-time approval alerts."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket

from app.core.authorization import CurrentUser
from app.core.roles import MANAGING_DIRECTOR, MANAGE, ticket_access
from app.repositories.changes import ChangeRecord


@dataclass
class _Connection:
    websocket: WebSocket
    user: CurrentUser


class NotificationHub:
    def __init__(self) -> None:
        self._connections: list[_Connection] = []

    async def connect(self, websocket: WebSocket, user: CurrentUser) -> None:
        await websocket.accept()
        self._connections.append(_Connection(websocket=websocket, user=user))

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections = [
            conn for conn in self._connections if conn.websocket is not websocket
        ]

    @staticmethod
    def _can_approve_change(user: CurrentUser, change: ChangeRecord) -> bool:
        if user.subject == change.created_by:
            return False
        # Route routine approval alerts to respective Team Leads, not MD.
        if MANAGING_DIRECTOR in user.roles:
            return False
        if ticket_access(user.roles, change.category) < MANAGE:
            return False
        return (
            change.customer_id in user.customer_ids
            and change.site_id in user.site_ids
        )

    @staticmethod
    def _is_md_observer(user: CurrentUser, change: ChangeRecord) -> bool:
        return (
            MANAGING_DIRECTOR in user.roles
            and change.customer_id in user.customer_ids
            and change.site_id in user.site_ids
        )

    async def notify_pending_approval(self, change: ChangeRecord) -> None:
        if change.status != "pending_approval":
            return
        payload: dict[str, Any] = {
            "type": "change.pending_approval",
            "change_id": str(change.id),
            "ticket_id": change.ticket_id,
            "category": change.category,
            "action": change.action,
            "value": change.value,
            "requested_by": change.created_by_name or change.created_by,
            "created_at": datetime.now(UTC).isoformat(),
        }
        await self._broadcast(payload, lambda u: self._can_approve_change(u, change))

    async def notify_approved(self, change: ChangeRecord, approved_by: str) -> None:
        payload: dict[str, Any] = {
            "type": "change.approved",
            "change_id": str(change.id),
            "ticket_id": change.ticket_id,
            "category": change.category,
            "action": change.action,
            "value": change.value,
            "requested_by": change.created_by_name or change.created_by,
            "approved_by": approved_by,
            "created_at": datetime.now(UTC).isoformat(),
        }
        await self._broadcast(payload, lambda u: self._is_md_observer(u, change))

    async def _broadcast(
        self, payload: dict[str, Any], predicate: Any
    ) -> None:
        stale: list[WebSocket] = []
        for conn in list(self._connections):
            if not predicate(conn.user):
                continue
            try:
                await conn.websocket.send_json(payload)
            except Exception:
                stale.append(conn.websocket)
        for ws in stale:
            self.disconnect(ws)


notification_hub = NotificationHub()
