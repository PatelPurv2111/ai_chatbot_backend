"""Import a folder of PDFs described by ``manifest.csv`` into the knowledge base.

For each manifest row:

* unchanged file and access metadata: skipped;
* new or changed: a new version is parsed, chunked, embedded and stored, then made
  active; the previous version's chunks are removed only after that succeeds;
* failure: the new version is marked ``failed`` and the previous one stays active.

Active documents that are no longer in the manifest are retired and their chunks
removed. Every outcome is written to the audit log.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.rag.chunking.chunker import chunk_pages
from app.rag.embeddings.dense import Embedder
from app.rag.ingestion.manifest import ManifestEntry, read_manifest
from app.rag.parsers.pdf import DocumentParseError
from app.rag.parsers.router import parse_document
from app.rag.retrieval.cache import RetrievalCache
from app.rag.retrieval.store import KnowledgeStore, StoredChunk
from app.repositories.knowledge import DocumentRepository, NewDocument
from app.services.audit import AuditRecord, AuditRecorder

ACTOR = "system:knowledge-import"


@dataclass
class ImportReport:
    imported: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    retired: list[str] = field(default_factory=list)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


PROCESSING_VERSION = "structured-extraction-v2"


def _fingerprint(entry: ManifestEntry, sha256: str) -> str:
    fields = [
        PROCESSING_VERSION,
        sha256,
        entry.title,
        entry.customer_id,
        entry.site_id,
        entry.classification,
        entry.owner or "",
    ]
    return hashlib.sha256("\x1f".join(fields).encode()).hexdigest()


def _chunk_content_hash(section: str | None, text: str) -> str:
    """Hash section and text to detect identical chunks across documents."""
    h = hashlib.sha256()
    h.update((section or "").strip().lower().encode())
    h.update(b"\x00")
    h.update(" ".join(text.split()).lower().encode())
    return h.hexdigest()


class KnowledgeImporter:
    def __init__(
        self,
        repository: DocumentRepository,
        store: KnowledgeStore,
        embedder: Embedder,
        audit: AuditRecorder,
        chunk_size: int,
        chunk_overlap: int,
        log: Callable[[str], None] = lambda message: None,
        cache: RetrievalCache | None = None,
    ) -> None:
        self._repository = repository
        self._store = store
        self._embedder = embedder
        self._audit = audit
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._log = log
        self._cache = cache
        # In-memory embedding cache: content hash -> vector embedding
        self._vector_cache: dict[str, list[float]] = {}

    async def _record(self, event_type: str, outcome: str, **fields: object) -> None:
        await self._audit.record(
            AuditRecord(
                event_type=event_type,
                actor_id=ACTOR,
                outcome=outcome,
                resource_type="knowledge_document",
                **fields,  # type: ignore[arg-type]
            )
        )

    async def import_folder(self, folder: Path) -> ImportReport:
        entries = read_manifest(folder)
        report = ImportReport()
        await self._store.ensure_collection(self._embedder.dimension)

        for entry in entries:
            await self._import_entry(folder, entry, report)

        listed = {entry.file for entry in entries}
        for key in sorted(await self._repository.active_keys() - listed):
            retired = await self._repository.retire(key)
            if retired is not None:
                await self._store.delete_document(str(retired.id))
                if self._cache is not None:
                    await self._cache.clear_all()
                report.retired.append(key)
                self._log(f"retired   {key}")
                await self._record(
                    "knowledge.retire",
                    "success",
                    resource_id=str(retired.id),
                    customer_id=retired.customer_id,
                    site_id=retired.site_id,
                    payload={"document_key": key, "version": retired.version},
                )

        await self._record(
            "knowledge.import",
            "failure" if report.failed else "success",
            payload={
                "folder": folder.name,
                "imported": report.imported,
                "unchanged": report.unchanged,
                "failed": report.failed,
                "retired": report.retired,
            },
        )
        return report

    async def _import_entry(
        self, folder: Path, entry: ManifestEntry, report: ImportReport
    ) -> None:
        path = folder / entry.file
        sha256 = _sha256(path)
        fingerprint = _fingerprint(entry, sha256)
        previous = await self._repository.active(entry.file)
        if previous is not None and previous.fingerprint == fingerprint:
            report.unchanged.append(entry.file)
            self._log(f"unchanged {entry.file}")
            return

        record = await self._repository.create_version(
            NewDocument(
                document_key=entry.file,
                title=entry.title,
                file_name=entry.file,
                sha256=sha256,
                fingerprint=fingerprint,
                customer_id=entry.customer_id,
                site_id=entry.site_id,
                classification=entry.classification,
                owner=entry.owner,
            )
        )
        audit_fields = {
            "resource_id": str(record.id),
            "customer_id": entry.customer_id,
            "site_id": entry.site_id,
        }
        try:
            pages = parse_document(path)
            chunks = chunk_pages(pages, self._chunk_size, self._chunk_overlap)
            if not chunks:
                raise DocumentParseError("Document produced no text chunks")

            # Pre-index duplicate suppression within the document:
            # Skip identical boilerplate chunks (e.g. repeated notices/headers)
            seen_hashes: set[str] = set()
            unique_chunks = []
            for chunk in chunks:
                c_hash = _chunk_content_hash(chunk.section, chunk.text)
                if c_hash in seen_hashes:
                    continue
                seen_hashes.add(c_hash)
                unique_chunks.append(chunk)

            stored = [
                StoredChunk(
                    document_id=str(record.id),
                    document_key=entry.file,
                    title=entry.title,
                    version=record.version,
                    chunk_index=chunk.index,
                    page=chunk.page,
                    section=chunk.section,
                    text=chunk.text,
                    customer_id=entry.customer_id,
                    site_id=entry.site_id,
                    classification=entry.classification,
                )
                for chunk in unique_chunks
            ]

            # Reuse vectors for unchanged section content.
            needed_indices = []
            needed_texts = []
            cached_vectors: list[list[float] | None] = [None] * len(stored)

            for idx, chunk in enumerate(stored):
                c_hash = _chunk_content_hash(chunk.section, chunk.text)
                if c_hash in self._vector_cache:
                    cached_vectors[idx] = self._vector_cache[c_hash]
                else:
                    needed_indices.append(idx)
                    needed_texts.append(chunk.text)

            if needed_texts:
                computed_vectors = await self._embedder.embed(needed_texts)
                for idx, vec in zip(needed_indices, computed_vectors, strict=True):
                    cached_vectors[idx] = vec
                    c_hash = _chunk_content_hash(stored[idx].section, stored[idx].text)
                    self._vector_cache[c_hash] = vec

            vectors = [vec for vec in cached_vectors if vec is not None]
            await self._store.upsert(stored, vectors)

            # Generate and index document summary for hierarchical search
            overview_text = " ".join(pages[0].text.split()[:100]) if pages else ""
            summary_text = f"Document: {entry.title}. Overview: {overview_text}"
            [summary_vector] = await self._embedder.embed([summary_text])
            await self._store.upsert_summary(
                document_id=str(record.id),
                document_key=entry.file,
                title=entry.title,
                summary_text=summary_text,
                customer_id=entry.customer_id,
                site_id=entry.site_id,
                classification=entry.classification,
                dense_vector=summary_vector,
            )
        except Exception as exc:
            # Never leave half a version searchable; the previous version stays live.
            await self._store.delete_document(str(record.id))
            message = (
                str(exc) if isinstance(exc, DocumentParseError) else type(exc).__name__
            )
            await self._repository.mark_failed(record.id, message)
            report.failed[entry.file] = message
            self._log(f"FAILED    {entry.file}: {message}")
            await self._record(
                "knowledge.ingest",
                "failure",
                payload={
                    "document_key": entry.file,
                    "version": record.version,
                    "error": message,
                },
                **audit_fields,
            )
            return

        await self._repository.activate(record.id, len(pages), len(stored))
        if previous is not None:
            await self._store.delete_document(str(previous.id))
        if self._cache is not None:
            await self._cache.clear_all()
        report.imported.append(entry.file)
        self._log(
            f"imported  {entry.file} v{record.version} "
            f"({len(pages)} pages, {len(stored)} chunks)"
        )
        await self._record(
            "knowledge.ingest",
            "success",
            payload={
                "document_key": entry.file,
                "version": record.version,
                "pages": len(pages),
                "chunks": len(stored),
                "replaced_version": previous.version if previous else None,
            },
            **audit_fields,
        )
