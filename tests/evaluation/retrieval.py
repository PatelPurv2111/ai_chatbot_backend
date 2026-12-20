"""Measure document retrieval against page-labeled knowledge questions.

python -m tests.evaluation.retrieval                 # deterministic sample corpus
python -m tests.evaluation.retrieval --live  # configured Qdrant + embeddings
"""

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CASES = HERE / "retrieval_cases.json"
EDGE_CASES = HERE / "retrieval_edge_cases.json"
REPORTS = HERE / "reports"


def _is_relevant(result: dict[str, Any], expected: list[dict[str, Any]]) -> bool:
    citation = result["citation"]
    return any(
        citation["title"] == label["title"]
        and citation["page"] in label["pages"]
        and ("version" not in label or citation["version"] == label["version"])
        and (not label.get("sections") or citation["section"] in label["sections"])
        for label in expected
    )


def score_retrieval(result: dict[str, Any], expected: list[dict[str, Any]]) -> bool:
    return _is_relevant(result, expected)


def _percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))
    return ordered[index]


def _recall_at_10(
    hits: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> float | None:
    locations = [(label, page) for label in expected for page in label["pages"]]
    if not locations:
        return None
    found = sum(
        any(
            _is_relevant(
                {"citation": hit},
                [{**label, "pages": [page]}],
            )
            for hit in hits[:10]
        )
        for label, page in locations
    )
    return round(found / len(locations), 3)


def selected_cases(live: bool) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    base_cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    edge_cases = json.loads(EDGE_CASES.read_text(encoding="utf-8"))["cases"]
    if live:
        selected = [
            case
            for case in base_cases
            if case.get("live_only") or not case["answerable"]
        ]
        skipped = [
            {"id": case["id"], "skipped": "synthetic fixture; not in live index"}
            for case in edge_cases
        ]
        return selected, skipped
    return base_cases + edge_cases, []


async def evaluate(
    live: bool,
    *,
    reranker_model: str | None = None,
    no_reranker: bool = False,
    candidate_count: int | None = None,
    min_similarity: float | None = None,
    output_dir: Path = REPORTS,
) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.core.development_identities import DEVELOPMENT_USERS
    from app.rag.retrieval.store import StoredChunk

    if reranker_model is not None:
        os.environ["RERANKER_MODEL"] = reranker_model
    elif no_reranker:
        os.environ["RERANKER_MODEL"] = ""
    if candidate_count is not None:
        os.environ["KNOWLEDGE_CANDIDATE_COUNT"] = str(candidate_count)
    if min_similarity is not None:
        os.environ["KNOWLEDGE_MIN_SIMILARITY"] = str(min_similarity)
    get_settings.cache_clear()

    if live:
        from tests.evaluation.run import _services

        knowledge, _ = await _services(True)
        questions, skipped_cases = selected_cases(True)
    else:
        from app.services.knowledge import KnowledgeService, get_reranker
        from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

        harness = KnowledgeHarness()
        await harness.importer.import_folder(SAMPLES)
        edge_data = json.loads(EDGE_CASES.read_text(encoding="utf-8"))
        chunks = [
            StoredChunk(
                document_id=str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"phase1:{doc['title']}:{doc['version']}",
                    )
                ),
                document_key=f"phase1:{doc['title']}:{doc['version']}",
                title=doc["title"],
                version=doc["version"],
                chunk_index=0,
                page=1,
                section=doc["section"],
                text=doc["text"],
                customer_id="*",
                site_id="*",
                classification="public",
            )
            for doc in edge_data["documents"]
        ]
        vectors = await harness.embedder.embed([chunk.text for chunk in chunks])
        await harness.store.upsert(chunks, vectors)
        knowledge = KnowledgeService(
            harness.store,
            harness.embedder,
            get_reranker(get_settings()),
            harness.repository,
            min_similarity if min_similarity is not None else 0.15,
            candidate_count=get_settings().knowledge_candidate_count,
            enable_query_expansion=get_settings().knowledge_query_expansion,
            reranker_top_k=get_settings().reranker_top_k,
        )
        questions, skipped_cases = selected_cases(False)
    warmup_ms = None
    if live and questions:
        warmup_started = time.perf_counter()
        await knowledge.search(
            DEVELOPMENT_USERS["nikunj"], questions[0]["question"], limit=10
        )
        warmup_ms = round((time.perf_counter() - warmup_started) * 1000)

    results = list(skipped_cases)
    latencies = []
    for case in questions:
        if case.get("live_only") and not live:
            results.append({"id": case["id"], "skipped": "requires --live"})
            continue
        search_started = time.perf_counter()
        response = await knowledge.search(
            DEVELOPMENT_USERS["nikunj"], case["question"], limit=10
        )
        duration_ms = round((time.perf_counter() - search_started) * 1000)
        latencies.append(duration_ms)
        hits = [
            {
                "title": item.citation.title,
                "page": item.citation.page,
                "section": item.citation.section,
                "version": item.citation.version,
                "score": item.score,
                "dense_similarity": item.dense_similarity,
                "snippet": item.snippet,
            }
            for item in response.results
        ]
        expected = case["expected"]
        relevant_at_5 = sum(
            _is_relevant({"citation": hit}, expected) for hit in hits[:5]
        )
        facts = case.get("facts", [])
        relevant_text = " ".join(
            item.text
            for item in response.results
            if _is_relevant(
                {
                    "citation": {
                        "title": item.citation.title,
                        "page": item.citation.page,
                        "section": item.citation.section,
                        "version": item.citation.version,
                    }
                },
                expected,
            )
        ).casefold()
        results.append(
            {
                "id": case["id"],
                "question": case["question"],
                "answerable": case["answerable"],
                "expected": expected,
                "top_10": hits,
                "duration_ms": duration_ms,
                "recall_at_10": _recall_at_10(hits, expected),
                "precision_at_5": round(relevant_at_5 / 5, 3) if expected else None,
                "facts_present": [
                    fact for fact in facts if fact.casefold() in relevant_text
                ],
                "facts_recall": round(
                    sum(fact.casefold() in relevant_text for fact in facts)
                    / len(facts),
                    3,
                )
                if facts
                else None,
                "empty_for_unanswerable": not hits if not expected else None,
            }
        )

    measured = [item for item in results if "recall_at_10" in item]
    answerable = [item for item in measured if item["answerable"]]
    no_answer = [item for item in measured if not item["answerable"]]
    summary = {
        "cases": len(measured),
        "skipped": sum("skipped" in item for item in results),
        "answerable_cases": len(answerable),
        "recall_at_10": round(
            sum(item["recall_at_10"] for item in answerable) / len(answerable), 3
        )
        if answerable
        else 0.0,
        "precision_at_5": round(
            sum(item["precision_at_5"] for item in answerable) / len(answerable), 3
        )
        if answerable
        else 0.0,
        "key_fact_recall": round(
            sum(item["facts_recall"] for item in answerable) / len(answerable), 3
        )
        if answerable
        else 0.0,
        "unanswerable_cases": len(no_answer),
        "unanswerable_empty_rate": round(
            sum(item["empty_for_unanswerable"] for item in no_answer) / len(no_answer),
            3,
        )
        if no_answer
        else None,
        "retrieval_latency_ms": {
            "p50": _percentile(latencies, 0.5),
            "p95": _percentile(latencies, 0.95),
            "max": max(latencies, default=0),
        },
        "warmup_ms": warmup_ms,
    }
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "corpus": "live-index"
        if live
        else "fixed-fictional-samples-plus-edge-fixtures",
        "settings": {
            "reranker_model": get_settings().reranker_model or None,
            "candidate_count": get_settings().knowledge_candidate_count,
            "min_similarity": get_settings().knowledge_min_similarity,
        },
        "summary": summary,
        "results": results,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{datetime.now(UTC):%Y%m%d-%H%M%S-%f}-retrieval.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["report_path"] = str(path)
    return report


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--live", action="store_true", help="use configured live services"
    )
    reranker = parser.add_mutually_exclusive_group()
    reranker.add_argument(
        "--reranker-model",
        help=(
            "locally cached CrossEncoder model, e.g. "
            "cross-encoder/ms-marco-MiniLM-L6-v2"
        ),
    )
    reranker.add_argument(
        "--no-reranker", action="store_true", help="force RRF-only ranking"
    )
    parser.add_argument("--candidate-count", type=int, help="retrieval pool size")
    thresholds = parser.add_mutually_exclusive_group()
    thresholds.add_argument(
        "--min-similarity", type=float, help="minimum dense cosine similarity"
    )
    thresholds.add_argument(
        "--sweep-similarity",
        type=float,
        nargs="+",
        metavar="THRESHOLD",
        help="run the same labelled queries at several dense cutoffs",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPORTS,
        help="report directory (default: tests/evaluation/reports)",
    )
    args = parser.parse_args(argv)
    selected_thresholds = args.sweep_similarity or [args.min_similarity]
    if any(value is not None and not 0 <= value <= 1 for value in selected_thresholds):
        parser.error("similarity thresholds must be between 0 and 1")
    if args.candidate_count is not None and args.candidate_count < 1:
        parser.error("candidate count must be at least 1")

    summaries = []
    for threshold in selected_thresholds:
        report = await evaluate(
            args.live,
            reranker_model=args.reranker_model,
            no_reranker=args.no_reranker,
            candidate_count=args.candidate_count,
            min_similarity=threshold,
            output_dir=args.output_dir,
        )
        summaries.append(
            {
                "min_similarity": report["settings"]["min_similarity"],
                "summary": report["summary"],
                "report": report["report_path"],
            }
        )
    print(json.dumps(summaries, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
