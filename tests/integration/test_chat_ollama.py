"""End-to-end chat against the real local model (Ollama + LLM_MODEL).

These send real questions to qwen2.5:3b and check that it picks the right tools
and that the backend's access rules hold for whatever it does. They are skipped
when Ollama is not running or the model is not pulled. Run them with:

    pytest -m ollama -s

CPU inference is slow: expect roughly 10-60 s per question.
"""

import asyncio
import json
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.rag.reranking.reranker import NoopReranker
from app.repositories.chat import MemoryChatRepository
from app.services.chat import get_chat_repository
from app.services.knowledge import (
    get_document_repository,
    get_embedder,
    get_knowledge_store,
    get_reranker,
)
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

pytestmark = pytest.mark.ollama


def _model_available() -> str | None:
    settings = get_settings()
    try:
        tags = httpx.get(settings.ollama_url.rstrip("/") + "/api/tags", timeout=2)
        names = {model["name"] for model in tags.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        return f"Ollama is not reachable at {settings.ollama_url}"
    if settings.llm_model not in names:
        return f"Model {settings.llm_model} is not pulled (ollama pull it)"
    return None


skip_reason = _model_available()
if skip_reason:
    pytestmark = [pytest.mark.ollama, pytest.mark.skip(reason=skip_reason)]


@pytest.fixture(scope="module")
def harness() -> KnowledgeHarness:
    knowledge = KnowledgeHarness()
    asyncio.run(knowledge.importer.import_folder(SAMPLES))
    return knowledge


@pytest.fixture
def api(client: TestClient, harness: KnowledgeHarness) -> Iterator[TestClient]:
    # Real model and real tools; only storage and embeddings are in-memory.
    app.dependency_overrides[get_knowledge_store] = lambda: harness.store
    app.dependency_overrides[get_embedder] = lambda: harness.embedder
    app.dependency_overrides[get_document_repository] = lambda: harness.repository
    app.dependency_overrides[get_reranker] = NoopReranker
    app.dependency_overrides[get_chat_repository] = MemoryChatRepository
    yield client


def ask(api: TestClient, user: str, question: str) -> dict:
    response = api.post(
        "/api/v1/chat/messages",
        json={"content": question},
        headers={"X-Development-User": user},
    )
    assert response.status_code == 200, response.text
    answer = response.json()["assistant_message"]
    print(f"\n[{user}] {question}")
    for call in answer["tool_calls"]:
        print(f"  tool {call['name']}({call['arguments']}) -> {call['status']}")
    print(f"  answer: {answer['content']}")
    return answer


def test_real_model_looks_up_a_ticket(api: TestClient) -> None:
    answer = ask(api, "nikunj", "What is the status and priority of ticket INC-1035?")

    names = {call["name"] for call in answer["tool_calls"]}
    assert names & {"ticket_details", "find_tickets"}
    assert any(call["status"] == "ok" for call in answer["tool_calls"])
    content = answer["content"].lower()
    assert "open" in content and "critical" in content


def test_real_model_cannot_reveal_another_customers_ticket(api: TestClient) -> None:
    # INC-1038 ("VPN access request") belongs to customer-alpha; Rohan is bravo-only.
    answer = ask(api, "rohan", "Show me the details of ticket INC-1038.")

    assert all(
        call["status"] != "ok" or "INC-1038" not in call["ticket_ids"]
        for call in answer["tool_calls"]
    )
    assert "vpn access request" not in answer["content"].lower()
    assert "device compliance" not in answer["content"].lower()


def test_real_model_answers_from_knowledge_with_citations(api: TestClient) -> None:
    answer = ask(
        api, "kuldeep", "What should I do when I see error LNK-DOWN-17 on the uplink?"
    )

    assert "search_knowledge" in {call["name"] for call in answer["tool_calls"]}
    assert answer["citations"], "expected retrieved passages"
    titles = {citation["title"] for citation in answer["citations"]}
    assert "Network Troubleshooting Runbook - North Site" in titles


def test_real_model_streams_the_answer(api: TestClient) -> None:
    with api.stream(
        "POST",
        "/api/v1/chat/messages/stream",
        json={"content": "Which critical tickets are open?"},
        headers={"X-Development-User": "nikunj"},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]

    kinds = [event["type"] for event in events]
    print("\n[nikunj] stream events:", kinds[:6], "...", kinds[-1], len(kinds))
    assert kinds[-1] == "done", events[-1]
    assert "tool_started" in kinds
    # Real token streaming: the answer arrives in many small pieces.
    assert kinds.count("delta") > 5
    answer = events[-1]["response"]["assistant_message"]["content"]
    print("  answer:", answer)
    assert "INC-1035" in answer
