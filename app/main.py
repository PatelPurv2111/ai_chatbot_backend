"""FastAPI application entry point."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import health
from app.api.v1.router import router as api_v1_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.request_id import RequestContextMiddleware
from app.domain.chat.model import ChatModelError
from app.domain.tickets.provider import TicketProviderError
from app.services.knowledge import KnowledgeUnavailable, get_embedder

configure_logging()
settings = get_settings()


async def _warm_up_embedder() -> None:
    try:
        await get_embedder(settings).embed(["warm-up"])
        structlog.get_logger().info(
            "embedding_model_ready", model=settings.embedding_model
        )
    except Exception as exc:  # search reports its own 503 if the model stays broken
        structlog.get_logger().error("embedding_warmup_failed", error=str(exc))


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Background task: the API accepts requests while the model loads.
    warmup = (
        asyncio.create_task(_warm_up_embedder()) if settings.embedding_warmup else None
    )
    yield
    if warmup is not None:
        warmup.cancel()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    debug=settings.app_debug,
    lifespan=lifespan,
)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"]
    + (["X-Development-User"] if settings.is_development else []),
    expose_headers=["X-Request-ID"],
)
app.include_router(health.router, prefix="/health")
app.include_router(api_v1_router, prefix=settings.api_v1_prefix)


@app.exception_handler(TicketProviderError)
async def ticket_provider_error(
    request: Request, exc: TicketProviderError
) -> JSONResponse:
    # Provider details can include internal URLs or data; log them, never return them.
    structlog.get_logger().error("ticket_provider_failed", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={"detail": "Ticket system is temporarily unavailable"},
    )


@app.exception_handler(KnowledgeUnavailable)
async def knowledge_unavailable(
    request: Request, exc: KnowledgeUnavailable
) -> JSONResponse:
    structlog.get_logger().error("knowledge_search_failed", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Knowledge search is temporarily unavailable"},
    )


@app.exception_handler(ChatModelError)
async def chat_model_error(request: Request, exc: ChatModelError) -> JSONResponse:
    structlog.get_logger().error("chat_model_failed", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "The assistant model is not responding. Try again shortly."},
    )


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    return {"service": settings.app_name, "documentation": "/docs", "status": "running"}
