"""Exercise the actual guides and indexes with no network or chat charges."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import numpy as np
import pytest
from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent
from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.ports.retriever import SearchOptions
from flight_baggage_agent.application.queries.agent_sources import Sources
from flight_baggage_agent.application.queries.agent_tools import Query, Read
from flight_baggage_agent.application.queries.reader_navigation import ReaderNavigation
from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.openrouter_encoder import OpenRouterEncoder
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever, RetrievalQuery
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex

DATA = Path(__file__).resolve().parents[3] / "data"
SID = "vn-bca-tt-14-2026-avsec"
TEXT = "Điều 49 mang chất lỏng chuyến bay quốc tế"
ARGS = dict(query=TEXT, scope="regulation", country="VN", baggage_type="cabin")


@pytest.fixture(scope="module")
def adapter():
    return KnowledgeRetrievalAdapter(
        KnowledgeRetriever.from_paths(
            catalog_path=DATA / "raw/catalog.json",
            chunks_path=DATA / "processed/chunks.jsonl",
            bm25_path=DATA / "indexes/bm25_v0.json",
            embeddings_path=DATA / "indexes/embeddings_openrouter.npz",
            index_manifest_path=DATA / "indexes/index_manifest_openrouter.json",
        )
    )


@pytest.fixture
def sources(adapter):
    return Sources(adapter, Trip(), 1, None)


def test_sections_have_stable_identifiers_and_summaries_across_the_library(adapter):
    nav = adapter.retriever.navigation
    assert set(nav.reading_section) == set(nav.entries["chunk"])
    assert set(nav.section_summaries) == {
        key for key, entry in nav.sections.items() if entry.start != entry.end
    }
    for sid, doc in nav.by_document.items():
        guide = json.loads((DATA / "processed/document_guides" / f"{sid}.json").read_bytes())
        assert [e.key for e in doc if e.key in nav.entries["section"]] == [
            row["section_id"] for row in guide["outline"]
        ]
        for entry in doc:
            summary = nav.section_summary(entry)
            assert summary
            for chunk in nav.group(entry):
                info = adapter.chunk_info(chunk.chunk_id)
                assert info["section_id"] == entry.key and info["section_summary"] == summary
                assert info["summary"] and info["doc_summary"] == guide["summary"]
                if entry.start == entry.end:
                    assert summary == info["summary"]


def test_parallel_document_and_chunk_link_to_same_heading(adapter, sources):
    doc = adapter.retriever.navigation.by_source["vj-terms"]
    query = SearchQuery(query_id="test", query_text="Ăn trên máy bay", carrier="VJ", baggage_type=None)
    item = next(c for c in doc if "12.4." in c.text and "Điều 12" in
                adapter.chunk_info(c.chunk_id).get("section_title", ""))
    original = adapter.read_document(item.chunk_id, chunk_radius=0)
    row, = sources.add(original, query, None)
    sources._navigation(row)
    nav = ReaderNavigation(sources, set())
    nav.grant(row, [(query, None)])
    nav.observe({"matches": [row]})

    def open_ref(ref, group):
        result = nav.read(Read(refs=[ref]), set(nav.options()["read"]))
        nav.observe(result)
        return result[group][0]

    guide = open_ref(row["doc_ref"], "documents")
    heading = next(h for h in guide["outline"] if h["title"].startswith("Điều 12."))
    assert heading["ref"] == row["section_ref"] and heading["ref"].startswith("H")
    assert sources.guides[heading["ref"]].section_id == adapter.chunk_info(item.chunk_id)["section_id"]
    listing = open_ref(heading["ref"], "sections")
    assert row["section_summary"] == listing["summary"]
    assert "passages" not in listing and item.text not in str(listing)
    assert not {row["ref"], guide["ref"], heading["ref"]}.intersection(nav.options()["read"])
    chosen = next(c["ref"] for c in listing["chunks"] if c["ref"] != row["ref"])
    passage = open_ref(chosen, "matches")
    assert passage["section_ref"] == heading["ref"] and passage["doc_ref"] == guide["ref"]
    assert passage["text"] == sources.candidates[chosen].hit.excerpt

    source = sources.refs[row["ref"]]
    for origin, carrier in [("user", "VJ"), ("agent", None)]:
        other = query.model_copy(update={"query_id": origin, "query_text": "Thực phẩm", "carrier": carrier})
        anchor = sources._anchor(original[0], other, source.leg, adapter.chunk_info(item.chunk_id))
        parent = sources._parents(anchor)
        assert parent["section_ref"] == heading["ref"]
        assert parent["doc_ref"] == guide["ref"]
        assert row["ref"] == adapter.reference("C", item.chunk_id)


def test_reference_numbers_are_global_and_independent_of_lookup_order(adapter):
    store = adapter.retriever
    again = KnowledgeRetrievalAdapter(store)
    for kind, keys in [("D", store.docs_by_id), ("H", store.navigation.sections),
                       ("C", store.chunks_by_id)]:
        assigned = {key: adapter.reference(kind, key) for key in keys}
        assert set(assigned.values()) == {f"{kind}{i}" for i in range(1, len(keys) + 1)}
        assert assigned == {key: again.reference(kind, key) for key in reversed(list(keys))}


def test_dangerous_goods_table_rows_keep_seven_columns_in_the_search_index(adapter):
    chunks = adapter.retriever.navigation.by_source["vn-caav-qd-1541"]
    rows = [c for c in chunks if any(s in c.text for s in (
        "9) Máy uốn tóc", "16) Hộp nổ nhỏ", "Bật lửa nhỏ (loại", "20) Đá khô",
    ))]
    assert len(rows) >= 4
    for c in rows:
        header = next(line for line in c.text.splitlines() if "Phải thông báo cho Người chỉ huy" in line)
        cells = header.split("|")
        assert len(cells) == 7
        assert all(label in cell for label, cell in zip(
            ["Vật phẩm", "Hành lý ký gửi", "Hành lý xách tay", "Theo người",
             "chấp thuận", "thông báo", "Điều kiện"], cells, strict=True,
        ))
        assert c.has_markdown_table and c.char_count == len(c.text)
        assert adapter.read_document(c.chunk_id, chunk_radius=0)[0].excerpt == c.text


def test_every_searchable_unit_has_a_vector_and_an_eligible_parent(adapter):
    retriever = adapter.retriever
    nav = retriever.navigation
    assert set(nav.summaries) == set(retriever.docs_by_id)
    assert len(nav.entries["section"]) == sum(
        len(json.loads(f.read_bytes())["outline"])
        for f in (DATA / "processed/document_guides").glob("*.json")
    )
    for level, items in nav.entries.items():
        assert list(items) == retriever.indexes[level].chunk_ids
        assert len(items) == retriever.vector.manifest["counts"][level] > 0
    assert retriever.vector.dimension == OpenRouterEncoder.dimension
    assert retriever.vector.model_name == OpenRouterEncoder.model_name


@pytest.mark.parametrize("level", ["document", "section", "chunk", "auto"])
def test_bm25_and_dense_reach_original_passages_across_levels(adapter, level):
    r = adapter.retriever
    sid = "vna-cabin-seat-baggage"
    params = dict(
        level=level,
        country="VN",
        carrier="VN",
        baggage_type="cabin",
        doc_categories=["airline_policy"],
        top_k=3,
    )
    lexical = r.retrieve(RetrievalQuery(query_text="nhạc cụ đặt trên ghế", **params))
    assert lexical.retrieval_mode == "bm25_only"
    assert sid in {hit.document.source_id for hit in lexical.hits}
    key = {"document": sid, "section": sid + "-s001"}.get(
        level, r.navigation.by_source[sid][0].chunk_id
    )
    with np.load(DATA / "indexes/embeddings_openrouter.npz", allow_pickle=False) as archive:
        v = archive["vectors"][archive["chunk_ids"].tolist().index(key)].tolist()
    dense = r.retrieve(RetrievalQuery(query_text="zzzxxxyyy", query_vector=v, **params))
    assert dense.retrieval_mode == "hybrid" and dense.fallback_reason is None
    assert dense.hits[0].document.source_id == sid
    assert all(
        h.chunk == r.chunks_by_id[h.chunk.chunk_id] and h.bm25_score == 0 for h in dense.hits
    )
    if level != "auto":
        assert dense.hits[0].match_level == level
        assert dense.hits[0].vector_score > 0.99
    else:
        assert any(len(h.level_scores) > 1 for h in dense.hits)


def test_read_tools_are_called_by_the_agent_and_only_original_passages_create_refs(adapter):
    library = KnowledgeRetrievalAdapter(adapter.retriever)
    library.search_options = SearchOptions.profile("v2")
    library.semantic_index = SemanticIndex.load(DATA, dense=False, questions=False)

    class Model:
        def start(self, instructions, functions, *, history):
            assert not any(f["name"].startswith("read_") for f in functions)
            return self

        def set_instructions(self, instructions):
            assert "Cây Ontology kèm số nút." not in instructions

        def set_functions(self, functions):
            names = {f["name"] for f in functions}
            assert "read" in names and not {"read_document", "read_section", "read_neighbours"} & names

        def step(self, question, results, *, tool_choice):
            if question:
                # This navigation test opens a specific article of a national regulation.
                return [Call("research", {
                    "nodes": [], "group": "Chất lỏng xách tay",
                    "questions": ["An ninh hàng không quy định gì về chất lỏng xách tay?", TEXT],
                    "scope": "regulation", "country": "VN", "baggage_type": "cabin",
                })]
            if "matches" in results[0]:
                row = results[0]["matches"][0]
                assert row["source_id"] == SID and "Điều 49" in row["section_title"]
                assert "Điều 49" in row["text"]
                assert row["doc_summary"] and row["section_summary"]
                self.section_ref = row["section_ref"]
                self.citation = row["citation"]
                return [Call("read", {"refs": [row["doc_ref"]]})]
            if "documents" in results[0]:
                doc, = results[0]["documents"]
                assert doc["summary"]
                current = next(h for h in doc["outline"] if h["ref"] == self.section_ref)
                assert "Điều 49" in current["title"]
                return [Call("read", {"refs": [current["ref"]]})]
            row, = results[0]["sections"][0]["chunks"]
            assert row["summary"] and "text" not in row and row["ref"].startswith("C")
            return [Call("finish", {"kind": "policy", "answer": f"Xem nội dung trích dẫn {self.citation}."})]

    answer = BaggageAgent(Model(), library, top_k=1).ask("Quy định an ninh Việt Nam tại " + TEXT + "?")
    assert [s["origin"] for s in answer.searches[:3]] == ["user", "agent/general", "agent/specific"]
    assert answer.requests == 4 and len(answer.citations) == 1
    assert next(iter(answer.citations.values())).chunk_id.startswith(SID + "-p46-c133-")


def test_only_chunks_can_be_opened_and_physical_pages_are_citation_metadata(sources, adapter):
    row = sources.search(Query(**ARGS))["matches"][0]
    assert row["source_id"] == SID
    assert row["pages_ref"] == {"page_start": 46, "page_end": 46}
    assert sources.refs[row["ref"]].pages_ref == row["pages_ref"]
    doc = sources.read(Read(refs=[row["doc_ref"]]))["documents"][0]
    assert row["section_ref"] in {entry["ref"] for entry in doc["outline"]}
    section = sources.read(Read(refs=[row["section_ref"]]))["sections"][0]
    assert section["chunks"][0]["pages_ref"] == row["pages_ref"]
    assert section["doc_ref"] == doc["ref"]
    assert len(sources.refs) == 1
    chunks = adapter.retriever.chunks_by_id
    adjacent = [row["previous"], row["next"]]
    assert [chunks[sources.candidates[r["ref"]].hit.chunk_id].chunk_index for r in adjacent] == [132, 134]
    assert all(r["summary"] and "text" not in r and "citation" not in r for r in adjacent)
    assert row["citation"] == f'[{row["doc_ref"]}, tr. 46]'
    assert len(sources.refs) == 1
    with pytest.raises(TypeError):
        adapter.read_document(row["chunk_id"], page_radius=1)
    for ref in ["S1", "P46", "D1-P46", "C0"]:
        with pytest.raises(ValidationError):
            Read(refs=[ref])


@pytest.mark.parametrize(
    "bad",
    [
        {"page_radius": -1},
        {"page_radius": 0},
        {"page_radius": 1},
        {"page_radius": 4},
        {"chunk_radius": True},
        {"section_id": "test", "page_radius": 1},
        {"offset": -1},
    ],
)
def test_read_rejects_bad_ranges(bad):
    with pytest.raises(ValidationError):
        Read(refs=["C1"], **bad)


def test_one_embedding_for_all_levels_and_fallback(adapter, monkeypatch):
    response = httpx.Response(
        200, json={"model": "parasail-bge-m3", "data": [{"index": 0, "embedding": [1] * 1024}]}
    )
    post = Mock(return_value=response)
    encoder = OpenRouterEncoder(api_key="test-only", http_post=post)
    monkeypatch.setattr(adapter.retriever, "query_encoder", encoder)
    for level in ("auto", "section", "document", "chunk"):
        result = adapter.retriever.retrieve(
            RetrievalQuery(
                query_text=TEXT, level=level, country="VN", doc_categories=["national_law_security"]
            )
        )
        assert result.retrieval_mode == "hybrid" and result.hits
    post.assert_called_once()
    assert post.call_args.args[2]["input"] == [TEXT]
    post.return_value = httpx.Response(503)
    result = adapter.retriever.retrieve(
        RetrievalQuery(query_text="mang chất lỏng", level="section")
    )
    assert result.retrieval_mode == "bm25_fallback" and result.hits
    assert result.fallback_reason == "query_encoder_unavailable"


def test_partial_vectors_use_guides_only_for_unspecified_level(adapter, monkeypatch):
    from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

    retriever = adapter.retriever
    vector = VectorIndex(
        chunk_ids=[retriever.navigation.by_source[SID][133].chunk_id],
        vectors=np.asarray([[1.0, 0.0]]),
    )
    monkeypatch.setattr(retriever, "vector", vector)
    args = dict(query_text=TEXT, query_vector=[1.0, 0.0], top_k=3)
    implicit = retriever.retrieve(RetrievalQuery(**args))
    explicit = retriever.retrieve(RetrievalQuery(level="chunk", **args))
    assert implicit.fallback_reason == explicit.fallback_reason == "partial_vector_coverage"
    assert any("section" in h.level_scores for h in implicit.hits)
    assert all(set(h.level_scores) == {"chunk"} for h in explicit.hits)


def test_embedding_order_validation_and_no_cache_of_invalid_responses():
    post = Mock()
    encoder = OpenRouterEncoder(api_key="offline", http_post=post)
    encoder.dimension = 2
    post.return_value = httpx.Response(
        200, json={"data": [{"index": 1, "embedding": [0, 2]}, {"index": 0, "embedding": [3, 0]}]}
    )
    assert encoder.encode_batch(["A", "B"]).tolist() == [[1, 0], [0, 1]]
    for vector in ([0, 0], [1], [1, 2, 3]):
        post.return_value = httpx.Response(200, json={"data": [{"index": 0, "embedding": vector}]})
        assert encoder.encode_query("same") is None
    post.return_value = httpx.Response(
        200, json={"model": "wrong", "data": [{"index": 0, "embedding": [1, 1]}]}
    )
    assert encoder.encode_query("same") is None
    assert post.call_count == 5


def test_extended_read_excludes_cross_source_and_opposite_scope(sources, adapter, monkeypatch):
    from flight_baggage_agent.knowledge.retrieval.adapter import _passage

    sources.search(Query(**ARGS))
    chunk = adapter.retriever.chunks_by_id[next(iter(sources.refs.values())).chunk_id]
    original = _passage(adapter.retriever.docs_by_id[SID], chunk)
    invalid = [
        original.model_copy(update={**change, "excerpt": "restricted text"})
        for change in (
            {"baggage_scope": "checked"},
            {"countries": ("AU",)},
            {"source_id": "other-document"},
            {"public_for_llm": False},
            {"effective_status": "expired"},
        )
    ]
    monkeypatch.setattr(adapter, "read_document", lambda *args, **kwargs: (*invalid, original))
    result = sources.read(Read(refs=[next(r for r in sources.guides if r.startswith("H"))]))["sections"][0]
    assert len(result["chunks"]) == 1 and "restricted text" not in str(result)
    assert sources.candidates[result["chunks"][0]["ref"]].hit == original


def test_index_reuse_invalidates_changed_text_and_reorders_ids(tmp_path, monkeypatch):
    import importlib

    monkeypatch.syspath_prepend(str(DATA.parent / "scripts/data"))
    builder = importlib.import_module("build_search_indexes")
    encoder = Mock(model_name="test", dimension=2)
    encoder.encode_batch.side_effect = lambda rows: np.asarray([[1.0, 0.0] for _ in rows])
    items = [("a", "x"), ("b", "y"), ("c", "y")]
    builder.embed(items, encoder, tmp_path)
    encoder.encode_batch.assert_called_once_with(["x", "y"])
    encoder.encode_batch.reset_mock()
    builder.embed(items[::-1], encoder, tmp_path)
    encoder.encode_batch.assert_not_called()
    with np.load(tmp_path / "embeddings_openrouter.npz", allow_pickle=False) as data:
        assert data["chunk_ids"].tolist() == ["c", "b", "a"]
    builder.embed([("a", "new"), ("d", "x")], encoder, tmp_path)
    encoder.encode_batch.assert_called_once_with(["new"])


def test_related_heading_never_returns_as_evidence(adapter):
    result = adapter.retriever.retrieve(
        RetrievalQuery(
            query_text="nhạc cụ và hành lý đặt trên ghế",
            level="auto",
            carrier="VN",
            top_k=5,
            doc_categories=["airline_policy"],
            baggage_type="cabin",
        )
    )
    assert result.hits[0].document.source_id == "vna-cabin-seat-baggage"
    assert all(not h.chunk.text.strip().endswith("#### Thông tin liên quan") for h in result.hits)
    assert "Thông tin liên quan" not in {
        row["title"] for row in adapter.read_outline(result.hits[0].chunk.chunk_id)
    }


def test_section_listing_preserves_scope_and_cannot_be_cited(sources, adapter, monkeypatch):
    row = sources.search(Query(**ARGS))["matches"][0]
    original = adapter.read_document(row["chunk_id"], chunk_radius=0)[0]
    valid = [
        original.model_copy(update={"chunk_id": f"c{i}", "excerpt": str(i)})
        for i in range(11)
    ]
    for i, chunk in enumerate(valid):
        monkeypatch.setitem(adapter._references["C"], chunk.chunk_id, f"C{10000+i}")
    wrong = original.model_copy(update={"baggage_scope": "checked", "excerpt": "wrong"})
    read = Mock(return_value=[*valid[:8], wrong, *valid[8:]])
    monkeypatch.setattr(adapter, "read_document", read)
    listing = sources.read(Read(refs=[row["section_ref"]]))["sections"][0]
    assert len(listing["chunks"]) == 11 and "next_ref" not in listing
    assert all("text" not in c and c["summary"] for c in listing["chunks"])
    assert [sources.candidates[c["ref"]].hit for c in listing["chunks"]] == valid
    assert read.call_args.kwargs["section_id"] and read.call_count == 1
    assert list(sources.refs) == [row["ref"]]
    with pytest.raises(ValueError):
        Sources(adapter, Trip(), 1, None).read(Read(refs=[row["section_ref"]]))["sections"][0]


def test_multi_query_cabin_search_preserves_scope_and_read_handles(adapter):
    sources = Sources(adapter, Trip(), 3, None)
    terms = ["Vietjet vận chuyển thực phẩm hành lý xách tay", "Vietjet sử dụng thức ăn trên chuyến bay"]
    result = sources.search(Query(queries=terms, carrier="VJ", baggage_type="cabin"))
    assert list(result["by_query"]) == terms
    assert all(0 < len(refs) <= 3 for refs in result["by_query"].values())
    rows = result["matches"]
    assert len({r["ref"] for r in rows}) == len(rows)
    assert all(r["baggage_scope"] in {"both", "cabin"} for r in rows)
    assert all(not r["carriers"] or "VJ" in r["carriers"] for r in rows)
    linked = rows[0]["section_ref"]
    assert linked.startswith("H")
    data = sources.read(Read(refs=[linked]))["sections"][0]
    assert data["chunks"] and "passages" not in data
    for candidate in data["chunks"]:
        hit = sources.candidates[candidate["ref"]].hit
        assert hit.baggage_scope in {"both", "cabin"}
        assert "text" not in candidate and candidate["summary"]


@pytest.mark.parametrize(("source", "title", "needle"), [
    ("vj-terms", "Điều 12.", "12.4."),
    ("vj-terms", "Điều 2.", "2.6."),
    ("vj-terms", "Điều 8.", "8.2.2 Hành khách có thai"),
    ("vj-conditions-of-carriage", "Điều 9.", "9.9. Collecting Baggage"),
    ("vj-baggage-and-dg-policy", "3. Chất lỏng", "All bottles, containers"),
    ("vn-han-baggage-guide", "Chất lỏng", "Theo Điều 49"),
    ("vn-han-baggage-guide", "Thiết bị điện tử cá nhân", "Điện thoại, máy tính xách tay"),
    ("vj-connecting-flights", "A. Nối chuyến", "Hành lý được gửi thẳng đến điểm cuối cùng"),
    ("vj-fee", "5. Phụ thu đến muộn", "3,500,000 | 4,000,000"),
    ("tr-baggage", "Đối tượng hành khách", "Belongings traveling with the passenger"),
    ("kh-guide", "2.3.6 ", "Import-export of pets requires"),
    ("iata-lithium-battery-guidance", "Câu hỏi thường gặp – Đóng gói", "No, because the packages placed"),
    ("tw-customs", "Nông sản", "D. For any Chinese medicines"),
    ("jp-maff-plant-import", "Mặt hàng bị cấm", "This pamphlet lists common import-prohibited items."),
    ("th-med", "Thuốc chứa chất hướng thần", "Type I of psychotropic substances"),
])
def test_read_document_preserves_tail_in_correct_section(adapter, source, title, needle):
    nav = adapter.retriever.navigation
    doc = nav.by_source[source]
    sections = adapter.read_outline(doc[0].chunk_id)
    idx = next(i for i, s in enumerate(sections) if s["title"].startswith(title))

    def excerpts(i):
        return [r.excerpt for r in adapter.read_document(
            doc[0].chunk_id, section_id=sections[i]["section_id"]
        )]

    assert any(needle in t for t in excerpts(idx))
    assert not any(needle in t for t in excerpts(idx + 1))


def test_document_and_section_scores_never_offer_their_children(adapter, monkeypatch):
    from flight_baggage_agent.application.ports.retriever import CandidateThresholds

    retriever = adapter.retriever
    nav = retriever.navigation
    section = next(entry for entry in nav.entries["section"].values()
                   if entry.source_id == SID and any(c.chunk_id in nav.citable for c in nav.group(entry)))
    monkeypatch.setattr(retriever, "ontology", Mock())
    monkeypatch.setattr(retriever.vector, "score_candidates", lambda *a, **k: {SID: .9, section.key: .9})
    monkeypatch.setattr("flight_baggage_agent.knowledge.retrieval.adapter.resolve",
                        Mock(side_effect=AssertionError("no second ontology pass")))
    encoder = Mock(model_name=retriever.vector.model_name, dimension=retriever.vector.dimension)
    encoder.encode_query.return_value = retriever.vector.vector_for(nav.by_source[SID][5].chunk_id)
    monkeypatch.setattr(retriever, "query_encoder", encoder)
    query = SearchQuery(query_id="agent", level="auto", query_text="zz_not_in_catalog_xx", baggage_type=None)
    batch = adapter.search_many([query], SearchOptions.profile("v4", thresholds=CandidateThresholds()))
    (_, result), = batch.results
    assert not result.hits
    assert [item.section_id for item in result.guides] == [None, section.key]
    assert result.guides[0].summary == nav.summaries[SID]
    assert result.guides[1].title == section.title
    retriever.ontology.expand_query_terms.assert_not_called()
    encoder.encode_query.assert_called_once_with(query.query_text)


def test_branch_thresholds_apply_before_ranking_without_top_k(adapter, monkeypatch):
    from flight_baggage_agent.application.ports.retriever import CandidateThresholds

    retriever = adapter.retriever
    target = retriever.navigation.by_source[SID][5].chunk_id
    query = RetrievalQuery(
        level="chunk", top_k=1, query_text="zz_not_in_catalog_xx",
        query_vector=retriever.vector.vector_for(target),
    )
    monkeypatch.setattr(retriever, "_rank", Mock(side_effect=AssertionError("no ranking")))
    gates = CandidateThresholds(min_cosine=.1, min_bm25=1)
    result = retriever.retrieve(query, thresholds=gates)
    assert len(result.hits) > 50
    assert target in {h.chunk.chunk_id for h in result.hits}
    assert not retriever.retrieve(
        query.model_copy(update={"query_vector": None}), thresholds=gates
    ).hits
    assert retriever.retrieve(
        query.model_copy(update={"query_vector": None, "query_text": TEXT}),
        thresholds=CandidateThresholds(min_bm25=.3),
    ).hits
