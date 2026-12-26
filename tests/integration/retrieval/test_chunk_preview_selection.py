"""A navigation summary must never replace the original in a citation."""

import json
from pathlib import Path

from flight_baggage_agent.application.ports.retriever import CandidateThresholds, SearchOptions
from flight_baggage_agent.application.queries.agent_sources import Sources
from flight_baggage_agent.application.queries.agent_tools import Read, Research
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex

DATA = Path(__file__).resolve().parents[3] / "data"


def test_full_summaries_survive_large_results_and_only_originals_are_cited():
    retriever = KnowledgeRetriever.from_paths(
        catalog_path=DATA / "raw/catalog.json",
        chunks_path=DATA / "processed/chunks.jsonl",
        bm25_path=DATA / "indexes/bm25_v0.json",
    )
    question = "Mang thức ăn lên máy bay để dùng trong chuyến bay có điều kiện gì?"
    adapter = KnowledgeRetrievalAdapter(retriever)
    adapter.semantic_index = SemanticIndex.load(DATA, dense=False, questions=False)
    sources = Sources(
        adapter, Trip(), 1, None,
        question=question, document_context=False,
        options=SearchOptions.profile("v2", thresholds=CandidateThresholds(min_bm25=0.01)),
    )
    result = sources.search(Research(questions=[question, "foods for on-board consumption"]))
    rows = [row for row in result["candidates"] if row["ref"].startswith("C")]
    assert all(r["navigation_only"] for r in result["candidates"] if r["ref"] in sources.guides)
    assert len(rows) > 300
    items = json.loads((DATA / "processed/chunk_previews.json").read_bytes())["items"]
    for row in rows:
        cid = sources.candidates[row["ref"]].hit.chunk_id
        assert row["summary"] == items[cid]["summary"]
    selected = next(row for row in rows if len(row["summary"]) > 128)
    ref = selected["ref"]
    original = sources.candidates[ref].hit
    assert not sources.refs
    opened = sources.read(Read(refs=[ref]), offered={ref})
    assert opened["matches"][0]["text"] == retriever.chunks_by_id[original.chunk_id].text
    assert opened["matches"][0]["text"] != selected["summary"]
    assert sources.refs[ref].chunk_id == original.chunk_id
