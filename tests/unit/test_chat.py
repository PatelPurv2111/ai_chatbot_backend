import asyncio
import json
import uuid
from collections.abc import Iterator, Sequence

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.authorization import CurrentUser
from app.domain.chat.model import (
    ChatModelError,
    ModelMessage,
    ModelReply,
    ToolCall,
    ToolSpec,
)
from app.domain.tickets.provider import TicketProviderError
from app.integrations.llm.ollama import OllamaChatModel
from app.main import app
from app.rag.reranking.reranker import NoopReranker
from app.repositories.chat import MemoryChatRepository
from app.services.audit import Auditor
from app.services.chat import ChatOrchestrator, get_chat_model, get_chat_repository
from app.services.chat_tools import ChatTool, SourceBook, ToolContext, ToolOutcome
from app.services.knowledge import (
    get_document_repository,
    get_embedder,
    get_knowledge_store,
    get_reranker,
)
from tests.conftest import MemoryAuditRecorder
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

MESSAGES = "/api/v1/chat/messages"
NIKUNJ = {"X-Development-User": "nikunj"}
ROHAN = {"X-Development-User": "rohan"}


def call(name: str, arguments: dict | str) -> ToolCall:
    return ToolCall(f"call_{uuid.uuid4().hex[:6]}", name, arguments)


