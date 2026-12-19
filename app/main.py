"""FastAPI application entry point."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api import health
from app.api.v1.router import router as api_v1_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.metrics import CHAT_ANSWERS
from app.core.metrics import render as render_metrics
from app.core.rate_limit import RateLimiter
from app.core.request_id import RequestContextMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
from app.domain.chat.model import ChatModelError
from app.domain.tickets.provider import TicketProviderError
from app.services.chat import MODEL_UNAVAILABLE
from app.services.knowledge import KnowledgeUnavailable, get_embedder, get_reranker
from app.services.similar import SimilarUnavailable, build_similar_index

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
        return
    if settings.similar_index_on_startup and settings.is_development:
        await build_similar_index(settings)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    # One limiter for the process; its Redis client is opened on first use.
    application.state.rate_limiter = RateLimiter(
        settings.redis_url, settings.rate_limit_enabled
    )

    async def warm_reranker() -> None:
        import uuid

        from app.rag.retrieval.store import ScoredChunk, StoredChunk

        chunk = StoredChunk(
            str(uuid.uuid4()),
            "warmup",
            "Warmup",
            1,
            0,
            1,
            None,
            "VPN troubleshooting",
            "*",
            "*",
            "public",
        )
        try:
            await get_reranker(settings).rerank("VPN", [ScoredChunk(chunk, 1.0)] * 2)
        except Exception:
            structlog.get_logger().warning("reranker_warmup_failed")

    reranker_warmup = (
        asyncio.create_task(warm_reranker())
        if settings.reranker_model and settings.reranker_warmup
        else None
    )
    # Background task: the API accepts requests while the model loads.
    warmup = (
        asyncio.create_task(_warm_up_embedder()) if settings.embedding_warmup else None
    )
    yield
    if warmup is not None:
        warmup.cancel()
    if reranker_warmup is not None:
        reranker_warmup.cancel()
    await application.state.rate_limiter.close()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    debug=settings.app_debug,
    lifespan=lifespan,
)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(SecurityHeadersMiddleware, hsts_seconds=settings.hsts_seconds)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"]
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


@app.exception_handler(SimilarUnavailable)
async def similar_unavailable(
    request: Request, exc: SimilarUnavailable
) -> JSONResponse:
    structlog.get_logger().error("similar_search_failed", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Similar incidents are temporarily unavailable"},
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


@app.exception_handler(SQLAlchemyError)
@app.exception_handler(ConnectionRefusedError)
async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    # asyncpg raises ConnectionRefusedError unwrapped when Postgres is down.
    structlog.get_logger().error("database_unavailable", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "The database is unavailable. Try again shortly."},
    )


@app.exception_handler(ChatModelError)
async def chat_model_error(request: Request, exc: ChatModelError) -> JSONResponse:
    CHAT_ANSWERS.inc(outcome="model_error")
    structlog.get_logger().error("chat_model_failed", error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": MODEL_UNAVAILABLE},
    )


@app.get("/metrics", tags=["system"], response_class=PlainTextResponse)
def metrics() -> PlainTextResponse:
    """Prometheus metrics. Counts only, no user data; restrict to the monitoring
    network at the proxy in production."""
    return PlainTextResponse(
        render_metrics(), media_type="text/plain; version=0.0.4; charset=utf-8"
    )


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    return {"service": settings.app_name, "documentation": "/docs", "status": "running"}
