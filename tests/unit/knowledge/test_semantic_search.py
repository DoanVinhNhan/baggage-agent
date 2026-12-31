"""Prevent synthetic hints leaking into citations or duplicate searches within a turn."""

import json
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent
from flight_baggage_agent.application.ports.agent import Call, Topic
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.retriever import ResearchBatch, SearchOptions, SearchResponse
from flight_baggage_agent.application.queries.agent_sources import Sources
from flight_baggage_agent.application.queries.agent_tools import Query, Research
from flight_baggage_agent.application.queries.fusion import combine
from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.knowledge.retrieval.baggage_scopes import select_vocabulary
from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex, Vocabulary
from flight_baggage_agent.knowledge.retrieval.semantic_search import resolve
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

DATA = Path(__file__).resolve().parents[3] / "data"
BREAD = "Vật phẩm › Thực phẩm › Bánh và món ăn chế biến sẵn › bánh mì"
MEAL = "Nghiệp vụ › Sử dụng trên chuyến bay › Ăn uống đồ tự mang"
USER = "Mang bánh mì lên ngồi ăn được không?"


@pytest.fixture(scope="module")
def vocab():
    return Vocabulary.read(DATA / "processed/ontology")


def test_ancestors_are_part_of_one_path_per_axis(vocab):
    key = next(k for k, n in vocab.nodes.items() if n.labels[-1] == "bánh mì")
    qid = next(q for q, text in vocab.questions.items() if text == "Tôi có được ăn thức ăn tự mang trên chuyến bay không?")
    other = next(q for q in vocab.questions if vocab.owners[q] == key and "nhập cảnh" in vocab.questions[q])
    fake = VectorIndex(chunk_ids=[key, qid, other], vectors=np.array([[1, 0], [1, 0], [0, 1]]))
    index = SemanticIndex(vocab, fake)
    result = resolve(index, [(USER, [1, 0])], SearchOptions.profile("v4", nodes_per_axis=1))
    assert result.concepts == (BREAD, MEAL + " › ăn thức ăn tự mang trên chuyến bay")
    assert result.suggestions == (vocab.questions[qid],)
    assert all(text != vocab.questions[other] for _, text in result.expansions)
    assert len(result.expansions) <= 3


def test_lexical_path_and_no_unrelated_hints(vocab):
    index = SemanticIndex(vocab)
    opts = SearchOptions.profile("v4")
    result = resolve(index, [(USER, None)], opts)
    assert BREAD in result.concepts and not result.suggestions
    assert any(text == "Bánh và món ăn chế biến sẵn" for _, text in result.expansions)
    assert not resolve(index, [("qwertyx", None)], opts).expansions


def test_stale_doc2query_rejected(tmp_path):
    tmp_path.joinpath("ontology_v1.json").write_text('{"nodes":[],"concepts":[]}')
    tmp_path.joinpath("doc2query_v1.json").write_text('{"ontology_sha256":"stale"}')
    with pytest.raises(ValueError, match="phiên bản"):
        Vocabulary.read(tmp_path)


def passage(key, **updates):
    item = Evidence(
        evidence_id=key, chunk_id=key, source_id="demo", version="1",
        title="Tài liệu thử", publisher="Test", locator="Trang 1, Mục 1", authority_tier=2,
        effective_status="active", verification_status="verified", baggage_scope="both",
        public_for_llm=True, excerpt="Đoạn " + key,
    )
    return item.model_copy(update=updates)


def library():
    lib = Mock()
    lib.neighbours.return_value = {}
    lib.topics.return_value = (
        Topic(("Vật phẩm", "Thực phẩm"), ("Gợi ý sai nghiệp vụ?",)),
        Topic(("Nghiệp vụ", "Ăn uống"), ("Gợi ý đã chọn?",)),
        Topic(("Không chọn",), ("Gợi ý khác?",)),
    )
    lib.reference.side_effect = lambda kind, key: kind + str({"a": 1, "b": 2, "c": 3}.get(key, 1))
    return lib


def response(*hits):
    return SearchResponse(hits=hits, retrieval_mode="hybrid")


@pytest.mark.parametrize("tool", [Query, Research])
def test_original_once_redacted_distinct_cache_and_separate_limit(tool):
    lib = library()
    lib.search.return_value = response(passage("a"))
    original = USER + " PNR ABC123 me@company.org https://example.com/?token=secret"
    sources = Sources(lib, Trip(), 3, None, document_context=False, question=original,
                      options=SearchOptions.profile("v1"))
    field = "questions" if tool == Research else "queries"
    req = tool(**{field: [f"Tôi mang món thứ {i} được không?" for i in range(8)]}, carrier="VJ")
    assert len(sources.search(req)["matches"]) == 1
    repeat = sources.search(req)
    assert repeat["repeated"] and repeat["refs"] == ["C1"]
    assert sources.search(Query(queries=["Thêm câu nữa?"]))["skipped_queries"]
    queries = [c.args[0] for c in lib.search.call_args_list]
    assert [q.query_id for q in queries] == ["user"] + ["agent"] * 8
    assert queries[0].query_text.startswith(USER)
    assert all(q.carrier == "VJ" for q in queries)
    for private in ("ABC123", "company.org", "secret"):
        assert private not in str(queries) + str(sources.trace)


