"""The evaluation set and its scoring. The real-model run itself is manual:
``python -m tests.evaluation.run``."""

import json

from app.core.development_identities import DEVELOPMENT_USERS
from app.integrations.development.tickets import TICKETS
from app.services.chat_tools import TOOLS
from tests.evaluation.run import CASES, Outcome, percentile, score, summarise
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
