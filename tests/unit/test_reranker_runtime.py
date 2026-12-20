import asyncio
import threading
import uuid

import pytest

from app.rag.reranking.reranker import CrossEncoderReranker, RerankerUnavailable
from app.rag.retrieval.store import ScoredChunk, StoredChunk


def candidates():
    return [
        ScoredChunk(
            StoredChunk(
                str(uuid.uuid4()),
                "guide",
                "Guide",
                1,
                i,
                1,
                None,
                "VPN instructions",
                "*",
                "*",
                "public",
            ),
            0.1,
        )
        for i in range(2)
    ]


@pytest.mark.asyncio
async def test_timeout_retains_slot_until_cpu_work_finishes(monkeypatch):
    model = CrossEncoderReranker("fake", "cpu", True, timeout=0.01)
    release = threading.Event()

    def score(query, results):
        release.wait(1)
        return results

    monkeypatch.setattr(model, "_rerank_sync", score)
    try:
        with pytest.raises(RerankerUnavailable):
            await model.rerank("vpn", candidates())
        with pytest.raises(RerankerUnavailable, match="busy"):
            await model.rerank("vpn", candidates())
    finally:
        release.set()
        await asyncio.sleep(0.05)
    model._timeout = 1.0
    assert len(await model.rerank("vpn", candidates())) == 2


@pytest.mark.asyncio
async def test_missing_model_fails_with_recoverable_error(monkeypatch):
    model = CrossEncoderReranker("fake", "cpu", True)

    def score(query, results):
        raise OSError("Missing local model")

    monkeypatch.setattr(model, "_rerank_sync", score)
    with pytest.raises(RerankerUnavailable):
        await model.rerank("vpn", candidates())


def test_nonfinite_scores_are_rejected():
    model = CrossEncoderReranker("fake", "cpu", True)

    class InvalidModel:
        def predict(self, *args, **kwargs):
            return [float("nan"), 0.5]

    model._model = InvalidModel()
    with pytest.raises(ValueError, match="Invalid"):
        model._rerank_sync("vpn", candidates())
