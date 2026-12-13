"""Compare the two fallback extractors on identical saved evidence.

Pass the snapshot directory and a new JSONL output path. Each pair uses the
production extraction and validation path with a single model and one schema attempt.
"""
import asyncio
import csv
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from resurge.agents.fact_extractor import FactExtractor
from resurge.agents.research_agent import ResearchTools
from resurge.budget import Budget
from resurge.config import load_settings
from resurge.events import EventBus
from resurge.llm import LLMGateway, Registry
from resurge.pipeline.context import RunContext
from resurge.schemas import Competitor, Page, ResearchQuestion, ResearchReport
from resurge.security import make_nonce
from resurge.storage import Storage
from resurge.text import BM25, GroundingIndex
from retrieval import normalize

MODELS = ("gemini/gemma-4-31b-it", "groq/openai/gpt-oss-20b")
# Group related questions the way a researcher would, without passing expected answers to the model.
BATCHES = (("01", "02", "03"), ("04", "05", "06"), ("07", "08", "09", "10"),
           ("11", "12", "13"), ("14",), ("15", "16"), ("17", "18"), ("19", "20"))


class FirstAttempt(LLMGateway):
    async def complete_json(self, **kwargs):
        return await super().complete_json(**{**kwargs, "max_attempts": 1, "use_cache": False})


async def run(snapshot, output):
    report = ResearchReport.model_validate_json((snapshot / "report.json").read_text())
    run_date = datetime.strptime(report.run_id[:8], "%Y%m%d").date().isoformat()
    facts = {f.id: f for f in report.facts}
    pages = [Page.model_validate(p) for p in json.loads((snapshot / "pages.json").read_text())]
    with Path(__file__).with_name("questions.tsv").open() as fixture:
        cases = {r["id"]: r for r in csv.DictReader(fixture, delimiter="\t")}
    with tempfile.TemporaryDirectory() as temp, output.open("x") as log:
        work = Path(temp)
        settings = load_settings(home=work, data_dir=work / "data", reports_dir=work / "reports",
                                 use_cache=False, learning_enabled=False)
        settings.ensure_dirs()
        gateways = {}
        for mid in MODELS:
            registry = Registry.load(settings.models_file)
            registry.models = {mid: registry.models[mid]}
            storage = Storage(work / (mid.split("/")[0] + ".db"))
            gateways[mid] = FirstAttempt(registry, storage, settings, run_id="eval-extraction")
        try:
            for batch_num, ids in enumerate(BATCHES):
                gold = [facts[cases[i]["fact"]] for i in ids]
                subject = Competitor(name=gold[0].competitor)
                urls = {u for f in gold for u in f.source_urls}
                selected = [p for p in pages if p.url in urls or p.final_url in urls]
                assert selected and all(f.competitor == subject.name for f in gold)
                questions = [ResearchQuestion(id="Q"+i, competitor=subject.name, dimension=f.dimension,
                                              question=cases[i]["question"]) for i, f in zip(ids, gold)]
                nonce = make_nonce()
                order = MODELS if batch_num % 2 == 0 else MODELS[::-1]
                for mid in order:
                    gw = gateways[mid]
                    ctx = RunContext(run_id="eval-extraction", brief=report.brief, settings=settings, storage=gw.storage,
                                     registry=gw.registry, llm=gw, search=None, fetcher=None, events=EventBus(), budget=Budget(),
                                     today=run_date)
                    ctx.official_domains = {"Notion": "notion.com", "Coda": "coda.io"}
                    ctx.target_subject = Competitor(name=report.brief.target)
                    tools = ResearchTools(ctx)
                    pool = [e for p in selected for e in tools._page_to_evidence(subject, p, None)]
                    index = {e.id: GroundingIndex(e.text) for e in pool}
                    by_id = {e.id: e for e in pool}
                    bm = BM25([e.text for e in pool])
                    start = perf_counter()
                    # The nonce stays unpredictable to the saved evidence, but is identical within a trial pair.
                    with patch("resurge.agents.fact_extractor.make_nonce", return_value=nonce):
                        extracted = await FactExtractor(ctx).extract(subject, questions, pool, bm, index)
                    elapsed = perf_counter() - start
                    rows = []
                    for f in extracted:
                        quote = normalize(f.quote or "")
                        exact = bool(quote) and any(quote in normalize(by_id[eid].text) for eid in f.evidence_ids)
                        rows.append({"claim": f.claim, "quote": f.quote, "url": f.source_urls, "exact": exact,
                                     "grounded": f.grounded})
                    result = {"questions": list(ids), "model": mid, "seconds": round(elapsed, 3),
                              "valid": not ctx.errors, "errors": ctx.errors, "facts": rows}
                    print(json.dumps(result, ensure_ascii=False), file=log, flush=True)
                    print(ids[0], mid, round(elapsed, 1), "valid" if not ctx.errors else "failed",
                          len(rows), "facts", flush=True)
        finally:
            for gw in gateways.values():
                await gw.aclose()
                gw.storage.close()


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]), Path(sys.argv[2])))
