"""Optional cross-encoder reranking of fused hybrid results.

Disabled by default (``RERANKER_MODEL`` unset): results keep their reciprocal
rank fusion order. Enable with e.g. ``BAAI/bge-reranker-v2-m3`` once downloaded.
"""

import asyncio
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

from app.rag.retrieval.store import ScoredChunk

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


class Reranker(Protocol):
    async def rerank(
        self, query: str, results: list[ScoredChunk]
    ) -> list[ScoredChunk]: ...


class NoopReranker:
    async def rerank(self, query: str, results: list[ScoredChunk]) -> list[ScoredChunk]:
        return results


class CrossEncoderReranker:
    def __init__(self, model_name: str, device: str, local_files_only: bool) -> None:
        self._model_name = model_name
        self._device = device
        self._local_files_only = local_files_only
        self._model: CrossEncoder | None = None

    def _rerank_sync(self, query: str, results: list[ScoredChunk]) -> list[ScoredChunk]:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(
                self._model_name,
                device=self._device,
                local_files_only=self._local_files_only,
            )
        scores = self._model.predict([(query, result.chunk.text) for result in results])
        ranked = sorted(zip(results, scores, strict=True), key=lambda pair: -pair[1])
        return [
            ScoredChunk(result.chunk, float(score), result.dense_similarity)
            for result, score in ranked
        ]

    async def rerank(self, query: str, results: list[ScoredChunk]) -> list[ScoredChunk]:
        if not results:
            return results
        return await asyncio.to_thread(self._rerank_sync, query, results)


@lru_cache
def get_cross_encoder_reranker(
    model_name: str, device: str, local_files_only: bool
) -> CrossEncoderReranker:
    return CrossEncoderReranker(model_name, device, local_files_only)
