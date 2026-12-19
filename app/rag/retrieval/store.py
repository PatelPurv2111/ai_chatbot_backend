"""Qdrant storage for knowledge chunks: dense + sparse vectors, access payload."""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.rag.embeddings.sparse import sparse_vector

DENSE = "dense"
SPARSE = "sparse"
PAYLOAD_INDEXES = ("customer_id", "site_id", "classification", "document_id")


def _cosine(query: list[float], stored: list[Any]) -> float:
    # Both vectors are normalized when embedded, so the dot product is the cosine.
    return sum(q * float(v) for q, v in zip(query, stored, strict=True))


@dataclass(frozen=True, slots=True)
class StoredChunk:
    """Everything stored with a chunk; all of it is needed to cite and authorize."""

    document_id: str
    document_key: str
    title: str
    version: int
    chunk_index: int
    page: int
    section: str | None
    text: str
    customer_id: str
    site_id: str
    classification: str

    def point_id(self) -> str:
        return str(uuid.uuid5(uuid.UUID(self.document_id), str(self.chunk_index)))

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "StoredChunk":
        return cls(**{name: payload[name] for name in cls.__slots__})

    def payload(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__slots__}


@dataclass(frozen=True, slots=True)
class ScoredChunk:
    chunk: StoredChunk
    score: float
    dense_similarity: float | None = None
    retrieval_score: float | None = None


class KnowledgeStore:
    def __init__(self, client: AsyncQdrantClient, collection: str) -> None:
        self._client = client
        self._collection = collection

    async def ensure_collection(self, dimension: int) -> None:
        if await self._client.collection_exists(self._collection):
            info = await self._client.get_collection(self._collection)
            vectors = info.config.params.vectors
            existing = vectors.get(DENSE) if isinstance(vectors, dict) else None
            if existing is None or existing.size != dimension:
                raise RuntimeError(
                    f"Qdrant collection {self._collection!r} does not match the "
                    f"embedding model ({dimension} dimensions); recreate it."
                )
            return
        await self._client.create_collection(
            self._collection,
            vectors_config={
                DENSE: models.VectorParams(
                    size=dimension, distance=models.Distance.COSINE
                )
            },
            sparse_vectors_config={
                SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)
            },
        )
        for field in PAYLOAD_INDEXES:
            await self._client.create_payload_index(
                self._collection, field, models.PayloadSchemaType.KEYWORD
            )

    async def upsert(
        self, chunks: Sequence[StoredChunk], dense_vectors: Sequence[list[float]]
    ) -> None:
        points = [
            models.PointStruct(
                id=chunk.point_id(),
                vector={DENSE: dense, SPARSE: sparse_vector(chunk.text)},
                payload=chunk.payload(),
            )
            for chunk, dense in zip(chunks, dense_vectors, strict=True)
        ]
        for start in range(0, len(points), 128):
            await self._client.upsert(
                self._collection, points[start : start + 128], wait=True
            )

    async def upsert_summary(
        self,
        document_id: str,
        document_key: str,
        title: str,
        summary_text: str,
        customer_id: str,
        site_id: str,
        classification: str,
        dense_vector: list[float],
        summaries_collection: str = "knowledge_summaries",
    ) -> None:
        if not await self._client.collection_exists(summaries_collection):
            await self._client.create_collection(
                summaries_collection,
                vectors_config={
                    DENSE: models.VectorParams(
                        size=len(dense_vector), distance=models.Distance.COSINE
                    )
                },
            )
        point = models.PointStruct(
            id=str(uuid.uuid5(uuid.UUID(document_id), "summary")),
            vector={DENSE: dense_vector},
            payload={
                "document_id": document_id,
                "document_key": document_key,
                "title": title,
                "summary": summary_text,
                "customer_id": customer_id,
                "site_id": site_id,
                "classification": classification,
            },
        )
        await self._client.upsert(summaries_collection, [point], wait=True)

    async def search_summaries(
        self,
        dense_query: list[float],
        access_filter: models.Filter,
        limit: int = 5,
        summaries_collection: str = "knowledge_summaries",
    ) -> list[str]:
        """Return document_ids of matching summaries."""
        if not await self._client.collection_exists(summaries_collection):
            return []
        response = await self._client.query_points(
            summaries_collection,
            query=dense_query,
            using=DENSE,
            query_filter=access_filter,
            limit=limit,
            with_payload=True,
        )
        return [
            str(p.payload.get("document_id"))
            for p in response.points
            if p.payload and p.payload.get("document_id")
        ]

    async def delete_document(self, document_id: str) -> None:
        if await self._client.collection_exists(self._collection):
            await self._client.delete(
                self._collection,
                points_selector=models.FilterSelector(
                    filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="document_id",
                                match=models.MatchValue(value=document_id),
                            )
                        ]
                    )
                ),
                wait=True,
            )
        if await self._client.collection_exists("knowledge_summaries"):
            await self._client.delete(
                "knowledge_summaries",
                points_selector=models.FilterSelector(
                    filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="document_id",
                                match=models.MatchValue(value=document_id),
                            )
                        ]
                    )
                ),
                wait=True,
            )

    async def hybrid_search(
        self,
        dense_query: list[float],
        text_query: str,
        access_filter: models.Filter,
        limit: int,
        min_similarity: float | None = None,
        candidate_count: int | None = None,
    ) -> list[ScoredChunk]:
        if not await self._client.collection_exists(self._collection):
            return []
        candidates = max(limit, candidate_count or limit * 4)
        prefetch = [
            models.Prefetch(
                query=dense_query,
                using=DENSE,
                filter=access_filter,
                limit=candidates,
                score_threshold=min_similarity,
            )
        ]
        keywords = sparse_vector(text_query, is_query=True)
        if keywords.indices:  # a query of only stopwords has no keyword half
            prefetch.append(
                models.Prefetch(
                    query=keywords, using=SPARSE, filter=access_filter, limit=candidates
                )
            )
        response = await self._client.query_points(
            self._collection,
            prefetch=prefetch,
            # Reciprocal rank fusion merges the meaning and keyword rankings.
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            query_filter=access_filter,
            # Over-fetch: some fused results may be dropped by the similarity check.
            limit=candidates,
            with_payload=True,
            with_vectors=[DENSE],
        )
        results = []
        for point in response.points:
            # Keywords help ranking, but a passage must also be close in meaning:
            # otherwise common words ("do", "down") pull in unrelated documents.
            dense_similarity = None
            if isinstance(point.vector, dict):
                dense = point.vector.get(DENSE)
                if isinstance(dense, list):
                    dense_similarity = _cosine(dense_query, dense)
            identifiers = re.findall(
                r"\b[a-z]+(?:-[a-z0-9]+)*-\d+\b", text_query.lower()
            )
            exact = bool(identifiers) and all(
                re.search(
                    r"(?<!\w)" + re.escape(identifier) + r"(?!\w)",
                    (point.payload or {}).get("text", "").lower(),
                )
                is not None
                for identifier in identifiers
            )
            if (
                not exact
                and min_similarity is not None
                and dense_similarity is not None
                and dense_similarity < min_similarity
            ):
                continue
            results.append(
                ScoredChunk(
                    StoredChunk.from_payload(point.payload or {}),
                    point.score,
                    dense_similarity,
                )
            )
        return results[:candidates]


@lru_cache
def get_qdrant_client(url: str) -> AsyncQdrantClient:
    return AsyncQdrantClient(url=url, timeout=10)
