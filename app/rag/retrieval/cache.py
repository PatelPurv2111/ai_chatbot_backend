"""Redis-backed retrieval caching for knowledge search results."""

import hashlib
import json
import logging
import uuid
from typing import Any

from redis import asyncio as redis
from redis.exceptions import RedisError

from app.core.authorization import CurrentUser
from app.schemas.knowledge import Citation, KnowledgeSearchResponse, KnowledgeSearchResult


logger = logging.getLogger(__name__)


class RetrievalCache:
    """Caches knowledge search results per query, tenant, site, and security classifications."""

    def __init__(self, redis_url: str | None = None, ttl_seconds: int = 1800) -> None:
        self._redis_url = redis_url
        self._ttl_seconds = ttl_seconds
        self._client: redis.Redis | None = None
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

    async def _get_client(self) -> redis.Redis | None:
        if not self._redis_url:
            return None
        if self._client is None:
            try:
                self._client = redis.from_url(
                    self._redis_url, socket_connect_timeout=1, socket_timeout=1
                )
            except Exception:
                return None
        return self._client

    def _cache_key(self, user: CurrentUser, query: str, limit: int) -> str:
        # Include user's permitted customer_ids, site_ids and classifications in the key
        customers = ",".join(sorted(user.customer_ids))
        sites = ",".join(sorted(user.site_ids))
        roles = ",".join(sorted(user.roles))
        q_norm = " ".join(query.strip().lower().split())

        h = hashlib.sha256()
        h.update(customers.encode())
        h.update(b":")
        h.update(sites.encode())
        h.update(b":")
        h.update(roles.encode())
        h.update(b":")
        h.update(f"limit={limit}".encode())
        h.update(b":")
        h.update(q_norm.encode())
        return f"kcache:{h.hexdigest()}"

    async def get(
        self, user: CurrentUser, query: str, limit: int
    ) -> KnowledgeSearchResponse | None:
        client = await self._get_client()
        if client is None:
            return None
        key = self._cache_key(user, query, limit)
        try:
            raw = await client.get(key)
            if not raw:
                self.misses += 1
                logger.debug("RetrievalCache miss key=%s", key)
                return None
            self.hits += 1
            logger.debug("RetrievalCache hit key=%s", key)
            data = json.loads(raw)
            results = [
                KnowledgeSearchResult(
                    citation=Citation(
                        document_id=uuid.UUID(r["citation"]["document_id"]),
                        title=r["citation"]["title"],
                        version=r["citation"]["version"],
                        page=r["citation"]["page"],
                        section=r["citation"]["section"],
                    ),
                    snippet=r["snippet"],
                    score=r["score"],
                    classification=r["classification"],
                    text=r.get("text", ""),
                    dense_similarity=r.get("dense_similarity"),
                )
                for r in data["results"]
            ]
            return KnowledgeSearchResponse(
                query=data["query"],
                terms=data["terms"],
                results=results,
            )
        except (RedisError, Exception) as exc:
            self.errors += 1
            logger.debug("RetrievalCache get error: %s", exc)
            return None

    async def set(
        self, user: CurrentUser, query: str, limit: int, response: KnowledgeSearchResponse
    ) -> None:
        client = await self._get_client()
        if client is None:
            return
        key = self._cache_key(user, query, limit)
        try:
            payload = {
                "query": response.query,
                "terms": response.terms,
                "results": [
                    {
                        "citation": {
                            "document_id": str(r.citation.document_id),
                            "title": r.citation.title,
                            "version": r.citation.version,
                            "page": r.citation.page,
                            "section": r.citation.section,
                        },
                        "snippet": r.snippet,
                        "score": r.score,
                        "classification": r.classification,
                        "text": r.text,
                        "dense_similarity": r.dense_similarity,
                    }
                    for r in response.results
                ],
            }
            await client.set(key, json.dumps(payload), ex=self._ttl_seconds)
        except (RedisError, Exception):
            pass

    async def clear_all(self) -> None:
        """Invalidate all retrieval cache keys on document ingestion or updates."""
        client = await self._get_client()
        if client is None:
            return
        try:
            cursor = b"0"
            while cursor:
                cursor, keys = await client.scan(cursor=cursor, match="kcache:*", count=100)
                if keys:
                    await client.delete(*keys)
                if cursor == b"0" or cursor == 0:
                    break
        except (RedisError, Exception):
            pass