class ScriptedModel:
    """Replays fixed replies and records what the backend sent each round."""

    name = "scripted-test-model"

    def __init__(self, *replies: ModelReply) -> None:
        self.replies = list(replies)
        self.requests: list[tuple[list[ModelMessage], list[ToolSpec]]] = []

    async def complete(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> ModelReply:
        self.requests.append((list(messages), list(tools)))
        if not self.replies:
            return ModelReply("Done.")
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    def tool_results(self) -> list[dict]:
        last_messages = self.requests[-1][0]
        return [json.loads(m.content) for m in last_messages if m.role == "tool"]


@pytest.fixture(scope="module")
def harness() -> KnowledgeHarness:
    knowledge = KnowledgeHarness()
    asyncio.run(knowledge.importer.import_folder(SAMPLES))
    return knowledge


@pytest.fixture
def chats() -> MemoryChatRepository:
    return MemoryChatRepository()


@pytest.fixture
def api(
    client: TestClient, harness: KnowledgeHarness, chats: MemoryChatRepository
) -> Iterator[TestClient]:
    app.dependency_overrides[get_knowledge_store] = lambda: harness.store
    app.dependency_overrides[get_embedder] = lambda: harness.embedder
    app.dependency_overrides[get_document_repository] = lambda: harness.repository
    app.dependency_overrides[get_reranker] = NoopReranker
    app.dependency_overrides[get_chat_repository] = lambda: chats
    yield client


def use_model(model: ScriptedModel) -> ScriptedModel:
    app.dependency_overrides[get_chat_model] = lambda: model
    return model


def ask(api: TestClient, content: str, headers=NIKUNJ, session_id=None) -> dict:
    body = {"content": content}
    if session_id:
        body["session_id"] = session_id
    response = api.post(MESSAGES, json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def tool_events(audit_log: MemoryAuditRecorder):
    return [e for e in audit_log.events if e.event_type == "chat.tool_call"]


# --- Answering with tools -------------------------------------------------------


def test_ticket_question_runs_tool_and_records_it(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    model = use_model(
        ScriptedModel(
            ModelReply("", (call("find_tickets", {"query": "SIEM"}),)),
            ModelReply("INC-1035 is open and critical."),
        )
    )

    body = ask(api, "Any SIEM tickets?")

    answer = body["assistant_message"]
    assert answer["content"] == "INC-1035 is open and critical."
    [record] = answer["tool_calls"]
    assert (record["name"], record["status"]) == ("find_tickets", "ok")
    assert record["ticket_ids"] == ["INC-1035"]
    assert model.tool_results()[0]["result"]["tickets"][0]["id"] == "INC-1035"
    [event] = tool_events(audit_log)
    assert event.outcome == "success"
    assert event.resource_id == body["session"]["id"]
    assert event.payload["returned_ids"] == ["INC-1035"]
    message_event = audit_log.events[-1]
    assert message_event.event_type == "chat.message"
    assert message_event.payload["tool_calls"][0]["id"] == record["id"]


def test_tool_runs_with_the_users_own_access(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    # Rohan (customer-bravo) asks about an alpha ticket.
    model = use_model(
        ScriptedModel(
            ModelReply("", (call("ticket_details", {"ticket_id": "INC-1038"}),)),
            ModelReply("I could not find that ticket within your access."),
        )
    )

    body = ask(api, "Show INC-1038", headers=ROHAN)

    assert body["assistant_message"]["tool_calls"][0]["status"] == "not_found"
    result = model.tool_results()[0]
    assert result["status"] == "not_found"
    assert "subject" not in json.dumps(result)
    assert tool_events(audit_log)[0].outcome == "denied"


def test_search_results_never_include_other_tenants(api: TestClient) -> None:
    model = use_model(
        ScriptedModel(ModelReply("", (call("find_tickets", {}),)), ModelReply("ok"))
    )

    ask(api, "List my tickets", headers=ROHAN)

    tickets = model.tool_results()[0]["result"]["tickets"]
    assert {t["customer_id"] for t in tickets} == {"customer-bravo"}


def test_invalid_arguments_are_rejected_before_running(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    model = use_model(
        ScriptedModel(
            ModelReply("", (call("ticket_details", {"ticket_id": "../../etc"}),)),
            ModelReply(
                "", (call("ticket_details", {"ticket_id": "INC-1035", "x": 1}),)
            ),
            ModelReply("Sorry."),
        )
    )

    body = ask(api, "Show the ticket")

    statuses = [c["status"] for c in body["assistant_message"]["tool_calls"]]
    assert statuses == ["invalid", "invalid"]
    assert "Invalid arguments" in model.tool_results()[0]["result"]["error"]
    assert [e.outcome for e in tool_events(audit_log)] == ["invalid", "invalid"]


def test_unknown_or_write_tools_are_refused(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    use_model(
        ScriptedModel(
            ModelReply("", (call("close_ticket", {"ticket_id": "INC-1035"}),)),
            ModelReply("I cannot close tickets."),
        )
    )

    body = ask(api, "Close INC-1035")

    [record] = body["assistant_message"]["tool_calls"]
    assert record["status"] == "denied"
    assert tool_events(audit_log)[0].outcome == "denied"


def test_string_arguments_and_json_text_tool_calls_are_understood(
    api: TestClient,
) -> None:
    use_model(
        ScriptedModel(
            ModelReply("", (call("ticket_details", '{"ticket_id": "INC-1035"}'),)),
            ModelReply(
                json.dumps(
                    {
                        "name": "read_ticket_comments",
                        "arguments": {"ticket_id": "INC-1035"},
                    }
                )
            ),
            ModelReply("It has two comments."),
        )
    )

    body = ask(api, "What happened on INC-1035?")

    calls = body["assistant_message"]["tool_calls"]
    assert [(c["name"], c["status"]) for c in calls] == [
        ("ticket_details", "ok"),
        ("read_ticket_comments", "ok"),
    ]


def test_knowledge_answer_keeps_only_real_citations(api: TestClient) -> None:
    use_model(
        ScriptedModel(
            ModelReply(
                "",
                (call("search_knowledge", {"query": "LNK-DOWN-17 uplink failover"}),),
            ),
            ModelReply(
                "Check the uplink first [Source 1]. Then escalate [9]. "
                "See [the runbook](https://evil.example/?q=secret)."
            ),
        )
    )

    body = ask(
        api, "What do I do for LNK-DOWN-17?", headers={"X-Development-User": "kuldeep"}
    )

    answer = body["assistant_message"]
    assert answer["content"] == (
        "Check the uplink first [1]. Then escalate . See the runbook."
    )
    cited = [c for c in answer["citations"] if c["cited"]]
    assert [c["source"] for c in cited] == [1]
    assert cited[0]["title"] == "Network Troubleshooting Runbook - North Site"
    assert all(not c["cited"] for c in answer["citations"][1:])


def test_knowledge_tool_respects_document_access(api: TestClient) -> None:
    model = use_model(
        ScriptedModel(
            ModelReply(
                "", (call("search_knowledge", {"query": "LNK-DOWN-17 uplink north"}),)
            ),
            ModelReply("Nothing found."),
        )
    )

    ask(api, "LNK-DOWN-17?", headers=ROHAN)

    titles = {p["title"] for p in model.tool_results()[0]["result"]["passages"]}
    assert "Network Troubleshooting Runbook - North Site" not in titles


def test_tool_rounds_are_capped_and_an_answer_is_forced(api: TestClient) -> None:
    model = use_model(ScriptedModel(ModelReply("", (call("find_tickets", {}),))))

    body = ask(api, "Loop forever")

    assert len(body["assistant_message"]["tool_calls"]) == 4
    assert len(model.requests) == 5
    assert model.requests[-1][1] == []  # the final round offers no tools


def test_empty_model_answer_gets_a_safe_fallback(api: TestClient) -> None:
    use_model(ScriptedModel(ModelReply("   ")))

    body = ask(api, "Hello")

    assert "could not put together an answer" in body["assistant_message"]["content"]


# --- Sessions ----------------------------------------------------------------------


def test_follow_up_questions_send_history(api: TestClient) -> None:
    model = use_model(ScriptedModel(ModelReply("First answer.")))
    first = ask(api, "First question")
    model.requests.clear()

    ask(api, "Second question", session_id=first["session"]["id"])

    sent = [(m.role, m.content) for m in model.requests[0][0][1:]]
    assert sent == [
        ("user", "First question"),
        ("assistant", "First answer."),
        ("user", "Second question"),
    ]
    detail = api.get(f"/api/v1/chat/sessions/{first['session']['id']}", headers=NIKUNJ)
    assert [m["content"] for m in detail.json()["messages"]] == [
        "First question",
        "First answer.",
        "Second question",
        "First answer.",
    ]
    assert detail.json()["title"] == "First question"


def test_other_users_cannot_see_or_continue_a_conversation(
    api: TestClient, audit_log: MemoryAuditRecorder
) -> None:
    use_model(ScriptedModel(ModelReply("Private answer.")))
    session_id = ask(api, "Private question")["session"]["id"]

    view = api.get(f"/api/v1/chat/sessions/{session_id}", headers=ROHAN)
    missing = api.get(f"/api/v1/chat/sessions/{uuid.uuid4()}", headers=ROHAN)
    reply = api.post(
        MESSAGES, json={"content": "hi", "session_id": session_id}, headers=ROHAN
    )
    delete = api.delete(f"/api/v1/chat/sessions/{session_id}", headers=ROHAN)

    assert view.status_code == missing.status_code == reply.status_code == 404
    assert delete.status_code == 404
    assert view.json() == missing.json()
    assert api.get("/api/v1/chat/sessions", headers=ROHAN).json()["items"] == []
    assert audit_log.events[-1].outcome == "denied"


def test_sessions_list_and_delete(api: TestClient) -> None:
    use_model(ScriptedModel(ModelReply("ok")))
    session_id = ask(api, "Keep me")["session"]["id"]

    listed = api.get("/api/v1/chat/sessions", headers=NIKUNJ).json()["items"]
    deleted = api.delete(f"/api/v1/chat/sessions/{session_id}", headers=NIKUNJ)
    after = api.get("/api/v1/chat/sessions", headers=NIKUNJ).json()["items"]

    assert [s["id"] for s in listed] == [session_id]
    assert deleted.status_code == 204
    assert after == []


def test_model_failure_returns_safe_error_and_saves_nothing(
    api: TestClient, chats: MemoryChatRepository
) -> None:
    class DownModel:
        name = "down"

        async def complete(self, messages, tools) -> ModelReply:
            raise ChatModelError("connect refused http://10.0.0.5:11434")

    app.dependency_overrides[get_chat_model] = DownModel
    response = api.post(MESSAGES, json={"content": "hi"}, headers=NIKUNJ)

    assert response.status_code == 503
    assert "10.0.0.5" not in response.text
    assert chats.sessions_by_id == {}


def test_blank_and_oversized_messages_are_rejected(api: TestClient) -> None:
    use_model(ScriptedModel(ModelReply("ok")))
    for content in ("   ", "x" * 4001):
        response = api.post(MESSAGES, json={"content": content}, headers=NIKUNJ)
        assert response.status_code == 422


def test_tools_endpoint_lists_what_the_user_may_use(api: TestClient) -> None:
    use_model(ScriptedModel(ModelReply("ok")))

    body = api.get("/api/v1/chat/tools", headers=NIKUNJ).json()

    assert body["model"] == "scripted-test-model"
    assert [t["name"] for t in body["items"]] == [
        "find_tickets",
        "ticket_details",
        "read_ticket_comments",
        "search_knowledge",
    ]


def test_chat_requires_authentication(api: TestClient) -> None:
    assert api.post(MESSAGES, json={"content": "hi"}).status_code == 401


# --- Orchestrator controls ----------------------------------------------------------


class NoArgs(BaseModel):
    pass


def orchestrator_for(tool: ChatTool, *replies: ModelReply) -> ChatOrchestrator:
    return ChatOrchestrator(
        ScriptedModel(*replies), (tool,), max_tool_rounds=3, tool_timeout_seconds=0.05
    )


def fake_tool(run, roles=("support",)) -> ChatTool:
    return ChatTool("probe", "Probe", "Test tool", NoArgs, roles, "tickets", run)


USER = CurrentUser("dev-test", "Test", frozenset({"support"}), frozenset(), frozenset())


def run_turn(orchestrator: ChatOrchestrator, user: CurrentUser = USER):
    audit = MemoryAuditRecorder()
    context = ToolContext(user, object(), None, SourceBook())  # type: ignore[arg-type]
    turn = asyncio.run(
        orchestrator.answer(context, Auditor(audit, "req-1"), uuid.uuid4(), [], "q")
    )
    return turn, audit


def test_slow_tools_time_out() -> None:
    async def slow(context, args) -> ToolOutcome:
        await asyncio.sleep(1)
        return ToolOutcome("ok", {}, "never")

    turn, audit = run_turn(
        orchestrator_for(
            fake_tool(slow), ModelReply("", (call("probe", {}),)), ModelReply("x")
        )
    )

    assert turn.tool_calls[0].status == "timeout"
    assert audit.events[0].outcome == "error"


def test_transient_source_failures_are_retried_once() -> None:
    attempts = []

    async def flaky(context, args) -> ToolOutcome:
        attempts.append(1)
        if len(attempts) == 1:
            raise TicketProviderError("blip")
        return ToolOutcome("ok", {"fine": True}, "Worked")

    turn, _ = run_turn(
        orchestrator_for(
            fake_tool(flaky), ModelReply("", (call("probe", {}),)), ModelReply("x")
        )
    )

    assert turn.tool_calls[0].status == "ok"
    assert len(attempts) == 2


def test_persistent_source_failures_give_a_safe_error() -> None:
    async def broken(context, args) -> ToolOutcome:
        raise TicketProviderError("https://internal.example secret")

    model_replies = (ModelReply("", (call("probe", {}),)), ModelReply("x"))
    orchestrator = orchestrator_for(fake_tool(broken), *model_replies)
    turn, _ = run_turn(orchestrator)

    assert turn.tool_calls[0].status == "error"
    sent = orchestrator._model.requests[-1][0][-1].content  # type: ignore[attr-defined]
    assert "internal.example" not in sent


def test_tools_outside_the_users_roles_are_not_offered_or_run() -> None:
    ran = []

    async def privileged(context, args) -> ToolOutcome:
        ran.append(1)
        return ToolOutcome("ok", {}, "ran")

    orchestrator = orchestrator_for(
        fake_tool(privileged, roles=("managing_director",)),
        ModelReply("", (call("probe", {}),)),
        ModelReply("x"),
    )
    turn, audit = run_turn(orchestrator)

    assert orchestrator._model.requests[0][1] == []  # type: ignore[attr-defined]
    assert turn.tool_calls[0].status == "denied"
    assert ran == []
    assert audit.events[0].outcome == "denied"


def test_tool_names_do_not_share_a_leading_word() -> None:
    # Ollama silently drops tool calls when names share a prefix like "search_".
    from app.services.chat_tools import TOOLS

    first_words = [tool.name.split("_")[0] for tool in TOOLS]
    assert len(first_words) == len(set(first_words))


# --- Ollama adapter ------------------------------------------------------------------


def ollama(handler) -> OllamaChatModel:
    return OllamaChatModel(
        "http://ollama.test",
        "qwen2.5:3b",
        timeout_seconds=5,
        context_tokens=8192,
        temperature=0.1,
        transport=httpx.MockTransport(handler),
    )


def test_ollama_adapter_parses_tool_calls_and_sends_context_size() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "ticket_details",
                                "arguments": {"ticket_id": "INC-1"},
                            }
                        }
                    ],
                }
            },
        )

    reply = asyncio.run(
        ollama(handler).complete(
            [ModelMessage("user", "hi")],
            [ToolSpec("ticket_details", "d", {"type": "object"})],
        )
    )

    assert reply.tool_calls[0].name == "ticket_details"
    assert reply.tool_calls[0].arguments == {"ticket_id": "INC-1"}
    assert seen["options"]["num_ctx"] == 8192
    assert seen["stream"] is False
    assert seen["tools"][0]["function"]["name"] == "ticket_details"


def test_ollama_adapter_retries_server_errors_once() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"message": {"content": "hello"}})

    reply = asyncio.run(ollama(handler).complete([ModelMessage("user", "hi")], []))

    assert reply.content == "hello"
    assert len(calls) == 2


def test_ollama_adapter_reports_failures_as_model_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(ChatModelError):
        asyncio.run(ollama(handler).complete([ModelMessage("user", "hi")], []))
