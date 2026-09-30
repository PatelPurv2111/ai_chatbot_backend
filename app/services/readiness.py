import asyncio
from collections.abc import Awaitable
from typing import cast

import asyncpg  # type: ignore[import-untyped]
import httpx
from redis import asyncio as redis

from app.core.config import Settings


async def check_dependencies(settings: Settings) -> dict[str, dict[str, str]]:
    async def postgres() -> tuple[str, str]:
        connection = None
        try:
            database_url = settings.database_url.replace(
                "postgresql+asyncpg://", "postgresql://"
            )
            connection = await asyncpg.connect(database_url, timeout=2)
            await connection.execute("SELECT 1")
            return "postgres", "ok"
        except Exception:
            return "postgres", "unavailable"
        finally:
            if connection:
                await connection.close()

    async def redis_service() -> tuple[str, str]:
        client = redis.from_url(settings.redis_url, socket_connect_timeout=2)
        try:
            await cast(Awaitable[bool], client.ping())
            return "redis", "ok"
        except Exception:
            return "redis", "unavailable"
        finally:
            await client.aclose()

    async def http_service(name: str, url: str) -> tuple[str, str]:
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                response = await client.get(url)
            response.raise_for_status()
            return name, "ok"
        except Exception:
            return name, "unavailable"

    async def ollama() -> list[tuple[str, str]]:
        """Ollama itself, and whether the configured chat model is pulled."""
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                response = await client.get(
                    settings.ollama_url.rstrip("/") + "/api/tags"
                )
            response.raise_for_status()
            names = {model.get("name") for model in response.json().get("models", [])}
        except Exception:
            return [("ollama", "unavailable")]
        if settings.llm_provider != "ollama":
            return [("ollama", "ok")]
        return [
            ("ollama", "ok"),
            ("chat_model", "ok" if settings.llm_model in names else "missing"),
        ]

    *results, ollama_results = await asyncio.gather(
        postgres(),
        redis_service(),
        http_service("qdrant", settings.qdrant_url.rstrip("/") + "/readyz"),
        ollama(),
    )
    return {
        name: {"status": service_status}
        for name, service_status in [*results, *ollama_results]
    }
