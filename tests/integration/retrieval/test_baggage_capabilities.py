"""Exercise the shipped catalog and scopes locally. No model or network access."""

import json
from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent, Session
from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.retriever import CandidateThresholds, SearchOptions
from flight_baggage_agent.application.queries.agent_sources import Sources
from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.interfaces.cli.retrieval import backend
from flight_baggage_agent.knowledge.retrieval.baggage_scopes import manifest
from flight_baggage_agent.knowledge.retrieval.navigation import chunk_digest

CHECK = Capability.CHECK
ALLOWANCE = Capability.ALLOWANCE
MIXED = "vj-baggage-rules-vi"


@pytest.fixture(scope="module")
def library():
    return backend("bm25", SearchOptions.profile("v2"))


def query(text):
    return SearchQuery(query_id="test", query_text=text, baggage_type=None, top_k=10)


def test_scopes_match_current_snapshot(library):
    nav = library.retriever.navigation
    policy = manifest()
    for cap in (CHECK, ALLOWANCE):
        assert set(policy[cap]) <= nav.by_source.keys()
        assert set(policy[cap]).isdisjoint(policy["mixed"])
        for sid, entry in policy["mixed"].items():
            group = nav.by_source[sid]
            assert chunk_digest(group) == entry["chunks_sha256"], sid
            for lo, hi in entry[cap]:
                assert 0 <= lo <= hi < len(group), sid


def test_views_are_isolated_and_preserve_references(library, monkeypatch):
    check = library.for_capability(CHECK)
    limits = library.for_capability(ALLOWANCE)
    assert library.for_capability(Capability.AGENT) is library
    group = library.retriever.navigation.by_source[MIXED]
    for view, visible, hidden in ((check, 13, 2), (limits, 2, 13)):
        key = group[visible].chunk_id
        assert view.reference("C", key) == library.reference("C", key)
        assert not view.chunk_info(key)["doc_summary"]
        with pytest.raises(ValueError):
            view.read_summary(key)
        with pytest.raises(ValueError):
            view.chunk_info(group[hidden].chunk_id)
        with pytest.raises(ValueError):
            view.read_document(group[hidden].chunk_id)
        ids = {e.chunk_id for e in view.read_document(key, chunk_radius=50)}
        assert key in ids and group[hidden].chunk_id not in ids
        for heading in view.read_outline(key):
            passages = view.read_document(key, section_id=heading["section_id"])
            assert passages and {e.chunk_id for e in passages} <= ids
    assert library.read_document(group[13].chunk_id)
    assert library.read_document(group[2].chunk_id)
    # A change to the chunk boundaries must not silently expose a different subject.
    monkeypatch.setitem(manifest()["mixed"][MIXED], "chunks_sha256", "stale")
    with pytest.raises(ValueError):
        library.for_capability(CHECK).read_document(group[13].chunk_id)
    assert library.read_document(group[13].chunk_id)


def test_neighbour_boundary_and_unrelated_documents(library):
    nav = library.retriever.navigation
    faq = nav.by_source["vj-baggage-faq"]
    destination = nav.by_source["jp-maff-plant-import"][0].chunk_id
    assert "next" in library.neighbours(faq[4].chunk_id)
    assert "next" not in library.for_capability(ALLOWANCE).neighbours(faq[4].chunk_id)
    assert "previous" not in library.for_capability(CHECK).neighbours(faq[5].chunk_id)
    assert library.read_document(destination)
    for cap in (CHECK, ALLOWANCE):
        with pytest.raises(ValueError):
            library.for_capability(cap).read_document(destination)


@pytest.mark.parametrize("cap,term,expected,hidden,topic", [
    (CHECK, "pin dự phòng", "vna-lithium-batteries", "vna-checked-baggage", "Hạn mức và phí"),
    (ALLOWANCE, "hành lý ký gửi miễn cước", "vna-checked-baggage", "vna-lithium-batteries", "Thực phẩm"),
])
def test_both_pipelines_filter_before_ranking_and_expansion(library, cap, term, expected, hidden, topic):
    view = library.for_capability(cap)
    assert expected in {h.source_id for h in view.search(query(term)).hits}
    assert topic in {t.path[-1] for t in library.topics()}
    assert not any(topic in t.path or "Hải quan" in t.path for t in view.topics())
    both = query("pin dự phòng và hành lý ký gửi miễn cước").model_copy(update={"level": "auto"})
    for thresholds in (None, CandidateThresholds(min_bm25=0.05)):
        opts = SearchOptions.profile("v2", thresholds=thresholds)
        results = view.search_many([both], opts).results
        assert any(response.hits for _, response in results)
        for _, response in results:
            assert hidden not in {h.source_id for h in response.hits}
            assert hidden not in {g.anchor.source_id for g in response.guides}
            assert all(g.section_id or g.anchor.source_id != MIXED for g in response.guides)


def test_switch_keeps_passenger_data_but_drops_unavailable_sources(library):
    sources = Sources(library, Trip(), 3, None)
    q = query("pin dự phòng")
    hit = next(h for h in library.search(q).hits if h.source_id == "vna-lithium-batteries")
    row, = sources.add((hit,), q, None)
    label = f"[{sources.refs[row['ref']].label}]"
    memory = sources.snapshot(sources.citations(label))
    assert Sources(library.for_capability(CHECK), Trip(), 3, None, memory=memory).restore()
    session = Session(memory=memory, history=[("Máy ảnh 0,5 kg", "Nội dung cũ " + label)])
    model = Mock()
    model.start.return_value.step.return_value = [
        Call("finish", {"kind": "clarify", "answer": "Vé ghi bao nhiêu kg?"})
    ]
    BaggageAgent(model, library).ask("Còn bao nhiêu cân?", session, capability=ALLOWANCE)
    history = model.start.call_args.kwargs["history"]
    assert history[0][0] == "Máy ảnh 0,5 kg" and "Nội dung cũ" not in history[0][1]
    assert label not in str(model.start.return_value.step.call_args)


@pytest.mark.parametrize("cap", [Capability.AGENT, CHECK, ALLOWANCE])
def test_parallel_inventory_cannot_force_hidden_calculator(library, cap):
    model = Mock()
    chat = model.start.return_value
    chat.fork.return_value = chat
    steps = [json.dumps({"route": "direct", "focus": "Hành lý", "inventory": "calculate_baggage"})]
    if cap == CHECK:
        steps.append(json.dumps({"kind": "clarify", "answer": "Bạn cần kiểm tra món nào?"}))
    else:
        steps += [[Call("calculate_baggage", {
            "baggage_type": "cabin", "total_kg": 7,
            "bags": [{"name": "A", "baggage_type": "cabin", "weight_kg": 6.2}],
        })], json.dumps({"kind": "calculation", "answer": "Còn 0,8 kg."})]
    chat.step.side_effect = steps
    session = Session()
    agent = BaggageAgent(model, library, pipeline="parallel")
    result = agent.ask("Vé 7 kg, mang 6,2 kg thì còn bao nhiêu?", session, capability=cap)
    assert (result.kind == "calculation") == (cap != CHECK)
    assert ("calculate_baggage" in model.start.call_args.args[0]) == (cap != CHECK)
    assert not session.pieces
    prompt = chat.fork.call_args.args[0]
    assert ("minimum_transfer_kg" in prompt) == (cap != CHECK)
    assert ("Wh từ mAh" in prompt) == (cap != ALLOWANCE)
    assert ("soi chiếu lại" in prompt) == (cap == Capability.AGENT)
