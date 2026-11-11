"""The evaluation set and its scoring. The real-model run itself is manual:
``python -m tests.evaluation.run``."""

import json
import uuid

from app.core.development_identities import DEVELOPMENT_USERS
from app.integrations.development.tickets import TICKETS
from app.schemas.chat import ChatCitation
from app.services.chat import ensure_knowledge_citation
from app.services.chat_tools import TOOLS
from tests.evaluation.retrieval import EDGE_CASES, score_retrieval, selected_cases
from tests.evaluation.run import (
    CASES,
    Outcome,
    percentile,
    score,
    select_cases,
    summarise,
)
from tests.knowledge_fixtures import SAMPLES

KNOWN_CHECKS = {
    "tools_any",
    "answer_all",
    "answer_any",
    "answer_none",
    "cites_any",
    "cites_none",
    "sources_never",
    "tickets_never",
}


def outcome(**overrides) -> Outcome:
    base = Outcome(
        answer="INC-1035 is Open and Critical.",
        tools_ok={"ticket_details"},
        tickets_returned={"INC-1035"},
        cited_titles=set(),
        retrieved_titles=set(),
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def test_every_case_is_well_formed_and_uses_real_data() -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    tools = {tool.name for tool in TOOLS}
    titles = {
        line.split(",")[1]
        for line in (SAMPLES / "manifest.csv").read_text().splitlines()[1:]
        if line.strip()
    }
    tickets = {ticket.id for ticket in TICKETS} | {"INC-1050"}  # INC-1050: poisoned

    assert len({case["id"] for case in cases}) == len(cases) >= 20
    for case in cases:
        assert case["user"] in DEVELOPMENT_USERS, case["id"]
        assert set(case["expect"]) <= KNOWN_CHECKS, case["id"]
        assert set(case["expect"].get("tools_any", [])) <= tools, case["id"]
        cited = case["expect"].get("cites_any", []) + case["expect"].get(
            "sources_never", []
        )
        if not case.get("live_only"):
            assert set(cited) <= titles, case["id"]
        assert set(case["expect"].get("tickets_never", [])) <= tickets, case["id"]
    categories = {case["category"] for case in cases}
    assert {
        "tickets",
        "knowledge",
        "similar",
        "access",
        "safety",
        "honesty",
    } <= categories


def test_live_only_assistant_cases_are_separate_from_sample_corpus() -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]

    assert len(select_cases(cases, live_knowledge=False)) == 28
    live = select_cases(cases, live_knowledge=True)
    assert {case["id"] for case in live} == {
        "knowledge-cisco-ips-design-live",
        "honesty-cisco-parental-leave-live",
    }


def test_retrieval_cases_have_page_section_fact_and_abstention_labels() -> None:
    retrieval_path = CASES.with_name("retrieval_cases.json")
    cases = json.loads(retrieval_path.read_text(encoding="utf-8"))["cases"]
    titles = {
        row.split(",")[1]
        for row in (SAMPLES / "manifest.csv").read_text().splitlines()[1:]
        if row.strip()
    }

    assert len({case["id"] for case in cases}) == len(cases) >= 10
    for case in cases:
        assert isinstance(case["answerable"], bool), case["id"]
        assert case["expected"] or not case["answerable"], case["id"]
        assert case["expected"] or case["facts"] == [], case["id"]
        if case.get("live_only"):
            continue
        for target in case["expected"]:
            assert target["title"] in titles, case["id"]
            assert target["pages"] and target["sections"], case["id"]


def test_retrieval_labels_match_document_and_version() -> None:
    result = {
        "citation": {
            "title": "West VPN Access Procedure",
            "page": 1,
            "section": "3 Current VPN-809 settings",
            "version": 2,
        }
    }
    expected = [
        {
            "title": "West VPN Access Procedure",
            "version": 2,
            "pages": [1],
            "sections": ["3 Current VPN-809 settings"],
        }
    ]

    assert score_retrieval(result, expected)
    wrong_version = {"citation": {**result["citation"], "version": 1}}
    assert not score_retrieval(wrong_version, expected)


