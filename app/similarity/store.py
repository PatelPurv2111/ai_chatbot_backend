"""Ticket vectors in Qdrant, one point per ticket, filtered by customer and site."""

import uuid
from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.core.authorization import CurrentUser
from app.schemas.tickets import Ticket

# Stable point IDs from ticket IDs, so re-indexing overwrites instead of duplicating.
POINT_NAMESPACE = uuid.UUID("7d1b8a52-1f2e-4f35-9a0d-3c6f7e2b9a41")


def point_id(ticket_id: str) -> str:
    return str(uuid.uuid5(POINT_NAMESPACE, ticket_id))


@dataclass(frozen=True, slots=True)
class TicketHit:
    ticket_id: str
    score: float


def access_filter(
    user: CurrentUser, exclude_ticket: str | None = None
) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key="customer_id", match=models.MatchAny(any=sorted(user.customer_ids))
            ),
            models.FieldCondition(
                key="site_id", match=models.MatchAny(any=sorted(user.site_ids))
            ),
        ],
        must_not=(
            [
                models.FieldCondition(
                    key="ticket_id", match=models.MatchValue(value=exclude_ticket)
                )
            ]
            if exclude_ticket
            else None
        ),
    )


class TicketVectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str) -> None:
        self._client = client
        self._collection = collection

    async def exists(self) -> bool:
        return await self._client.collection_exists(self._collection)

    async def ensure_collection(self, dimension: int) -> None:
        if await self.exists():
            info = await self._client.get_collection(self._collection)
            vectors = info.config.params.vectors
            size = vectors.size if isinstance(vectors, models.VectorParams) else None
            if size != dimension:
                raise RuntimeError(
                    f"Qdrant collection {self._collection!r} has vector size {size}, "
                    f"but the embedding model produces {dimension}. Delete it and "
                    "re-index."
                )
            return
        await self._client.create_collection(
            self._collection,
            vectors_config=models.VectorParams(
                size=dimension, distance=models.Distance.COSINE
            ),
        )
        for field in ("ticket_id", "customer_id", "site_id"):
            await self._client.create_payload_index(
                self._collection, field, models.PayloadSchemaType.KEYWORD
            )

    async def fingerprints(self) -> dict[str, str]:
        """Ticket ID -> fingerprint of the text currently indexed."""
        if not await self.exists():
            return {}
        found: dict[str, str] = {}
        offset: Any = None
        while True:
            points, offset = await self._client.scroll(
                self._collection, limit=256, offset=offset, with_payload=True
            )
            for point in points:
                payload = point.payload or {}
                found[str(payload.get("ticket_id"))] = str(payload.get("fingerprint"))
            if offset is None:
                return found

    async def upsert(self, items: list[tuple[Ticket, list[float], str]]) -> None:
        """``items``: ticket, its vector and the fingerprint of the embedded text."""
        points = [
            models.PointStruct(
                id=point_id(ticket.id),
                vector=vector,
                payload={
                    "ticket_id": ticket.id,
                    "customer_id": ticket.customer_id,
                    "site_id": ticket.site_id,
                    "status": ticket.status,
                    "fingerprint": text_fingerprint,
                },
            )
            for ticket, vector, text_fingerprint in items
        ]
        for start in range(0, len(points), 128):
            await self._client.upsert(
                self._collection, points[start : start + 128], wait=True
            )

    async def remove(self, ticket_ids: set[str]) -> None:
        if ticket_ids and await self.exists():
            await self._client.delete(
                self._collection,
                points_selector=models.PointIdsList(
                    points=[point_id(ticket_id) for ticket_id in sorted(ticket_ids)]
                ),
            )

    async def vector(self, ticket_id: str) -> list[float] | None:
        if not await self.exists():
            return None
        points = await self._client.retrieve(
            self._collection, [point_id(ticket_id)], with_vectors=True
        )
        stored = points[0].vector if points else None
        # A single unnamed dense vector comes back as a flat list of floats.
        if not isinstance(stored, list) or not all(
            isinstance(value, float | int) for value in stored
        ):
            return None
        return [float(value) for value in stored]  # type: ignore[arg-type]

    async def search(
        self,
        vector: list[float],
        user: CurrentUser,
        exclude_ticket: str | None,
        limit: int,
        min_score: float,
    ) -> list[TicketHit]:
        if not await self.exists():
            return []
        response = await self._client.query_points(
            self._collection,
            query=vector,
            query_filter=access_filter(user, exclude_ticket),
            limit=limit,
            score_threshold=min_score,
            with_payload=True,
        )
        return [
            TicketHit(str((point.payload or {}).get("ticket_id")), point.score)
            for point in response.points
        ]
