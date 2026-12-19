import asyncio
import json
import uuid

import pytest
from docx import Document
from openpyxl import Workbook

from app.core.development_identities import DEVELOPMENT_USERS
from app.domain.chat.model import ChatModelError, ModelMessage, ModelReply
from app.rag.chunking.chunker import _is_heading
from app.rag.parsers.docx import parse_docx
from app.rag.parsers.xlsx import parse_xlsx
from app.schemas.knowledge import (
    Citation,
    KnowledgeSearchResponse,
    KnowledgeSearchResult,
)
from app.services.audit import Auditor
from app.services.chat import ChatOrchestrator, TextDelta, ToolFinished
from app.services.chat_tools import SourceBook, ToolContext
from app.services.grounding import INSUFFICIENT, SOURCE_FAILURE, grounded_answer
from app.services.knowledge import KnowledgeUnavailable
from app.services.routing import choose_route
from tests.conftest import MemoryAuditRecorder


class StructuredModel:
    name = "structured-test"

    def __init__(self, *replies, log=None):
        self.replies = list(replies)
        self.log = log if log is not None else []

    async def complete_structured(self, messages, schema):
        self.log.append("model")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(json.dumps(reply) if not isinstance(reply, str) else reply)


def draft(text="Use NTP or PTP.", excerpt="Use NTP or PTP.", source="p1"):
    return {
        "answerable": True,
        "claims": [
            {"text": text, "supports": [{"evidence_id": source, "excerpt": excerpt}]}
        ],
    }


OK = {"supported": True, "complete": True, "consistent": True, "feedback": ""}
BAD = {**OK, "complete": False, "feedback": "PTP was omitted"}


class Knowledge:
    def __init__(self, log, empty=False, failure=False):
        self.log, self.empty, self.failure = log, empty, failure

    async def search(self, user, query, limit, snippet_length):
        self.log.append("search")
        if self.failure:
            raise KnowledgeUnavailable("offline")
        return KnowledgeSearchResponse(
            query=query,
            terms=[],
            results=[]
            if self.empty
            else [
                KnowledgeSearchResult(
                    citation=Citation(
                        document_id=uuid.uuid4(),
                        title="FortiOS Best Practices",
                        version=1,
                        page=9,
                        section="System time",
                    ),
                    snippet="Use NTP or PTP.",
                    text="Use NTP or PTP.",
                    score=1,
                    classification="public",
                )
            ],
        )


async def events(
    model, knowledge, question="Which protocols set FortiGate system time?", history=()
):
    orch = ChatOrchestrator(
        model,
        max_tool_rounds=4,
        tool_timeout_seconds=2,
        retrieval_first=True,
        evidence_validation=True,
    )
    context = ToolContext(DEVELOPMENT_USERS["nikunj"], None, knowledge, SourceBook())
    return [
        e
        async for e in orch.run(
            context,
            Auditor(MemoryAuditRecorder(), "test"),
            uuid.uuid4(),
            history,
            question,
        )
    ]


def test_search_happens_before_model_and_only_validated_answer_is_displayed():
    log = []
    result = asyncio.run(events(StructuredModel(draft(), OK, log=log), Knowledge(log)))
    assert log == ["search", "model", "model"]
    assert [e.text for e in result if isinstance(e, TextDelta)] == [
        "Use NTP or PTP. [1]"
    ]
    assert next(i for i, e in enumerate(result) if isinstance(e, ToolFinished)) < next(
        i for i, e in enumerate(result) if isinstance(e, TextDelta)
    )
    assert result[-1].turn.citations[0].page == 9
    assert result[-1].turn.rounds == 2


@pytest.mark.parametrize(
    "empty,failure,expected",
    [(True, False, INSUFFICIENT), (False, True, SOURCE_FAILURE)],
)
def test_empty_and_unavailable_sources_do_not_call_answer_model(
    empty, failure, expected
):
    log = []
    result = asyncio.run(
        events(StructuredModel(log=log), Knowledge(log, empty, failure))
    )
    assert "model" not in log
    assert result[-1].turn.content == expected


def test_incomplete_answer_is_corrected_before_display():
    model = StructuredModel(draft("Use NTP."), BAD, draft(), OK)
    result = asyncio.run(events(model, Knowledge([])))
    assert [e.text for e in result if isinstance(e, TextDelta)] == [
        "Use NTP or PTP. [1]"
    ]


