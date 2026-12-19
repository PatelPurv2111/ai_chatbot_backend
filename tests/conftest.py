import asyncio
import os
from collections.abc import Callable, Iterator

# Must be set before app settings load: tests never load the real embedding model.
os.environ["CHAT_RETRIEVAL_FIRST"] = "false"
os.environ["CHAT_EVIDENCE_VALIDATION"] = "false"
os.environ["KNOWLEDGE_RANKING_POLICY"] = "hybrid"
os.environ["EMBEDDING_WARMUP"] = "false"
os.environ["RERANKER_MODEL"] = ""
# The tests' bag-of-words embedder scores lower than BGE-M3; scale the cut-off to it.
os.environ["KNOWLEDGE_MIN_SIMILARITY"] = "0.15"
# The suite makes far more requests per minute than a person would. Tests that
# exercise the limits switch them back on with ``use_settings``.
os.environ["RATE_LIMIT_ENABLED"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.auth import get_user_repository  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.domain.users.model import UserRecord  # noqa: E402
from app.main import app  # noqa: E402
from app.rag.retrieval.cache import RetrievalCache  # noqa: E402
from app.repositories.users import MemoryUserRepository  # noqa: E402
from app.services.accounts import AccountFields, AccountService  # noqa: E402
from app.services.audit import AuditRecord, get_audit_recorder  # noqa: E402
from app.services.knowledge import get_retrieval_cache  # noqa: E402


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
    app.dependency_overrides[get_retrieval_cache] = RetrievalCache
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


@pytest.fixture
def user_repository() -> Iterator[MemoryUserRepository]:
    """Accounts kept in memory; ``get_current_user`` and sign-in both use it."""
    repository = MemoryUserRepository()
    app.dependency_overrides[get_user_repository] = lambda: repository
    yield repository
    app.dependency_overrides.pop(get_user_repository, None)


TEST_PASSWORD = "correct horse battery"


@pytest.fixture
def make_account(user_repository: MemoryUserRepository) -> Callable[..., UserRecord]:
    """Create an account; returns its record. Password is ``TEST_PASSWORD``."""

    def create(
        email: str,
        role: str,
        *,
        name: str | None = None,
        customers: tuple[str, ...] = ("customer-alpha",),
        sites: tuple[str, ...] = ("alpha-north",),
        password: str = TEST_PASSWORD,
    ) -> UserRecord:
        service = AccountService(user_repository, Settings(_env_file=None))  # type: ignore[call-arg]
        fields = AccountFields(
            email=email,
            display_name=name or email.split("@")[0].title(),
            role=role,
            customer_ids=customers,
            site_ids=sites,
        )
        return asyncio.run(service.create(fields, password))

    return create


def sign_in(client: TestClient, email: str, password: str = TEST_PASSWORD) -> str:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
