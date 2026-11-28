from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.rag.ingestion.importer import KnowledgeImporter, _chunk_content_hash
from app.rag.ingestion.manifest import ManifestEntry
from app.rag.parsers.pdf import ParsedPage
from app.repositories.knowledge import MemoryDocumentRepository


class DummyStore:
    def __init__(self) -> None:
        self.upserted_chunks = []
        self.upserted_vectors = []

    async def ensure_collection(self, dimension: int) -> None:
        pass

    async def upsert(self, chunks, vectors) -> None:
        self.upserted_chunks.extend(chunks)
        self.upserted_vectors.extend(vectors)

    async def upsert_summary(self, **kwargs) -> None:
        pass

    async def delete_document(self, doc_id: str) -> None:
        pass


class DummyEmbedder:
    dimension = 4

    def __init__(self) -> None:
        self.call_count = 0
        self.embedded_texts = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.call_count += 1
        self.embedded_texts.extend(texts)
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


def test_chunk_content_hash_normalizes_whitespace() -> None:
    h1 = _chunk_content_hash("Section 1", "Text with   extra   spaces\nand newlines")
    h2 = _chunk_content_hash("section 1", "text with extra spaces and newlines")
    assert h1 == h2


@pytest.mark.asyncio
async def test_duplicate_chunk_suppression_and_embedding_cache(tmp_path: Path) -> None:
    repo = MemoryDocumentRepository()
    store = DummyStore()
    embedder = DummyEmbedder()
    audit = AsyncMock()

    importer = KnowledgeImporter(
        repository=repo,
        store=store,
        embedder=embedder,
        audit=audit,
        chunk_size=500,
        chunk_overlap=50,
    )

    # Pre-seed vector cache with a section hash
    cached_hash = _chunk_content_hash("1 Introduction", "This is cached content.")
    importer._vector_cache[cached_hash] = [0.9, 0.8, 0.7, 0.6]

    doc_file = tmp_path / "test.docx"
    from docx import Document
    doc = Document()
    doc.add_heading("1 Introduction", level=1)
    doc.add_paragraph("This is cached content.")
    doc.add_paragraph("This is new content needing embedding.")
    doc.add_paragraph("This is cached content.")  # duplicate boilerplate
    doc.save(str(doc_file))

    entry = ManifestEntry(
        file="test.docx",
        title="Test Doc",
        customer_id="*",
        site_id="*",
        classification="public",
        owner="IT",
    )

    from app.rag.ingestion.importer import ImportReport
    report = ImportReport()
    await importer._import_entry(tmp_path, entry, report)

    assert "test.docx" in report.imported
    # Duplicate paragraph was suppressed
    chunk_texts = [c.text for c in store.upserted_chunks]
    assert len(chunk_texts) == len(set(chunk_texts))

    # Call 1: new chunk embedding; Call 2: document summary embedding
    assert embedder.call_count == 2
    assert any("This is new content needing embedding." in t for t in embedder.embedded_texts)
    assert not all("This is cached content." == t for t in embedder.embedded_texts)