def test_identical_user_and_agent_query_shared_but_new_scope_searched():
    lib = library()
    lib.search.return_value = response()
    sources = Sources(lib, Trip(), 3, None, question=USER, options=SearchOptions.profile("v1"))
    for carrier in ("VJ", "VJ", "VN"):
        sources.search(Query(queries=[USER.lower().rstrip("?")], carrier=carrier))
    assert [c.args[0].carrier for c in lib.search.call_args_list] == ["VJ", "VN"]
    assert lib.search.call_args_list[0].args[0].query_text == USER


def test_no_search_without_tool_and_no_suggestions_in_final_context():
    lib, model = library(), Mock()
    chat = model.start.return_value
    chat.step.side_effect = ["Bạn muốn mang gì?"]
    agent = BaggageAgent(model, lib, strict=False, max_requests=3, compact_results=True,
                         document_context=False, search_options=SearchOptions.profile("v4"))
    agent.ask("Được không?")
    lib.search_many.assert_not_called()
    lib.topics.assert_called_once()

    def search(queries, options):
        original, general, focused = queries
        assert general.query_text == "Quy định đối với thực phẩm?"
        assert original.query_text == USER and focused.query_text != USER
        bad = passage("x", carriers=("VN",))
        expanded = original.model_copy(update={"query_id": "expanded/A006", "query_text": "Đồ ăn"})
        return ResearchBatch(
            results=((original, response(passage("a"))), (general, response()), (focused, response(passage("a"))),
                     (expanded, response(bad, passage("b")))),
            concepts=(BREAD, MEAL), questions=("Câu gợi ý riêng?",), semantic_mode="hybrid",
        )

    lib.search_many.side_effect = search
    call = [Call("research", {"questions": ["Quy định đối với thực phẩm?", "Cho mang thức ăn không?"],
                              "carrier": "VJ"})]
    chat.step.reset_mock()
    select = [Call("research", {"nodes": [1, 2], **call[0].args})]
    chat.step.side_effect = [select, call, "Đã đọc [D1, tr. 1]."]
    answer = agent.ask(USER)
    assert lib.search_many.call_count == 1
    visible = chat.step.call_args_list[1].args[1][0]
    assert visible["research_hints"] == {
        "paths": [["Vật phẩm", "Thực phẩm"], ["Nghiệp vụ", "Ăn uống"]],
        "navigation_only": True, "suggestions": ["Gợi ý đã chọn?"],
    }
    chat.set_instructions.assert_called_once()
    assert "Không chọn" not in chat.set_instructions.call_args.args[0]
    assert len(visible["matches"]) == 2
    final = chat.step.call_args_list[2].args[0]
    assert MEAL not in final and "Câu gợi ý riêng?" not in final and "Đoạn x" not in final
    assert "Gợi ý đã chọn?" not in final and "Không chọn" not in final
    assert "Thực phẩm" in final and "Ăn uống" in final
    assert final.count("Đoạn a") == final.count("Đoạn b") == 1
    assert set(answer.citations) == {"D1, tr. 1"}


@pytest.mark.parametrize("item", ["bánh mì", "bút tiêm insulin", "máy uốn tóc dùng gas"])
def test_an_item_match_alone_cannot_supply_an_action(vocab, item):
    key = next(k for k, n in vocab.nodes.items() if n.labels[-1] == item)
    generated = [qid for qid, owner in vocab.owners.items() if owner == key]
    ids = [key, *generated]
    index = SemanticIndex(vocab, VectorIndex(chunk_ids=ids, vectors=np.ones((len(ids), 2))))
    result = resolve(index, [(item, [1, 1])], SearchOptions.profile("v4"))
    assert any(path.endswith(" › " + item) for path in result.concepts)
    assert not result.suggestions
    assert not any(k in generated for k, _ in result.expansions)


def test_repeating_an_expansion_cannot_outvote_a_direct_result():
    def pair(name, hit):
        query = SearchQuery(query_id=name, query_text="Câu hỏi", baggage_type=None)
        return query, response(passage(hit))

    direct = [pair("user", "a"), pair("agent", "b")]
    repeated = [pair(f"expanded/{i}", "c") for i in range(5)]
    for expansions in (repeated[:1], repeated):
        ranked = combine(direct + expansions, lambda e, q: True, {}, 3)
        assert [hit.chunk_id for _, _, hit in ranked] == ["a", "b", "c"]


def test_dense_and_lexical_expansion_respect_specialist_vocabulary(vocab):
    food = next(k for k, n in vocab.nodes.items() if n.labels[-1] == "bánh mì")
    qid = next(k for k, q in vocab.questions.items()
               if q == "Tôi có được ăn thức ăn tự mang trên chuyến bay không?")
    index = SemanticIndex(vocab, VectorIndex(chunk_ids=[food, qid], vectors=np.array([[1, 0], [1, 0]])))
    options = SearchOptions.profile("v4")
    inputs = [(USER, [1, 0])]
    check = resolve(index, inputs, options, vocabulary=select_vocabulary(vocab, Capability.CHECK))
    assert BREAD in check.concepts and vocab.questions[qid] in check.suggestions
    limits = resolve(index, inputs, options, vocabulary=select_vocabulary(vocab, Capability.ALLOWANCE))
    assert BREAD not in limits.concepts and not limits.suggestions


