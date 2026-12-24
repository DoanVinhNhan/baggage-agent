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
from flight_baggage_agent.application.queries.agent_sources import Sources
from flight_baggage_agent.application.queries.agent_tools import Outline, Query, Read, Summary
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.openrouter_encoder import OpenRouterEncoder
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever, RetrievalQuery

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
    class Model:
        def start(self, instructions, functions, *, history):
            names = {f["name"] for f in functions}
            assert {"read_summary", "read_outline", "read_document"} <= names
            return self

        def step(self, question, results, *, tool_choice):
            if question:
                return [Call("search_knowledge", {"queries": [TEXT]})]
            if "matches" in results[0]:
                row = results[0]["matches"][0]
                assert row["source_id"] == SID and "Điều 49" in row["section_title"]
                assert "Điều 49" in row["text"]
                (doc,) = results[0]["documents"]
                assert doc["navigation_only"] and doc["summary"] and doc["refs"] == ["S1"]
                assert row["section_ref"] in {s["ref"] for s in doc["outline"]}
                return [
                    Call("read_summary", {"ref": "S1"}),
                    Call("read_outline", {"ref": "S1"}),
                ]
            if "summary" in results[0]:
                assert all(row["navigation_only"] and row["ref"] == "S1" for row in results)
                current = next(row for row in results[1]["outline"] if row["current"])
                assert current["page_start"] == 46
                assert "section_id" not in current
                return [Call("read_document", {"ref": current["ref"]})]
            (row,) = results[0]["passages"]
            assert row == {"ref": "S1", "already_shown": True}
            return [Call("finish", {"kind": "policy", "answer": "Xem nội dung trích dẫn [S1]."})]

    answer = BaggageAgent(Model(), adapter, top_k=1).ask(TEXT)
    assert answer.requests == 4 and list(answer.citations) == ["S1"]
    assert answer.citations["S1"].chunk_id.startswith(SID + "-p46-c133-")


def test_scope_pagination_and_physical_pages(sources, adapter):
    row = sources.search(Query(**ARGS))["matches"][0]
    assert row["source_id"] == SID
    first = sources.read(Outline(ref="S1"))
    current = next(entry for entry in first["outline"] if entry["current"])
    assert current["ref"] == row["section_ref"]
    assert "next_offset" not in first
    previous = sources.read(Outline(ref=first["previous_ref"]))
    assert sources.read(Outline(ref=previous["next_ref"]))["outline"] == first["outline"]
    assert len(sources.refs) == 1
    pages = sources.read(Read(ref=row["pages_ref"]))
    chunks = adapter.retriever.chunks_by_id
    rows = pages["passages"]
    assert {"ref": "S1", "already_shown": True} in rows
    assert all(sources.refs[r["ref"]].source_id == SID for r in rows)
    assert {chunks[sources.refs[r["ref"]].chunk_id].locator.page_start for r in rows} == {45, 46, 47}
    neighbours = sources.read(Read(ref="S1", chunk_radius=2))["passages"]
    indexes = [chunks[sources.refs[r["ref"]].chunk_id].chunk_index for r in neighbours]
    assert indexes == list(range(131, 136))
    assert sources.read(Read(ref="S1", chunk_radius=0))["passages"] == [
        {"ref": "S1", "already_shown": True}
    ]
    with pytest.raises(ValueError):
        sources.read(Read(ref="S1", section_id="vna-cabin-seat-baggage-s001"))
    with pytest.raises(ValueError):
        sources.read(Summary(ref="S888"))
    with pytest.raises(ValueError):
        sources.read(Outline(ref="S1", offset=500))
    sources.remaining = 1
    with pytest.raises(ValueError):
        sources.read(Summary(ref="S1"))


@pytest.mark.parametrize(
    "bad",
    [
        {"page_radius": -1},
        {"page_radius": 4},
        {"chunk_radius": True},
        {"section_id": "test", "page_radius": 1},
        {"offset": -1},
    ],
)
def test_read_rejects_bad_ranges(bad):
    with pytest.raises(ValidationError):
        Read(ref="S1", **bad)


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
    chunk = adapter.retriever.chunks_by_id[sources.refs["S1"].chunk_id]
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
    result = sources.read(Read(ref="S1", page_radius=1))
    assert len(result["passages"]) == 1 and "restricted text" not in str(result)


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


def test_section_continuation_preserves_scope_and_cannot_be_cited(sources, adapter, monkeypatch):
    row = sources.search(Query(**ARGS))["matches"][0]
    original = adapter.read_document(row["chunk_id"], chunk_radius=0)[0]
    valid = [
        original.model_copy(update={"chunk_id": f"c{i}", "excerpt": str(i)})
        for i in range(11)
    ]
    wrong = original.model_copy(update={"baggage_scope": "checked", "excerpt": "wrong"})
    read = Mock(return_value=[*valid[:8], wrong, *valid[8:]])
    monkeypatch.setattr(adapter, "read_document", read)
    first = sources.read(Read(ref=row["section_ref"]))
    assert len(first["passages"]) == 8 and "next_offset" not in first
    last = sources.read(Read(ref=first["next_ref"]))
    assert [r["text"] for r in last["passages"]] == ["8", "9", "10"]
    assert read.call_args_list[0] == read.call_args_list[1]
    assert read.call_args.kwargs["section_id"]
    assert "next_ref" not in last
    assert first["next_ref"] not in sources.refs and row["section_ref"] not in sources.refs
    with pytest.raises(ValueError):
        Sources(adapter, Trip(), 1, None).read(Read(ref=first["next_ref"]))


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
    linked = next(d["outline"][0]["ref"] for d in result["documents"] if d.get("outline"))
    assert linked.startswith("R")
    data = sources.read(Read(ref=linked))
    chunks = adapter.retriever.chunks_by_id
    for passage in data["passages"]:
        cid = sources.refs[passage["ref"]].chunk_id
        assert chunks[cid].baggage_scope.value in {"both", "cabin"}
        assert ("text" in passage) == (cid not in {r["chunk_id"] for r in rows})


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
