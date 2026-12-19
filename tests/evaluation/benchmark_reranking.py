"""Compare rerankers on fixed sample documents with real BGE-M3 embeddings."""

import argparse
import asyncio
import json
import time
import uuid
from pathlib import Path

from app.core.development_identities import DEVELOPMENT_USERS
from app.rag.embeddings.dense import get_sentence_transformer_embedder
from app.rag.reranking.reranker import CrossEncoderReranker, NoopReranker
from app.rag.retrieval.store import StoredChunk
from app.services.knowledge import KnowledgeService
from tests.evaluation.retrieval import _is_relevant
from tests.knowledge_fixtures import SAMPLES, KnowledgeHarness

REVISIONS = {
    "english": "233902d25c440f23af6f7d6e94d2946bac0bee0a",
    "multilingual": "1427fd652930e4ba29e8149678df786c240d8825",
}

MODELS = [
    ("baseline", None),
    ("english", "cross-encoder/ms-marco-MiniLM-L6-v2"),
    ("multilingual", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"),
]


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="tests/evaluation/reranking_benchmark.json")
    parser.add_argument("--bge-revision")
    parser.add_argument("--only")
    args = parser.parse_args()
    if args.bge_revision:
        MODELS.append(("bge", "BAAI/bge-reranker-v2-m3"))
        REVISIONS["bge"] = args.bge_revision
    cases = json.loads(Path("tests/evaluation/reranking_cases.json").read_text())[
        "cases"
    ]
    if args.only:
        cases = [c for c in cases if c["id"] == args.only]
    harness = KnowledgeHarness()
    embedder = get_sentence_transformer_embedder("BAAI/bge-m3", "cpu", 4, True)
    harness.importer._embedder = embedder
    harness.embedder = embedder
    started = time.perf_counter()
    await harness.importer.import_folder(SAMPLES)
    edge = json.loads(Path("tests/evaluation/retrieval_edge_cases.json").read_text())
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
        for d in edge["documents"]
        if d["version"]
        == max(x["version"] for x in edge["documents"] if x["title"] == d["title"])
    ]
    await harness.store.upsert(chunks, await embedder.embed([c.text for c in chunks]))
    print("Real embedding index ready", flush=True)
    queries = [c.get("resolved_query", c["question"]) for c in cases]
    vectors = await embedder.embed(queries)
    report = {"index_seconds": time.perf_counter() - started, "models": []}
    for label, model in MODELS:
        reranker = (
            CrossEncoderReranker(
                model, "cpu", True, revision=REVISIONS[label], timeout=120
            )
            if model
            else NoopReranker()
        )
        if model:
            from app.rag.retrieval.store import ScoredChunk

            await asyncio.to_thread(
                reranker._rerank_sync, "VPN", [ScoredChunk(chunks[0], 1.0)] * 2
            )
        for depth in [8] if args.only else ([12] if model is None else [8, 12, 16, 20]):
            service = KnowledgeService(
                harness.store,
                embedder,
                reranker,
                harness.repository,
                min_similarity=0.54,
                candidate_count=40,
                enable_query_expansion=True,
                reranker_top_k=depth,
            )
            rows = []
            for c, q, dense in zip(cases, queries, vectors, strict=True):
                start = time.perf_counter()
                response = await service.search(
                    DEVELOPMENT_USERS[c.get("user", "nikunj")], q, 4, dense=dense
                )
                hits = [{"citation": r.citation.model_dump()} for r in response.results]
                relevant = (
                    any(_is_relevant(h, c["expected"]) for h in hits)
                    if c["answerable"]
                    else not hits
                )
                forbidden = c.get("forbidden_titles", [])
                if c["category"] == "access":
                    relevant = all(
                        r.citation.title not in forbidden for r in response.results
                    )
                reciprocal_rank = next(
                    (
                        1 / (i + 1)
                        for i, hit in enumerate(hits)
                        if _is_relevant(hit, c["expected"])
                    ),
                    0.0,
                )
                text = " ".join(r.text for r in response.results).casefold()
                rows.append(
                    {
                        "id": c["id"],
                        "category": c["category"],
                        "passed": relevant,
                        "reciprocal_rank": reciprocal_rank,
                        "titles": [r.citation.title for r in response.results],
                        "facts": all(f.casefold() in text for f in c.get("facts", [])),
                        "seconds": time.perf_counter() - start,
                    }
                )
            durations = sorted(r["seconds"] for r in (rows[1:] or rows))
            report["models"].append(
                {
                    "model": model,
                    "depth": depth,
                    "pass_rate": sum(r["passed"] for r in rows) / len(rows),
                    "p95_search_seconds": durations[int(0.95 * (len(durations) - 1))],
                    "first_search_seconds": rows[0]["seconds"],
                    "cases": rows,
                }
            )
            Path(args.output).write_text(json.dumps(report, indent=2))
            print(label, depth, report["models"][-1]["pass_rate"], flush=True)
            if model and report["models"][-1]["p95_search_seconds"] > 2:
                break
    await harness.client.close()


if __name__ == "__main__":
    asyncio.run(main())
