from fastapi import APIRouter, Response, status

from app.core.config import get_settings
from app.services.readiness import check_dependencies

router = APIRouter(tags=["health"])


@router.get("/live", summary="Liveness check")
def live() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "service": settings.app_name}


@router.get("/ready", summary="Dependency readiness check")
async def ready(response: Response) -> dict[str, object]:
    settings = get_settings()
    services = await check_dependencies(settings)
    is_ready = all(item["status"] == "ok" for item in services.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if is_ready else "not_ready",
        "service": settings.app_name,
        "services": services,
    }
