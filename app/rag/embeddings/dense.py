"""Dense embeddings with BGE-M3 via sentence-transformers."""

import asyncio
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer


class Embedder(Protocol):
    @property
    def dimension(self) -> int: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    def __init__(
        self, model_name: str, device: str, batch_size: int, local_files_only: bool
    ) -> None:
        self._model_name = model_name
        self._device = device
        self._batch_size = batch_size
        self._local_files_only = local_files_only
        self._model: SentenceTransformer | None = None

    def _load(self) -> "SentenceTransformer":
        if self._model is None:
            # Imported lazily: torch is slow to import and unused by other endpoints.
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(
                self._model_name,
                device=self._device,
                local_files_only=self._local_files_only,
            )
        return self._model

    @property
    def dimension(self) -> int:
        size = self._load().get_embedding_dimension()
        if size is None:
            raise RuntimeError(f"{self._model_name} has no fixed embedding size")
        return size

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        vectors = self._load().encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [vector.tolist() for vector in vectors]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        # Model inference is CPU-bound; keep it off the event loop.
        return await asyncio.to_thread(self._embed_sync, texts)


@lru_cache
def get_sentence_transformer_embedder(
    model_name: str, device: str, batch_size: int, local_files_only: bool
) -> SentenceTransformerEmbedder:
    return SentenceTransformerEmbedder(model_name, device, batch_size, local_files_only)
