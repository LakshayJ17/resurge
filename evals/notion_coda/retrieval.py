"""Benchmark report retrieval and answer generation on frozen public pages.

Run with the snapshot directory (report.json and pages.json) and a new output JSONL path.
Set FASTEMBED_CACHE_PATH to an existing embedding cache to avoid downloading the model.
"""
import asyncio
import csv
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from resurge.config import load_settings
from resurge.llm import free_gateway
from resurge.rag import index_run
from resurge.rag.answer import generate
from resurge.rag.embed import get_embedder
from resurge.rag.retrieve import retrieve
from resurge.rag.store import open_store
from resurge.schemas import ResearchReport


def normalize(text):
    return " ".join(text.casefold().replace("**", "").replace("’", "'").split())


async def run(snapshot, output):
    report_bytes = (snapshot / "report.json").read_bytes()
    report = ResearchReport.model_validate_json(report_bytes)
    facts = {f.id: f for f in report.facts}
    pages = json.loads((snapshot / "pages.json").read_text())
    with Path(__file__).with_name("questions.tsv").open() as fixture:
        questions = list(csv.DictReader(fixture, delimiter="\t"))
    # Fail before model calls if a gold passage is absent from its cited source.
    for case in questions:
        urls = facts[case["fact"]].source_urls
        assert any(normalize(case["source_passage"]) in normalize(p["text"])
                   for p in pages if p["url"] in urls or p["final_url"] in urls), case["id"]

    with tempfile.TemporaryDirectory() as temp, output.open("x") as log:
        work = Path(temp)
        settings = load_settings(home=work, data_dir=work / "data", reports_dir=work / "reports")
        os.environ["RESURGE_QDRANT_MODE"] = "local"
        settings.ensure_dirs()
        indexed = index_run(settings, report)
        print(f"Indexed {indexed['chunks']} chunks in {indexed['seconds']} seconds", flush=True)
        gateway = await free_gateway(settings, "eval-notion-coda")
        if gateway is None:
            raise RuntimeError("Configure a free model provider to run the answer evaluation.")
        embedder = get_embedder(settings)
        try:
            for case in questions:
                started = perf_counter()
                with open_store(settings, embedder.name) as store:
                    chunks = retrieve(store, embedder, report.run_id, case["question"]).chunks
                    backend = store.backend
                retrieved = perf_counter()
                result = await generate(gateway, case["question"], chunks, target=report.brief.target,
                                        competitors=[c.name for c in report.competitors], backend=backend)
                finished = perf_counter()
                fact = facts[case["fact"]]
                passage = normalize(case["source_passage"])

                def supports(item):
                    return item.get("url") in fact.source_urls and passage in normalize(item.get("quote") or "")

                row = {"id": case["id"], "run_id": report.run_id, "report_sha256": hashlib.sha256(report_bytes).hexdigest(),
                       "top5": [c["chunk_id"] for c in chunks[:5]], "top5_passage": any(supports(c) for c in chunks[:5]),
                       "citation_has_passage": any(supports(c) for c in result["citations"]),
                       "retrieval_s": round(retrieved - started, 3), "answer_s": round(finished - retrieved, 3),
                       "answer": result["answer"], "citations": result["citations"]}
                print(json.dumps(row, ensure_ascii=False), file=log, flush=True)
                print(case["id"], row["top5_passage"], row["citation_has_passage"], flush=True)
        finally:
            await gateway.aclose()
            gateway.storage.close()


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]), Path(sys.argv[2])))
