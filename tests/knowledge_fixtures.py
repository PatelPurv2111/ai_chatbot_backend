"""Shared knowledge test doubles: a tiny deterministic embedder and an importer
wired to in-memory Qdrant and an in-memory document repository."""

import atexit
import math
import shutil
import tempfile
import zlib
from pathlib import Path

from qdrant_client import AsyncQdrantClient

from app.rag.embeddings.sparse import tokenize
from app.rag.ingestion.importer import KnowledgeImporter
from app.rag.retrieval.store import KnowledgeStore
from app.repositories.knowledge import MemoryDocumentRepository
from tests.conftest import MemoryAuditRecorder

KNOWLEDGE_BASE = Path(__file__).resolve().parents[1] / "knowledge_base"


def _sample_folder() -> Path:
    """A copy of knowledge_base/ holding only the tracked sample-*.pdf documents, so
    real PDFs added for local use never change what the tests see."""
    target = Path(tempfile.mkdtemp(prefix="knowledge_samples_"))
    atexit.register(shutil.rmtree, target, ignore_errors=True)
    header, *rows = (
        (KNOWLEDGE_BASE / "manifest.csv").read_text(encoding="utf-8").splitlines()
    )
    samples = [
        row for row in rows if Path(row.split(",", 1)[0]).name.startswith("sample-")
    ]
    for row in samples:
        file = row.split(",", 1)[0]
        (target / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(KNOWLEDGE_BASE / file, target / file)
    (target / "manifest.csv").write_text(
        "\n".join([header, *samples]) + "\n", encoding="utf-8"
    )
    return target


SAMPLES = _sample_folder()


class HashingEmbedder:
    """Bag-of-words vectors: texts sharing words are close. Stands in for BGE-M3."""

    dimension = 256

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimension
            for token in tokenize(text):
                vector[zlib.crc32(token.encode()) % self.dimension] += 1.0
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class KnowledgeHarness:
    def __init__(self) -> None:
        self.client = AsyncQdrantClient(location=":memory:")
        self.store = KnowledgeStore(self.client, "test_knowledge")
        self.embedder = HashingEmbedder()
        self.repository = MemoryDocumentRepository()
        self.audit = MemoryAuditRecorder()
        self.importer = KnowledgeImporter(
            repository=self.repository,
            store=self.store,
            embedder=self.embedder,
            audit=self.audit,
            chunk_size=900,
            chunk_overlap=150,
        )

    async def point_count(self) -> int:
        return (await self.client.count("test_knowledge")).count
