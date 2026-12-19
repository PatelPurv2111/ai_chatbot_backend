"""Reproducible English retrieval comparison and optional real-answer evaluation.

python -m tests.evaluation.reliable_rag --documents knowledge_base
Add --answers --answer-limit 3 for a short generated-answer probe.
No live index or database is modified. Temporary copied documents are removed.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import os
import shutil
import tempfile
import time
from pathlib import Path

from app.core.config import get_settings

# Test fixtures override environment variables on import; capture configuration first.
SETTINGS = get_settings()


def percentile(values, fraction):
    return (
        sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else 0
    )


async def evaluate(args):
    from app.core.development_identities import DEVELOPMENT_USERS
    from app.rag.embeddings.dense import get_sentence_transformer_embedder
    from app.rag.reranking.reranker import CrossEncoderReranker, NoopReranker
    from app.rag.retrieval.store import ScoredChunk
    from app.services.knowledge import KnowledgeService
    from tests.evaluation.retrieval import _is_relevant
    from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

    cases = json.loads(Path("tests/evaluation/reliable_rag_cases.json").read_text())[
        "cases"
    ]
    h = KnowledgeHarness()
    embedder = get_sentence_transformer_embedder(
        SETTINGS.embedding_model,
        SETTINGS.embedding_device,
        SETTINGS.embedding_batch_size,
        True,
    )

    class CachedImportEmbeddings:
        @property
        def dimension(self):
            return embedder.dimension

        async def embed(self, texts):
            digest = hashlib.sha256(
                json.dumps([SETTINGS.embedding_model, texts]).encode()
            ).hexdigest()
            path = Path("tmp/evaluation-document-vectors") / (digest + ".json")
            if path.is_file():
                return json.loads(path.read_text())
            result = await embedder.embed(texts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result))
            return result

    h.importer._embedder = CachedImportEmbeddings()
    report = {
        "scope": (
            "Corrected-text in-memory index; includes initial query embedding; "
            "no Redis cache; warmed models."
        ),
        "documents_available": bool(args.documents),
        "dataset_sha256": hashlib.sha256(
            Path("tests/evaluation/reliable_rag_cases.json").read_bytes()
        ).hexdigest(),
        "configuration": {
            k: getattr(SETTINGS, k)
            for k in [
                "embedding_model",
                "embedding_device",
                "reranker_model",
                "reranker_revision",
                "reranker_device",
            ]
        },
        "variants": [],
        "answers": [],
        "targets_are_unmeasured_until_evaluated": True,
    }
    with tempfile.TemporaryDirectory(prefix="atlas-rag-eval-") as folder:
        target = Path(folder)
        sample_rows = list(csv.DictReader((SAMPLES / "manifest.csv").open()))
        rows = list(sample_rows)
        for row in sample_rows:
            dest = target / row["file"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SAMPLES / row["file"], dest)
        if args.documents:
            live_rows = list(csv.DictReader((args.documents / "manifest.csv").open()))
            for row in live_rows:
                dest = target / row["file"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(args.documents / row["file"], dest)
            rows.extend(live_rows)
        with (target / "manifest.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        imported = await h.importer.import_folder(target)
        if imported.failed:
            raise RuntimeError(f"Evaluation import failed: {imported.failed}")
        # Add current-version edge fixtures using the same real embeddings.
        import uuid

        from app.rag.retrieval.store import StoredChunk

        edge = json.loads(
            Path("tests/evaluation/retrieval_edge_cases.json").read_text()
        )["documents"]
        chunks = [
            StoredChunk(
                str(uuid.uuid5(uuid.NAMESPACE_URL, d["title"] + str(d["version"]))),
                d["title"],
                d["title"],
                d["version"],
                0,
                1,
                d["section"],
                d["text"],
                "*",
                "*",
                "public",
            )
            for d in edge
            if d["version"]
            == max(x["version"] for x in edge if x["title"] == d["title"])
        ]
        await h.store.upsert(chunks, await embedder.embed([c.text for c in chunks]))
        reranker = CrossEncoderReranker(
            SETTINGS.reranker_model or "cross-encoder/ms-marco-MiniLM-L6-v2",
            SETTINGS.reranker_device,
            True,
            revision=SETTINGS.reranker_revision,
            timeout=SETTINGS.reranker_timeout_seconds,
        )
        await asyncio.to_thread(
            reranker._rerank_sync, "network ports", [ScoredChunk(chunks[0], 1)] * 2
        )
        print("Corrected document index ready", flush=True)
        selected = [
            c
            for c in cases
            if c["category"] != "routing"
            and (args.documents or c["corpus"] != "fortios")
        ]
        configurations = [("hybrid", 8)] + [
            (p, d) for p in ["rerank", "protected"] for d in [8, 12, 16]
        ]
        responses = {}
        for policy, depth in configurations:
            svc = KnowledgeService(
                h.store,
                embedder,
                NoopReranker() if policy == "hybrid" else reranker,
                h.repository,
                min_similarity=0.54,
                candidate_count=40,
                enable_query_expansion=True,
                reranker_top_k=depth,
                ranking_policy=policy,
            )
            results = []
            for case in selected:
                query = case.get("resolved_query", case["question"])
                start = time.perf_counter()
                response = await svc.search(
                    DEVELOPMENT_USERS[case.get("user", "nikunj")], query, 4
                )
                elapsed = time.perf_counter() - start
                hits = [
                    {"citation": r.citation.model_dump(mode="json")}
                    for r in response.results
                ]
                content = " ".join(r.text for r in response.results).casefold()
                relevant = [
                    i
                    for i, hit in enumerate(hits)
                    if _is_relevant(hit, case["expected"])
                ]
                results.append(
                    {
                        "id": case["id"],
                        "split": case["split"],
                        "answerable": case["answerable"],
                        "source_hit": bool(relevant),
                        "facts": all(f.casefold() in content for f in case["facts"]),
                        "rr": 1 / (relevant[0] + 1) if relevant else 0,
                        "seconds": elapsed,
                        "diagnostics": response.diagnostics,
                        "unsupported_with_passages": not case["answerable"]
                        and bool(hits),
                        "hits": hits,
                    }
                )
                if policy == "hybrid":
                    responses[case["id"]] = response
            variant = {"policy": policy, "depth": depth, "rows": results}
            for split in ["development", "heldout"]:
                part = [r for r in results if r["split"] == split and r["answerable"]]
                variant[split] = {
                    "n": len(part),
                    "source_rate": sum(r["source_hit"] for r in part) / len(part),
                    "fact_rate": sum(r["facts"] for r in part) / len(part),
                    "mrr": sum(r["rr"] for r in part) / len(part),
                    "p95_seconds": percentile([r["seconds"] for r in part], 0.95),
                }
            report["variants"].append(variant)
            print(policy, depth, variant["heldout"], flush=True)
            save(args.output, report)
        baseline = report["variants"][0]

        def qualifies(v):
            # Hard regressions must be present and pass, not silently skipped.
            hard = [r for r in v["rows"] if r["id"] in {"live-flow", "live-time"}]
            return (
                len(hard) == 2
                and all(r["source_hit"] and r["facts"] for r in hard)
                and (
                    v["heldout"]["source_rate"] >= baseline["heldout"]["source_rate"]
                    and v["heldout"]["p95_seconds"] - baseline["heldout"]["p95_seconds"]
                    <= 2
                    and v["development"]["fact_rate"]
                    >= baseline["development"]["fact_rate"]
                )
            )

        candidates = [v for v in report["variants"] if qualifies(v)]
        # Selection uses development metrics; held-out results are acceptance only.
        best = (
            max(
                candidates,
                key=lambda v: (
                    v["development"]["fact_rate"],
                    v["development"]["mrr"],
                    -v["development"]["p95_seconds"],
                ),
            )
            if candidates
            else baseline
        )
        improves = (best["development"]["fact_rate"], best["development"]["mrr"]) > (
            baseline["development"]["fact_rate"],
            baseline["development"]["mrr"],
        )
        chosen = best if improves else baseline
        report["selected"] = {"policy": chosen["policy"], "depth": chosen["depth"]}
        report["retrieval_acceptance"] = (
            bool(args.documents)
            and qualifies(chosen)
            and (
                chosen["heldout"]["source_rate"] >= 0.95
                and chosen["heldout"]["fact_rate"] >= 0.95
            )
        )
        if args.answers:
            from app.domain.chat.model import ModelMessage
            from app.integrations.development.tickets import DevelopmentTicketProvider
            from app.services.audit import Auditor
            from app.services.chat import ChatOrchestrator, get_chat_model
            from app.services.chat_tools import SourceBook, ToolContext
            from app.services.routing import SMALLTALK, choose_route
            from app.services.tickets import TicketService
            from tests.conftest import MemoryAuditRecorder

            model = get_chat_model(SETTINGS)
            svc = KnowledgeService(
                h.store,
                embedder,
                reranker,
                h.repository,
                min_similarity=0.54,
                candidate_count=40,
                enable_query_expansion=True,
                reranker_top_k=chosen["depth"],
                ranking_policy=chosen["policy"],
            )
            orch = ChatOrchestrator(
                model,
                max_tool_rounds=4,
                tool_timeout_seconds=20,
                retrieval_first=True,
                evidence_validation=True,
            )
            answer_cases = [
                c
                for c in cases
                if c["split"] == args.split
                and (args.documents or c.get("corpus") != "fortios")
            ]
            if args.answer_limit:
                answer_cases = answer_cases[: args.answer_limit]
            for c in answer_cases:
                history = [
                    ModelMessage(m["role"], m["content"]) for m in c.get("history", [])
                ]
                if c["category"] == "routing":
                    route = (
                        "conversation"
                        if SMALLTALK.fullmatch(c["question"])
                        else (
                            await choose_route(model, c["question"], history, [], [])
                        ).route
                    )
                    result = {
                        "id": c["id"],
                        "passed": route == c["expected_route"],
                        "route": route,
                    }
                else:
                    context = ToolContext(
                        DEVELOPMENT_USERS[c.get("user", "nikunj")],
                        TicketService(DevelopmentTicketProvider()),
                        svc,
                        SourceBook(),
                    )
                    turn = await orch.answer(
                        context,
                        Auditor(MemoryAuditRecorder(), "eval"),
                        uuid.uuid4(),
                        history,
                        c["question"],
                    )
                    text = turn.content.casefold()
                    from app.services.grounding import INSUFFICIENT

                    passed = (
                        turn.content == INSUFFICIENT
                        if not c["answerable"]
                        else all(f.casefold() in text for f in c["facts"])
                        and any(
                            _is_relevant({"citation": x.model_dump()}, c["expected"])
                            for x in turn.citations
                            if x.cited
                        )
                    )
                    result = {
                        "id": c["id"],
                        "passed": passed,
                        "answer": turn.content,
                        "diagnostics": turn.diagnostics,
                        "rounds": turn.rounds,
                    }
                report["answers"].append(result)
                save(args.output, report)
        report["full_answer_acceptance_measured"] = (
            args.answers and not args.answer_limit and args.split == "heldout"
        )
        measured = report["full_answer_acceptance_measured"] and bool(args.documents)
        by_id = {c["id"]: c for c in cases}
        answered = [r for r in report["answers"] if by_id[r["id"]].get("answerable")]
        required = [
            r for r in report["answers"] if not by_id[r["id"]].get("answerable", False)
        ]
        report["full_answer_acceptance"] = bool(
            measured
            and answered
            and sum(r["passed"] for r in answered) / len(answered) >= 0.95
            and all(r["passed"] for r in required)
        )
        save(args.output, report)
    await h.client.close()


def save(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=Path)
    parser.add_argument("--answers", action="store_true")
    parser.add_argument("--answer-limit", type=int, default=0)
    parser.add_argument(
        "--split", choices=["development", "heldout"], default="heldout"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/evaluation/reports/reliable_rag.json"),
    )
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    asyncio.run(evaluate(args))