@pytest.mark.parametrize("bad", [draft(source="p9"), draft(excerpt="invented quote")])
def test_unknown_sources_or_invented_excerpts_fail_closed(bad):
    model = StructuredModel(bad, bad)
    assert (
        asyncio.run(grounded_answer(model, "protocols?", {"p1": "Use NTP or PTP."}, []))
        == INSUFFICIENT
    )


def test_unsupported_claim_with_valid_excerpt_fails_semantic_validation():
    invalid = {
        **OK,
        "supported": False,
        "feedback": "Claim does not follow from excerpt",
    }
    model = StructuredModel(
        draft("Reboot every Monday."), invalid, draft("Reboot every Monday."), invalid
    )
    assert (
        asyncio.run(grounded_answer(model, "protocols?", {"p1": "Use NTP or PTP."}, []))
        == INSUFFICIENT
    )


@pytest.mark.parametrize(
    "outputs",
    [
        ("bad json", "bad json"),
        (draft(), ChatModelError("offline"), ChatModelError("offline")),
    ],
)
def test_malformed_output_or_validator_outage_never_releases_draft(outputs):
    assert (
        asyncio.run(
            grounded_answer(
                StructuredModel(*outputs), "protocols?", {"p1": "Use NTP or PTP."}, []
            )
        )
        == INSUFFICIENT
    )


def test_unresolved_followup_clarifies_without_searching():
    log = []
    result = asyncio.run(
        events(StructuredModel(log=log), Knowledge(log), "What is its timeout?")
    )
    assert result[-1].turn.diagnostics["route"] == "clarify"
    assert not log


def test_followup_router_receives_prior_source_metadata():
    class Model(StructuredModel):
        async def complete_structured(self, messages, schema):
            assert "System time" in messages[-1].content
            return await super().complete_structured(messages, schema)

    decision = {
        "route": "knowledge",
        "query": "FortiGate system time protocols",
        "clarification": "",
    }
    result = asyncio.run(
        choose_route(
            Model(decision),
            "What about its protocols?",
            [ModelMessage("user", "FortiGate time")],
            [{"section": "System time"}],
            [],
        )
    )
    assert result.query == decision["query"]


def test_explicit_ticket_change_stays_in_ticket_workflow():
    route = asyncio.run(
        choose_route(StructuredModel(), "Change INC-1035 priority to High", [], [], [])
    )
    assert route.route == "tickets"


def test_ambiguous_status_can_route_to_documents():
    decision = {
        "route": "knowledge",
        "query": "FortiGate interface status meaning",
        "clarification": "",
    }
    route = asyncio.run(
        choose_route(
            StructuredModel(decision), "What does interface status mean?", [], [], []
        )
    )
    assert route.route == "knowledge"


def test_docx_blank_cells_and_page_word(tmp_path):
    doc = Document()
    doc.add_paragraph("First ordinary paragraph.")
    doc.add_paragraph("This page is checked daily.")
    table = doc.add_table(rows=1, cols=3)
    for cell, text in zip(table.rows[0].cells, ["Router A", "", "10.0.0.2"]):
        cell.text = text
    path = tmp_path / "sample.docx"
    doc.save(path)
    pages = parse_docx(path)
    assert len(pages) == 1
    assert "Router A | | 10.0.0.2" in pages[0].text


