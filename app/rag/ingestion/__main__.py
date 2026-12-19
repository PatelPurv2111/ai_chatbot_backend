"""Command line: ``python -m app.rag.ingestion import <folder>``.

Validates ``<folder>/manifest.csv`` and imports the PDFs it lists. Exit code 1 if
the manifest is invalid or any document failed.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from app.core.config import get_settings
from app.rag.embeddings.dense import get_sentence_transformer_embedder
from app.rag.ingestion.importer import KnowledgeImporter
from app.rag.ingestion.manifest import ManifestError, read_manifest
from app.rag.retrieval.cache import RetrievalCache
from app.rag.retrieval.store import KnowledgeStore, get_qdrant_client
from app.repositories.knowledge import SqlDocumentRepository
from app.services.audit import DatabaseAuditRecorder


async def run_import(folder: Path) -> int:
    settings = get_settings()
    cache = RetrievalCache(settings.redis_url, collection=settings.knowledge_collection)
    importer = KnowledgeImporter(
        repository=SqlDocumentRepository(settings.database_url),
        store=KnowledgeStore(
            get_qdrant_client(settings.qdrant_url), settings.knowledge_collection
        ),
        embedder=get_sentence_transformer_embedder(
            settings.embedding_model,
            settings.embedding_device,
            settings.embedding_batch_size,
            settings.embedding_local_files_only,
        ),
        audit=DatabaseAuditRecorder(settings.database_url),
        chunk_size=settings.knowledge_chunk_size,
        chunk_overlap=settings.knowledge_chunk_overlap,
        log=print,
        cache=cache,
    )
    print(f"Loading {settings.embedding_model} on {settings.embedding_device}...")
    try:
        report = await importer.import_folder(folder)
    finally:
        await cache.close()
    print(
        f"\nDone: {len(report.imported)} imported, {len(report.unchanged)} unchanged, "
        f"{len(report.failed)} failed, {len(report.retired)} retired."
    )
    return 1 if report.failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rag.ingestion")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("import", "import the PDFs listed in <folder>/manifest.csv"),
        ("validate", "only check <folder>/manifest.csv"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("folder", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "validate":
            entries = read_manifest(args.folder)
            print(f"manifest.csv is valid: {len(entries)} documents.")
            return 0
        return asyncio.run(run_import(args.folder))
    except ManifestError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