@pytest.mark.parametrize("profile, tool", [("baseline", "research"), ("v1", "research"),
                                           ("v2", "search_knowledge")])
def test_ontology_skill_only_advertised_with_single_research(profile, tool):
    lib, model = library(), Mock()
    model.start.return_value.step.return_value = "Bạn muốn mang gì?"
    BaggageAgent(model, lib, strict=False, search_options=SearchOptions.profile(profile),
                 search_tool=tool).ask("Cái này mang lên được chứ?")
    prompt, specs = model.start.call_args.args
    assert "lookup_ontology" not in prompt
    assert "lookup_ontology" not in {f["name"] for f in specs}
    assert "Cây Ontology kèm số nút." not in prompt
    lib.topics.assert_not_called()
    lib.search_many.assert_not_called()


def test_invalid_nodes_groups_and_question_pairs_do_not_start_retrieval():
    lib, model = library(), Mock()
    chat = model.start.return_value
    pair = ["Thực phẩm xách tay?", USER]
    chat.step.side_effect = [
        [Call("research", {"nodes": [4], "questions": pair}),
         Call("research", {"nodes": [], "group": "PNR ABC123", "questions": pair}),
         Call("research", {"nodes": [], "questions": pair}),
         Call("research", {"nodes": [1], "questions": ["Một câu"]}),
         Call("research", {"nodes": [1], "questions": ["Có được mang?", "có được mang"]})],
        "Bạn muốn mang gì?",
    ]
    BaggageAgent(model, lib, strict=False, search_options=SearchOptions.profile("v2")).ask(USER)
    assert len(chat.step.call_args.args[1]) == 5
    assert all("error" in r for r in chat.step.call_args.args[1])
    chat.set_instructions.assert_not_called()
    lib.search_many.assert_not_called()


def test_inferred_group_survives_final_reset_without_becoming_a_citation_or_mutating_the_tree():
    lib, model = library(), Mock()
    original = lib.topics.return_value
    lib.search_many.side_effect = lambda queries, options: ResearchBatch(
        results=tuple((q, response()) for q in queries),
    )
    chat = model.start.return_value
    group = "Dụng cụ biểu diễn bằng kính"
    chat.step.side_effect = [
        [Call("research", {"nodes": [], "group": group, "questions": [
            "Điều kiện vận chuyển dụng cụ biểu diễn bằng kính?", "Tôi xách đàn thủy tinh được không?",
        ]})],
        "Cần thêm thông tin.",
    ]
    answer = BaggageAgent(model, lib, strict=False, max_requests=2,
                          search_options=SearchOptions.profile("v4")).ask("Tôi mang đàn thủy tinh.")
    payload = json.loads(chat.step.call_args.args[0].split("Dữ liệu phiên: ")[1])
    assert payload["selected_branches"] == {"navigation_only": True, "branches": [{"paths": [], "group": group}]}
    assert "Không chọn" not in str(payload) + chat.reset_context.call_args.args[0]
    assert lib.topics.return_value == original and not answer.citations
    lib.search_many.assert_called_once()


def test_pair_budget_never_drops_only_the_concrete_question():
    from flight_baggage_agent.application.queries.agent_tools import BranchSearch

    lib = library()
    lib.search.return_value = response()
    sources = Sources(lib, Trip(), 3, None, question=USER, options=SearchOptions.profile("v1"))
    sources.search(Research(questions=[f"Câu hỏi {i}?" for i in range(7)]))
    pair = BranchSearch(questions=["Quy định cho thực phẩm?", "Được xách bánh mì không?"])
    before = lib.search.call_count
    assert sources.search(pair)["skipped_queries"] == list(pair.queries)
    assert lib.search.call_count == before
    sources.search(BranchSearch(questions=["Câu hỏi 1?", "Được xách bánh mì không?"]))
    assert lib.search.call_count == before + 1 and lib.search.call_args.args[0].query_id == "agent/specific"


def test_only_selected_nodes_contribute_paths_and_optional_suggestions():
    from flight_baggage_agent.application.queries.ontology import selected_branches

    topics = library().topics.return_value
    chosen = selected_branches(topics, (2, 2, 1), "Món ăn đóng gói", 1)
    assert chosen["paths"] == [["Nghiệp vụ", "Ăn uống"], ["Vật phẩm", "Thực phẩm"]]
    assert chosen["suggestions"] == ["Gợi ý đã chọn?"]
    assert chosen["group"] == "Món ăn đóng gói"
    assert "suggestions" not in selected_branches(topics, (2,), None, 0)
    assert "suggestions" not in selected_branches(topics, (1,), None, 3)
