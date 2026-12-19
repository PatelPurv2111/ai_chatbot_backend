"""Redis-backed retrieval caching for knowledge search results."""

import hashlib
import json
import logging
import uuid

from pydantic import ValidationError
from redis import asyncio as redis
from redis.exceptions import RedisError

from app.core.authorization import CurrentUser
from app.core.metrics import RETRIEVAL_CACHE
from app.rag.citations.snippets import SNIPPET_LENGTH
from app.rag.retrieval.access import allowed_classifications
from app.schemas.knowledge import KnowledgeSearchResponse

logger = logging.getLogger(__name__)


class RetrievalCache:
    def __init__(
        self,
        redis_url: str | None = None,
        ttl_seconds: int = 1800,
        *,
        collection: str = "knowledge_chunks",
        ranking: str = "",
    ) -> None:
        self._client = (
            redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
            if redis_url
            else None
        )
        self._ranking = ranking
        self._ttl_seconds = ttl_seconds
        self._namespace = f"kcache:v2:{collection}"
        self._generation_key = f"{self._namespace}:generation"
        self.hits = 0
        self.misses = 0
        self.errors = 0

    @property
    def stats(self) -> dict[str, int | float]:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "errors": self.errors,
            "hit_rate": round(self.hits / total, 4) if total > 0 else 0.0,
        }

    async def key(
        self,
        user: CurrentUser,
        query: str,
        limit: int,
        snippet_length: int = SNIPPET_LENGTH,
    ) -> str | None:
        if self._client is None:
            return None
        try:
            raw = await self._client.get(self._generation_key)
        except RedisError as exc:
            self.errors += 1
            logger.debug("Retrieval cache generation read failed: %s", exc)
            return None
        generation = raw.decode() if raw else "initial"
        material = json.dumps(
            [
                self._ranking,
                sorted(user.customer_ids),
                sorted(user.site_ids),
                sorted(allowed_classifications(user)),
                query,
                limit,
                snippet_length,
            ]
        )
        digest = hashlib.sha256(material.encode()).hexdigest()
        return f"{self._namespace}:{generation}:{digest}"

    async def get(self, key: str | None) -> KnowledgeSearchResponse | None:
        if self._client is None or key is None:
            return None
        try:
            raw = await self._client.get(key)
            if raw is None:
                RETRIEVAL_CACHE.inc(outcome="miss")
                self.misses += 1
                return None
            response = KnowledgeSearchResponse.model_validate_json(raw)
        except (RedisError, ValidationError) as exc:
            self.errors += 1
            logger.debug("Retrieval cache read failed: %s", exc)
            return None
        RETRIEVAL_CACHE.inc(outcome="hit")
        self.hits += 1
        return response

    async def set(self, key: str | None, response: KnowledgeSearchResponse) -> None:
        if self._client is None or key is None:
            return
        try:
            payload = {
                "diagnostics": response.diagnostics,
                "query": response.query,
                "terms": response.terms,
                "results": [
                    {
                        **result.model_dump(mode="json"),
                        "text": result.text,
                        "dense_similarity": result.dense_similarity,
                    }
                    for result in response.results
                ],
            }
            await self._client.set(key, json.dumps(payload), ex=self._ttl_seconds)
        except RedisError as exc:
            self.errors += 1
            logger.debug("Retrieval cache write failed: %s", exc)

    async def clear_all(self) -> None:
        """Rotate the generation so in-flight searches cannot repopulate it."""
        if self._client is None:
            return
        try:
            await self._client.set(self._generation_key, uuid.uuid4().hex)
        except RedisError as exc:
            self.errors += 1
            logger.warning("Retrieval cache invalidation failed: %s", exc)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
