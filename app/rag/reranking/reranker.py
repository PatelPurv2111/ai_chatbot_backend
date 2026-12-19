"""Optional cross-encoder reranking of fused hybrid results.

Disabled by default (``RERANKER_MODEL`` unset): results keep their reciprocal
rank fusion order. Enable with e.g. ``BAAI/bge-reranker-v2-m3`` once downloaded.
"""

import asyncio
import math
import threading
import time
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

from app.core.metrics import RERANK_CALLS, RERANK_CANDIDATES, RERANK_SECONDS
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


class RerankerUnavailable(Exception):
    """Scoring failed or exceeded its deadline."""


class CrossEncoderReranker:
    def __init__(
        self,
        model_name: str,
        device: str,
        local_files_only: bool,
        revision: str | None = None,
        batch_size: int = 4,
        max_length: int = 512,
        timeout: float = 2.0,
        concurrency: int = 1,
    ) -> None:
        self._revision = revision
        self._batch_size = batch_size
        self._max_length = max_length
        self._timeout = timeout
        self._slots = threading.BoundedSemaphore(concurrency)
        self._load_lock = threading.Lock()
        self._model_name = model_name
        self._device = device
        self._local_files_only = local_files_only
        self._model: CrossEncoder | None = None

    def _rerank_sync(self, query: str, results: list[ScoredChunk]) -> list[ScoredChunk]:
        with self._load_lock:
            if self._model is None:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(
                    self._model_name,
                    device=self._device,
                    local_files_only=self._local_files_only,
                    revision=self._revision,
                    max_length=self._max_length,
                )
        scores = self._model.predict(
            [
                (query, f"{r.chunk.title}\n{r.chunk.section or ''}\n{r.chunk.text}")
                for r in results
            ],
            batch_size=self._batch_size,
            show_progress_bar=False,
        )
        if len(scores) != len(results) or any(
            not math.isfinite(float(x)) for x in scores
        ):
            raise ValueError("Invalid reranking scores")
        ranked = sorted(zip(results, scores, strict=True), key=lambda pair: -pair[1])
        return [
            ScoredChunk(
                result.chunk, float(score), result.dense_similarity, result.score
            )
            for result, score in ranked
        ]

    async def rerank(self, query: str, results: list[ScoredChunk]) -> list[ScoredChunk]:
        if len(results) < 2:
            return results
        started = time.perf_counter()
        if not self._slots.acquire(blocking=False):
            RERANK_CALLS.inc(outcome="busy")
            raise RerankerUnavailable("Reranker busy")

        def score() -> list[ScoredChunk]:
            try:
                return self._rerank_sync(query, results)
            finally:
                self._slots.release()

        task = asyncio.create_task(asyncio.to_thread(score))
        # Consume late failures after a request times out, retaining the slot.
        task.add_done_callback(
            lambda done: done.exception() if not done.cancelled() else None
        )
        try:
            RERANK_CANDIDATES.inc(len(results))
            ranked = await asyncio.wait_for(asyncio.shield(task), self._timeout)
            RERANK_CALLS.inc(outcome="ok")
            return ranked
        except Exception as exc:
            RERANK_CALLS.inc(outcome="fallback")
            raise RerankerUnavailable(type(exc).__name__) from exc
        finally:
            RERANK_SECONDS.observe(time.perf_counter() - started)


@lru_cache
def get_cross_encoder_reranker(
    model_name: str,
    device: str,
    local_files_only: bool,
    revision: str | None = None,
    batch_size: int = 4,
    max_length: int = 512,
    timeout: float = 2.0,
    concurrency: int = 1,
) -> CrossEncoderReranker:
    return CrossEncoderReranker(
        model_name,
        device,
        local_files_only,
        revision,
        batch_size,
        max_length,
        timeout,
        concurrency,
    )
