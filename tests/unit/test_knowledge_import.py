import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.rag.retrieval.cache import RetrievalCache
from app.repositories.knowledge import FAILED, READY, RETIRED, SUPERSEDED
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

pytestmark = pytest.mark.asyncio

POLICY = "company/sample-it-acceptable-use-policy.pdf"
RUNBOOK = "network/sample-network-troubleshooting-runbook.pdf"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    target = tmp_path / "knowledge_base"
    shutil.copytree(SAMPLES, target)
    return target


def set_row(folder: Path, file: str, row: str | None) -> None:
    manifest = folder / "manifest.csv"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.startswith(file + ",")]
    manifest.write_text("\n".join(kept + ([row] if row else [])), encoding="utf-8")


async def test_import_stores_every_sample_with_audit(folder: Path) -> None:
    harness = KnowledgeHarness()

    report = await harness.importer.import_folder(folder)

    assert len(report.imported) == 6 and not report.failed
    records = await harness.repository.visible()
    assert {record.status for record in records} == {READY}
    assert await harness.point_count() == sum(record.chunk_count for record in records)
    events = [event.event_type for event in harness.audit.events]
    assert events.count("knowledge.ingest") == 6
    assert events[-1] == "knowledge.import"


async def test_reimport_of_unchanged_files_is_skipped(folder: Path) -> None:
    harness = KnowledgeHarness()
    await harness.importer.import_folder(folder)
    points = await harness.point_count()

    report = await harness.importer.import_folder(folder)

    assert report.imported == [] and len(report.unchanged) == 6
    assert await harness.point_count() == points


async def test_changed_access_metadata_creates_a_new_version(folder: Path) -> None:
    harness = KnowledgeHarness()
    await harness.importer.import_folder(folder)
    old = await harness.repository.active(POLICY)
    set_row(folder, POLICY, f"{POLICY},IT Acceptable Use Policy,*,*,internal,IT")

    report = await harness.importer.import_folder(folder)

    new = await harness.repository.active(POLICY)
    assert report.imported == [POLICY]
    assert old is not None and new is not None
    assert (new.version, new.classification) == (2, "internal")
    assert harness.repository.rows[old.id].status == SUPERSEDED
    # Old chunks are gone; only the new version's chunks remain.
    points, _ = await harness.client.scroll("test_knowledge", limit=500)
    policy_ids = {
        p.payload["document_id"] for p in points if p.payload["document_key"] == POLICY
    }
    assert policy_ids == {str(new.id)}


async def test_failed_new_version_keeps_the_previous_one_live(folder: Path) -> None:
    harness = KnowledgeHarness()
    await harness.importer.import_folder(folder)
    previous = await harness.repository.active(RUNBOOK)
    points = await harness.point_count()
    (folder / RUNBOOK).write_bytes(b"corrupted")

    report = await harness.importer.import_folder(folder)

    assert RUNBOOK in report.failed
    assert await harness.repository.active(RUNBOOK) == previous
    assert await harness.point_count() == points
    failed = [r for r in harness.repository.rows.values() if r.status == FAILED]
    assert len(failed) == 1 and failed[0].version == 2
    assert harness.audit.events[-1].outcome == "failure"


async def test_documents_removed_from_manifest_are_retired(folder: Path) -> None:
    harness = KnowledgeHarness()
    await harness.importer.import_folder(folder)
    cache = AsyncMock(spec=RetrievalCache)
    harness.importer._cache = cache
    set_row(folder, POLICY, None)

    report = await harness.importer.import_folder(folder)

    cache.clear_all.assert_awaited_once()
    assert report.retired == [POLICY]
    assert await harness.repository.active(POLICY) is None
    assert {
        r.status for r in harness.repository.rows.values() if r.document_key == POLICY
    } == {RETIRED}
    points, _ = await harness.client.scroll("test_knowledge", limit=500)
    assert all(p.payload["document_key"] != POLICY for p in points)
