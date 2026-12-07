from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect

from app.core.auth import _user_from_bearer_token, get_user_repository
from app.core.config import Settings, get_settings
from app.repositories.users import UserRepository
from app.services.notifications import notification_hub

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.websocket("/ws")
async def notifications_ws(
    websocket: WebSocket,
    token: str = Query(default=""),
    settings: Settings = Depends(get_settings),
    users: UserRepository = Depends(get_user_repository),
) -> None:
    if not token:
        await websocket.close(code=4401)
        return
    try:
        user = await _user_from_bearer_token(token, settings, users)
    except HTTPException:
        await websocket.close(code=4401)
        return

    await notification_hub.connect(websocket, user)
    try:
        while True:
            # Keep connection alive; ignore client ping/text frames.
            await websocket.receive_text()
    except WebSocketDisconnect:
        notification_hub.disconnect(websocket)
    except Exception:
        notification_hub.disconnect(websocket)