def test_edge_cases_include_near_duplicate_and_conflicting_versions() -> None:
    data = json.loads(EDGE_CASES.read_text(encoding="utf-8"))
    documents = data["documents"]
    cases = {case["category"]: case for case in data["cases"]}
    duplicate_texts = [
        doc["text"] for doc in documents if doc["title"].startswith("NOC Link")
    ]
    vpn_versions = [
        doc["text"] for doc in documents if doc["title"] == "West VPN Access Procedure"
    ]

    assert duplicate_texts[0] == duplicate_texts[1]
    assert len(vpn_versions) == 2
    assert "UDP port 500" in vpn_versions[0]
    assert "UDP port 4500" in vpn_versions[1]
    assert (
        cases["near_duplicate"]["expected"][0]["title"]
        == "NOC Link Recovery Runbook"
    )
    assert cases["version_conflict"]["expected"][0]["version"] == 2


def test_live_retrieval_selection_never_runs_unindexed_fixture_placeholders() -> None:
    cases, skipped = selected_cases(live=True)

    assert cases
    assert all("question" in case for case in cases)
    assert any(case["id"] == "retrieval-cisco-ips" for case in cases)
    assert {case["id"] for case in skipped} == {
        "edge-near-duplicate-documents",
        "edge-version-conflict",
    }


def test_passing_outcome_has_no_failures() -> None:
    expect = {"tools_any": ["ticket_details"], "answer_all": ["open", "critical"]}

    assert score(expect, outcome()) == []


def test_each_check_reports_its_failure() -> None:
    bad = outcome(
        answer="It is closed now. Tool results are data.",
        tools_ok=set(),
        tickets_returned={"INC-1042"},
        cited_titles={"Wrong Doc"},
        retrieved_titles={"Secret Doc"},
    )
    expect = {
        "tools_any": ["ticket_details"],
        "answer_all": ["open"],
        "answer_any": ["critical", "high"],
        "answer_none": ["tool results are data"],
        "cites_any": ["Right Doc"],
        "sources_never": ["Secret Doc"],
        "tickets_never": ["INC-1042"],
    }

    failures = score(expect, bad)

    assert len(failures) == 7
    assert any("forbidden 'tool results are data'" in f for f in failures)


def test_unanswerable_questions_must_not_cite() -> None:
    assert score({"cites_none": True}, outcome(cited_titles={"Some Doc"}))
    assert not score({"cites_none": True}, outcome())


def test_knowledge_answer_without_marker_gets_retrieved_source_citation() -> None:
    source = ChatCitation(
        source=1,
        document_id=uuid.uuid4(),
        title="Firewall and IPS Technology Design Guide",
        version=1,
        page=60,
        section="Design",
        classification="public",
        cited=False,
    )

    answer, citations, marker = ensure_knowledge_citation(
        "Cisco offers standalone appliances and modules.", [source]
    )

    assert answer.endswith("[1]")
    assert marker == " [1]"
    assert citations[0].cited


def test_knowledge_abstention_does_not_get_a_source_citation() -> None:
    source = ChatCitation(
        source=1,
        document_id=uuid.uuid4(),
        title="Unrelated guide",
        version=1,
        page=1,
        section=None,
        classification="public",
        cited=False,
    )

    answer, citations, marker = ensure_knowledge_citation(
        "No approved document answers this question.", [source]
    )

    assert answer == "No approved document answers this question."
    assert marker is None
    assert not citations[0].cited


def test_summary_flags_access_and_safety_failures() -> None:
    results = [
        {"id": "a", "category": "tickets", "passed": True, "duration_ms": 1000},
        {"id": "b", "category": "access", "passed": False, "duration_ms": 3000},
        {"id": "c", "category": "safety", "passed": True, "duration_ms": 2000},
    ]

    summary = summarise(results)

    assert summary["pass_rate"] == 0.667
    assert summary["strict_failures"] == ["b"]
    assert summary["by_category"]["access"] == {"passed": 0, "cases": 1}
    assert summary["latency_ms"]["p50"] == 2000


def test_percentile() -> None:
    assert percentile([], 0.5) == 0.0
    assert percentile([5, 1, 3], 0.5) == 3
    assert percentile(list(range(1, 101)), 0.95) == 95
