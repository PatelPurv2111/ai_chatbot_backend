import os
from collections.abc import Iterator

# Must be set before app settings load: tests never load the real embedding model.
os.environ["EMBEDDING_WARMUP"] = "false"
# The tests' bag-of-words embedder scores lower than BGE-M3; scale the cut-off to it.
os.environ["KNOWLEDGE_MIN_SIMILARITY"] = "0.15"
# The suite makes far more requests per minute than a person would. Tests that
# exercise the limits switch them back on with ``use_settings``.
os.environ["RATE_LIMIT_ENABLED"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import Settings, get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.services.audit import AuditRecord, get_audit_recorder  # noqa: E402


class MemoryAuditRecorder:
    def __init__(self) -> None:
        self.events: list[AuditRecord] = []

    async def record(self, event: AuditRecord) -> None:
        self.events.append(event)


@pytest.fixture
def audit_log() -> MemoryAuditRecorder:
    return MemoryAuditRecorder()


@pytest.fixture
def client(audit_log: MemoryAuditRecorder) -> Iterator[TestClient]:
    app.dependency_overrides[get_audit_recorder] = lambda: audit_log
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def use_settings() -> Iterator[object]:
    """Call with keyword overrides to run a test under different settings."""

    def apply(**overrides: object) -> Settings:
        settings = Settings(_env_file=None, **overrides)  # type: ignore[call-arg]
        app.dependency_overrides[get_settings] = lambda: settings
        return settings

    yield apply
    app.dependency_overrides.pop(get_settings, None)