def test_xlsx_blank_cells_and_uncached_formula_are_preserved(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Router A", None, "10.0.0.2"])
    ws.append(["Total", "=1+1", None])
    path = tmp_path / "sample.xlsx"
    wb.save(path)
    text = parse_xlsx(path)[0].text
    assert "Router A | | 10.0.0.2" in text
    assert "=1+1" in text


@pytest.mark.parametrize("line", ["TCP/443", "UDP/2055", "ESP(IP50)"])
def test_protocol_values_are_not_headings(line):
    assert not _is_heading(line)


@pytest.mark.parametrize(
    "policy,expected", [("hybrid", "A"), ("rerank", "C"), ("protected", "A")]
)
def test_ranking_policy_protects_first_hybrid_passage(policy, expected):
    from app.repositories.knowledge import MemoryDocumentRepository
    from app.services.knowledge import KnowledgeService
    from tests.unit.test_knowledge_service import StubEmbedder, StubStore, result

    rows = [
        result(str(uuid.uuid4()), title, 1, f"Distinct evidence for {title}")
        for title in ["A", "B", "C"]
    ]

    class Reverse:
        async def rerank(self, query, candidates):
            return list(reversed(candidates))

    service = KnowledgeService(
        StubStore(rows),
        StubEmbedder(),
        Reverse(),
        MemoryDocumentRepository(),
        ranking_policy=policy,
    )
    response = asyncio.run(service.search(DEVELOPMENT_USERS["nikunj"], "evidence", 2))
    assert response.results[0].citation.title == expected


def test_processing_version_changes_import_fingerprint(monkeypatch):
    from app.rag.ingestion import importer
    from app.rag.ingestion.manifest import read_manifest
    from tests.knowledge_fixtures import SAMPLES

    entry = read_manifest(SAMPLES)[0]
    old = importer._fingerprint(entry, "same bytes")
    monkeypatch.setattr(importer, "PROCESSING_VERSION", "next-processing")
    assert importer._fingerprint(entry, "same bytes") != old


def test_ollama_structured_call_sends_schema():
    import httpx

    from app.integrations.llm.ollama import OllamaChatModel

    def handle(request):
        body = json.loads(request.content)
        assert body["format"]["type"] == "object"
        assert body["stream"] is False
        assert "tools" not in body
        return httpx.Response(200, json={"message": {"content": '{"ok":true}'}})

    model = OllamaChatModel(
        "http://local",
        "test",
        timeout_seconds=2,
        context_tokens=8192,
        temperature=0,
        transport=httpx.MockTransport(handle),
    )
    reply = asyncio.run(
        model.complete_structured([ModelMessage("user", "check")], {"type": "object"})
    )
    assert json.loads(reply.content) == {"ok": True}


def test_dataset_has_fixed_stratified_split():
    from pathlib import Path

    cases = json.loads(Path("tests/evaluation/reliable_rag_cases.json").read_text())[
        "cases"
    ]
    assert len(cases) == 100
    assert len({c["id"] for c in cases}) == 100
    assert (
        len({(c["question"], json.dumps(c.get("history", []))) for c in cases}) == 100
    )
    assert sum(c["split"] == "development" for c in cases) == 60
    assert sum(c["split"] == "heldout" for c in cases) == 40


def test_table_extraction_uses_regions_once_and_keeps_order():
    from types import SimpleNamespace

    from app.rag.parsers.pdf import _extract_page_text

    class Region:
        def __init__(self, text):
            self.text = text

        def extract_text(self, **kwargs):
            assert kwargs["x_tolerance"] == 1
            return self.text

    class Page:
        bbox = (0, 0, 100, 100)

        def find_tables(self):
            return [
                SimpleNamespace(
                    bbox=(0, 30, 100, 70),
                    rows=[
                        SimpleNamespace(cells=[(0, 30, 100, 70)], bbox=(0, 30, 100, 70))
                    ],
                    extract=lambda **kwargs: [["NetFlow UDP 2055"]],
                )
            ]

        def crop(self, bbox):
            return Region("Introduction" if bbox[1] == 0 else "Conclusion")

    text = _extract_page_text(Page())
    assert text.count("2055") == 1
    assert text.index("Introduction") < text.index("2055") < text.index("Conclusion")


def test_mixed_round_reuses_completed_read_without_duplicate_progress():
    from collections import Counter
    from dataclasses import replace

    from app.services.chat import ToolStarted
    from app.services.chat_tools import TOOLS, ToolOutcome
    from tests.unit.test_chat import ScriptedModel, call

    counts = Counter()

    async def read(context, args):
        counts[args.query] += 1
        return ToolOutcome("ok", {"items": []}, "Read")

    tool = replace(next(t for t in TOOLS if t.name == "find_tickets"), run=read)
    model = ScriptedModel(
        ModelReply("", (call("find_tickets", {"query": "VPN"}),)),
        ModelReply(
            "",
            (
                call("find_tickets", {"query": "VPN", "limit": 8}),
                call("find_tickets", {"query": "fiber"}),
            ),
        ),
        ModelReply("Done."),
    )
    orch = ChatOrchestrator(model, [tool], max_tool_rounds=4, tool_timeout_seconds=2)
    ctx = ToolContext(DEVELOPMENT_USERS["nikunj"], object(), None, SourceBook())

    async def run():
        return [
            e
            async for e in orch.run(
                ctx,
                Auditor(MemoryAuditRecorder(), "test"),
                uuid.uuid4(),
                [],
                "Find tickets",
            )
        ]

    result = asyncio.run(run())
    assert counts == {"VPN": 1, "fiber": 1}
    assert len([e for e in result if isinstance(e, ToolStarted)]) == 2
