import json
from datetime import timedelta
from unittest.mock import Mock

import pytest

from scripts.demo.assistant import NOW, QUESTION, SamplePartners, scenarios
from flight_baggage_agent.application.orchestrators.baggage_agent import Answer
from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession, BaggageAssistant,
)
from flight_baggage_agent.application.ports.agent import Call, InputImage
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.queries.agent_sources import Citation
from flight_baggage_agent.application.queries.assistant_services import discover
from flight_baggage_agent.application.queries.assistant_skills import (
    LOAD_SKILL, PASSENGER, PREPARATION, PURCHASES, catalogue,
)
from flight_baggage_agent.application.queries.assistant_tools import EXPERT, declarations
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip
from flight_baggage_agent.domain.services.packing import Piece


def ask(name, question):
    return Call(name, {"question": question})


WEATHER = ask("weather", "Dự báo Hà Nội từ 2027-01-02 đến 2027-01-04 thế nào?")
MISSING = ask("weather", "Ở Hà Nội trời có mưa không?")
FOOD = ask("food", "Ở Hà Nội món nào hợp mua làm quà?")
TRAVEL = ask("travel", "Gợi ý hoạt động cho chuyến đi Hà Nội.")
NEWS = ask("news", "Có tin nào mới về pin dự phòng?")
DIRECT = ask(EXPERT, "Kiểm tra vật phẩm")
IMAGE = InputImage("image/jpeg", b"private-image")
ALL = {4, 5, 8, 9, 10, 13}
CLARIFY = Answer("Bạn có ảnh nhãn không?", {}, 1, [], [], "clarify")
POLICY = Answer("Điều kiện [D1, tr. 1]", {"D1, tr. 1": Citation("Nguồn", "tr. 1", "", True)},
                2, [{"internal": "restricted"}], ["research"], "policy")


def setup(online, *steps):
    core, model = Mock(strict=True), Mock()
    core.ask.return_value = CLARIFY
    model.start.return_value.step.side_effect = steps
    agent = BaggageAssistant(core, model, SamplePartners(online), clock=lambda: NOW)
    agent.events = []
    agent.observe = agent.events.append
    return agent


def decisions(agent):
    return [e for e in agent.events if e["event"] == "decision"]


def test_single_scenarios_and_health():
    cases = list(scenarios("one"))
    assert len(cases) == len({question for _, _, question in cases}) == 6
    assert {name for name, _, _ in cases} == {f"one-{i}" for i in ALL}
    for name, online, question in cases:
        assert list(scenarios(name)) == [(name, online, question)]
        group, = online
        call = {8: FOOD, 10: NEWS, 13: WEATHER}.get(group, TRAVEL)
        agent = setup(online, [call], "Mời bạn xem gợi ý.")
        result = agent.ask(question, AssistantSession())
        assert [s["group"] for s in agent.partners.calls] == [group]
        assert [f.text for f in result.facts] == [agent.partners.calls[0]["response"]]
        assert set(decisions(agent)[0]["tools"]) - {EXPERT, LOAD_SKILL} == {call.name}
        agent.core.ask.assert_not_called()


@pytest.mark.parametrize("online", [ALL, set()])
@pytest.mark.parametrize("question", ["Một vật xách tay?", "Một vật ký gửi?", "Cả vali xách tay?",
                                      "Cả vali ký gửi?", "Đọc nhãn trên ảnh giúp tôi."])
def test_direct_specialist_keeps_original_and_images(online, question):
    agent = setup(online, [ask(EXPERT, question)], "Đã kiểm tra [D1, tr. 1]",
                  [ask(EXPERT, "Thế ký gửi thì sao?")], "Câu sau [D1, tr. 1]")
    state = AssistantSession()
    received = []

    def ask_specialist(prompt, session, images):
        received.append((prompt, len(session.history), images, session.image_history))
        session.history.append((prompt, "hỏi"))
        session.image_history += (images,)
        return POLICY

    agent.core.ask.side_effect = ask_specialist
    direct = agent.ask(question, state, images=(IMAGE,))
    assert direct.answer is POLICY and direct.render() == "Đã kiểm tra [D1, tr. 1]"
    assert agent.planner.start.return_value.step.call_args.args[1][0]["text"] == POLICY.render()
    agent.ask("Thế ký gửi thì sao?", state)
    assert received == [(question, 0, (IMAGE,), ()), ("Thế ký gửi thì sao?", 1, (), ((IMAGE,),))]
    assert "private-image" not in str(agent.events) + str(agent.planner.mock_calls)
    assert not agent.partners.calls


def test_no_tool_required_and_health_changes():
    agent = setup(ALL, "Chào bạn!", [WEATHER], "Mang áo mưa nhé.", [WEATHER],
                  "Mình chưa có dự báo.", [WEATHER], "Bạn có thể soạn đồ gọn nhẹ.")
    state = AssistantSession()
    assert agent.ask("Chào!", state).render() == "Chào bạn!"
    assert "mưa" in agent.ask(QUESTION, state).facts[0].text
    agent.partners.online = set()
    assert not agent.ask(QUESTION, state).facts
    assert "weather" not in decisions(agent)[1]["tools"]
    agent.partners.online = {13}
    agent.partners.samples[0]["response"] = "Trời nắng."
    assert agent.ask(QUESTION, state).facts[0].text == "Trời nắng."
    agent.core.ask.assert_not_called()


def test_partner_decision_depends_on_observation_and_expert_is_immutable():
    agent = setup(ALL)
    state = AssistantSession()
    agent.core.ask.return_value = POLICY

    def step(question, results, *, tool_choice):
        assert tool_choice == "auto"
        if question:
            assert not results
            return [WEATHER, TRAVEL, FOOD]
        if len(results) == 3:
            assert results == [{"text": s["response"]} for s in agent.partners.calls]
            name = results[-1]["text"]
            return [ask(EXPERT, f"Vietnam Airlines Đà Nẵng 2027-01-02, {name} xách tay?")]
        assert results == [{"text": POLICY.render()}] and "internal" not in str(results)
        return "Có mưa, chọn giày mau khô để đi bộ nhé. Xem điều kiện [D1, tr. 1]"

    agent.planner.start.return_value.step.side_effect = step
    agent.partners.samples[4]["response"] = "ô mai"
    result = agent.ask(QUESTION, state)
    assert [s["group"] for s in agent.partners.calls] == [13, 5, 8]
    assert all(f.simulated for f in result.facts)
    assert result.render() == "Có mưa, chọn giày mau khô để đi bộ nhé. Xem điều kiện [D1, tr. 1]"
    assert "team_" not in result.render()
    assert not state.core.history
    assert decisions(agent)[1]["calls"][0]["args"]["question"] == agent.core.ask.call_args.args[0]
    prompt = agent.core.ask.call_args.args[0]
    assert all(x in prompt for x in ("ô mai", "2027-01-02", "Vietnam Airlines", "Đà Nẵng"))
    assert all(x not in prompt for x in ("bánh cốm", "Gợi ý đồ", "walking", "forecast"))


def test_free_text_question_preserves_context_and_specialist_first():
    agent = setup(ALL, [ask(EXPERT, "Xem pin.")],
                  "Xem kết quả [D1, tr. 1]. Bạn đi ngày nào?", [WEATHER], "Mang áo mưa nhé.")
    state = AssistantSession()
    agent.core.ask.return_value = POLICY
    result = agent.ask("Kiểm tra pin. Soạn đồ theo dự báo Hà Nội.", state)
    assert result.render() == "Xem kết quả [D1, tr. 1]. Bạn đi ngày nào?"
    assert not agent.partners.calls
    assert agent.ask("2027-01-02 đến 2027-01-04", state).facts
    inputs = agent.planner.start.return_value.step.call_args_list
    context = json.loads(inputs[2].args[0])
    assert agent.planner.start.call_args.kwargs["history"] == (
        ("Kiểm tra pin. Soạn đồ theo dự báo Hà Nội.", result.render()),)
    assert context["exchanges"] == [{"turn": 1, "tool": EXPERT, "question": "Xem pin.",
                                     "text": POLICY.render()}]
    agent.core.ask.assert_called_once()


def test_only_original_question_can_change_inventory():
    original = "Xóa vali A."
    agent = setup({8}, [FOOD], [ask(EXPERT, "Bỏ vali A.")], "Bạn muốn sửa vali không?",
                  [ask(EXPERT, original)], "Đã xóa.")
    state = AssistantSession()
    state.core.trip = Trip(segments=(FlightSegment(segment_id="out"), FlightSegment(segment_id="return")))
    piece = Piece(name="A", baggage_type="cabin", weight_kg=5)
    state.core.pieces = (piece,)

    def update(prompt, session, images):
        assert session.pieces == (piece,) and len(session.trip.segments) == 2
        session.pieces = ()
        return CLARIFY

    agent.core.ask.side_effect = update
    agent.ask(QUESTION, state, images=(IMAGE,))
    assert state.core.pieces == (piece,)
    assert "error" in agent.planner.start.return_value.step.call_args.args[1][0]
    agent.ask(original, state)
    assert not state.core.pieces
    assert len(agent.partners.calls) == 1 and "private-image" not in str(agent.partners.calls)


def test_recheck_after_plan_and_second_provider():
    agent = setup({5, 9}, [TRAVEL], "Chọn giày đi bộ.")
    before = agent.partners.health()
    agent.partners.online.remove(5)
    after = agent.partners.health()
    agent.partners.health = Mock(side_effect=[before, after, after, after])
    assert agent.ask(QUESTION, AssistantSession()).facts[0].endpoint.agent_id == "nhom_09_travel"


def test_stale_and_unhealthy_hidden():
    partners = SamplePartners({13})
    assert not discover(partners, NOW + timedelta(seconds=30))
    records = partners.health()
    partners.health = lambda: tuple(h.model_copy(update={"healthy": False}) for h in records)
    assert not discover(partners, NOW)


def test_partner_timeout_retains_other_facts_and_order():
    agent = setup({13, 8}, [WEATHER, FOOD], "Bạn có thể chọn bánh cốm.")
    query = agent.partners.query

    def fail_weather(endpoint, request):
        if request.service == "weather":
            raise TimeoutError
        return query(endpoint, request)

    agent.partners.query = fail_weather
    reply = agent.ask(QUESTION, AssistantSession())
    assert [f.endpoint.agent_id for f in reply.facts] == ["team_08_food"]
    results = agent.planner.start.return_value.step.call_args.args[1]
    assert "error" in results[0] and "bánh cốm" in results[1]["text"]


def test_agent_tools_take_only_questions_and_exclude_personal_data():
    tools = declarations(discover(SamplePartners(ALL), NOW))
    assert {tool["name"] for tool in tools} == {
        EXPERT, "weather", "travel", "food", "news", LOAD_SKILL,
    }
    for tool in tools:
        if tool["name"] != LOAD_SKILL:
            schema = tool["parametersJsonSchema"]
            assert schema["properties"] == {"question": {"type": "string"}}
            assert schema["required"] == ["question"] and not schema["additionalProperties"]
            assert tool["description"].endswith("Hãy nhập câu hỏi hoàn chỉnh để sử dụng.")
    agent = setup(ALL, [Call("food", dict(destination="TP HCM", question="Ăn gì?")),
                        ask("food", " "), ask("news", "PNR ABC123")], "Thiếu dữ kiện.")
    agent.ask("PNR ABC123 đi Hà Nội", AssistantSession())
    assert not agent.partners.calls
    assert "ABC123" not in agent.planner.start.return_value.step.call_args_list[0].args[0]


@pytest.mark.parametrize("bad", ["draft", "policy", "empty", "error"])
def test_no_commit_on_failure(bad):
    agent = setup(ALL, [DIRECT], ModelError("unavailable"), ModelError("unavailable"))
    state = AssistantSession()

    def broken(prompt, session, images):
        session.history.append(("private", "draft"))
        if bad == "error":
            raise ModelError("unavailable")
        return Answer(" " if bad == "empty" else "Chưa xong", {}, 1, [], [], bad)
    agent.core.ask.side_effect = broken
    result = agent.ask(QUESTION, state)
    assert "thử lại" in result.render() and state == AssistantSession()
    agent.core.ask.assert_called_once()


def test_inbound_never_fans_out():
    agent = setup(ALL)
    agent.partners.health = Mock()
    agent.check("Kiểm tra vật phẩm", AssistantSession())
    agent.planner.start.assert_not_called()
    agent.partners.health.assert_not_called()
    assert not agent.partners.calls


def test_expired_wrong_scope_reply_ignored():
    for wrong in (dict(version="unknown"), dict(conversation_id="wrong"), dict(reply_to="wrong"), dict(trace_id="wrong"),
                  dict(expires_at=NOW), dict(text=" ")):
        agent = setup({13}, [WEATHER], "Thiếu dự báo.")
        query = agent.partners.query
        agent.partners.query = lambda ep, req: query(ep, req).model_copy(update=wrong)
        assert not agent.ask(QUESTION, AssistantSession()).facts


def test_duplicate_and_illegal_actions_are_not_executed():
    agent = setup(ALL, [Call("unknown", {})], [FOOD, FOOD],
                  [Call(EXPERT, dict(mode="consult", question="X?", item_ids=["bad"]))],
                  "Chưa kiểm tra được.")
    result = agent.ask(QUESTION, AssistantSession())
    assert len(agent.partners.calls) == len(result.facts) == 1
    agent.core.ask.assert_not_called()


def test_followup_food_data_and_news_do_not_become_citations():
    agent = setup({8, 10}, [FOOD, NEWS],
                  [ask("food", "Có đặc sản Hà Nội nào khác dễ đóng gói không?")],
                  [ask(EXPERT, "Kiểm tra bánh cốm")],
                  "Bạn cho mình biết hộp bánh nặng bao nhiêu nhé.")
    result = agent.ask(QUESTION + " Có tin gì mới về pin dự phòng?", AssistantSession())
    assert [s["service"] for s in agent.partners.calls] == ["food", "news", "food"]
    assert result.facts[0].conversation_id == result.facts[2].conversation_id != result.facts[1].conversation_id
    assert not result.answer.citations
    assert "Lưu ý khi đi máy bay" not in agent.core.ask.call_args.args[0]


def test_synthesis_retry_preserves_data_without_replaying_tool():
    agent = setup(ALL, [FOOD], [ask(EXPERT, "Kiểm tra món quà")],
                  ModelError("failed"), "Gợi ý bánh cốm. Điều kiện [D1, tr. 1]")
    agent.core.ask.return_value = POLICY
    reply = agent.ask(QUESTION, AssistantSession())
    assert reply.render() == "Gợi ý bánh cốm. Điều kiện [D1, tr. 1]"
    retry = json.loads(agent.planner.start.return_value.step.call_args.args[0])
    assert retry["previous_results"][1]["result"]["text"] == POLICY.render()
    agent.core.ask.assert_called_once()


def test_packing_advice_can_end_without_citing_an_unused_policy():
    advice = "Mang đôi giày đế bám tốt nếu bạn định đi bộ nhiều."
    agent = setup(ALL, [WEATHER], [TRAVEL], [DIRECT], advice)
    agent.core.ask.return_value = POLICY
    result = agent.ask("Cuối tuần này mình ra Hà Nội chơi 3 hôm, mang gì nhỉ?", AssistantSession())
    assert result.render() == advice and result.answer is POLICY
    assert not any(e["event"] == "validation" for e in agent.events)


@pytest.mark.parametrize("failure", [ModelError("down"), " ", "Nguồn [D99, tr. 1]"])
def test_final_and_recovery_are_reserved_after_all_tool_rounds(failure):
    agent = setup(ALL, [MISSING], [TRAVEL], [FOOD], [WEATHER], failure, "Mang áo mưa nhé.")
    result = agent.ask(QUESTION, AssistantSession())
    assert result.render() == "Mang áo mưa nhé."
    calls = agent.planner.start.return_value.step.call_args_list
    assert [c.kwargs["tool_choice"] for c in calls] == ["auto"] * 4 + ["none", "none"]
    assert len(agent.partners.calls) == len(json.loads(calls[-1].args[0])["previous_results"]) == 4
    assert result.facts[0].conversation_id == result.facts[3].conversation_id


def test_recovery_does_not_spend_a_tool_round():
    agent = setup(ALL, ModelError("down"), [MISSING], [TRAVEL], [FOOD], [WEATHER], "Mang áo mưa nhé.")
    assert agent.ask(QUESTION, AssistantSession()).render() == "Mang áo mưa nhé."
    assert len(agent.partners.calls) == 4


def test_planner_failure_cannot_trigger_automatic_handoff():
    agent = setup(ALL, ModelError("unavailable"), ModelError("still unavailable"))
    assert "thử lại" in agent.ask("Kiểm tra pin", AssistantSession()).render()
    agent.core.ask.assert_not_called()


@pytest.mark.parametrize("args,expected", [([], "parallel"), (["--pipeline", "single"], "single")])
def test_demo_pipeline(monkeypatch, args, expected):
    from scripts.demo import assistant
    from flight_baggage_agent.interfaces.cli.retrieval import agent_search

    monkeypatch.setattr("sys.argv", ["assistant.py", "--run-model", "--chat", *args])
    monkeypatch.setattr(assistant, "agent_backend", lambda opts: Mock(search_options=agent_search(opts)))
    monkeypatch.setattr(assistant.OpenRouterModel, "from_env", Mock())
    chat = Mock()
    monkeypatch.setattr(assistant, "chat", chat)
    assistant.main()
    core = chat.call_args.args[0].core
    assert core.pipeline == expected
    assert core.search_options.ontology and core.search_options.original
    assert bool(core.search_options.thresholds) == (expected == "parallel")


def test_new_session_isolated_and_followup_has_native_chat_roles():
    from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterChat

    transport = Mock()
    transport.request.side_effect = [
        {"role": "assistant", "content": "Bạn đi khi nào và ở đâu?"},
        {"role": "assistant", "content": "Bạn nên mang áo khoác."},
        {"role": "assistant", "content": "Có thể đi giày vải nếu trời khô."},
        {"role": "assistant", "content": "Gặp mưa nên đổi đôi khác."},
    ]
    agent = setup(ALL)
    agent.planner.start.side_effect = lambda system, tools, **kw: OpenRouterChat(transport, system, tools, **kw)
    first_session, second_session = AssistantSession(), AssistantSession()
    agent.ask("Có cần áo khoác dày?", first_session)
    agent.ask("Hà Nội từ mùng 2 đến mùng 4 tháng 1.", first_session)
    new_question = "Ngày 2/1 mình ra Hà Nội chơi, đi giày vải trắng ổn không?"
    agent.ask(new_question, second_session)
    agent.ask("Hôm sau đi đôi đó thì sao?", second_session)
    first, follow = [c.args[0] for c in transport.request.call_args_list[2:]]
    assert [m["role"] for m in first] == ["system", "user"]
    assert json.loads(first[1]["content"])["question"] == new_question
    assert [m["role"] for m in follow] == ["system", "user", "assistant", "user"]
    assert follow[1]["content"] == new_question
    assert "mùng 4" not in str(follow) and "áo khoác" not in str(follow)


@pytest.mark.parametrize("bad", [
    "Theo quy định, mang tối đa 100ml.", "Bánh này được phép xách tay.",
    "Xem [D401, tr. 1]", "Bạn không được ký gửi pin.",
])
def test_coordinator_cannot_publish_unsupported_claims(bad):
    agent = setup(ALL, bad, "Chưa có căn cứ để kết luận.")
    result = agent.ask("Hỏi một vật", AssistantSession())
    assert bad not in result.render()
    assert "feedback" in json.loads(agent.planner.start.return_value.step.call_args.args[0])


def test_original_is_a_tool_can_be_followed_by_more_calls():
    answer = "Mưa đấy!\n\nBạn cho mình xem nhãn pin nhé."
    agent = setup(ALL, [DIRECT], [WEATHER], answer)
    result = agent.ask(QUESTION, AssistantSession())
    assert result.render() == answer and result.answer is CLARIFY
    assert agent.partners.calls[0]["group"] == 13
    assert [event["event"] for event in agent.events] == [
        "decision", "expert", "observation", "decision", "partner", "observation", "final"
    ]
    assert all("respond" not in e["tools"] and "ask_user" not in e["tools"] for e in decisions(agent))


def test_peer_and_specialist_get_the_exact_questions_chosen_by_model():
    query = "Có món nào nhỏ gọn mua về làm quà cho bạn mình không?"
    subquestion = "Đi Vietnam Airlines, kiểm tra riêng bánh cốm mang về giúp tôi."
    agent = setup({8}, [ask("food", query)],
                  [ask(EXPERT, subquestion)],
                  "Bạn có ảnh nhãn bánh cốm không?")
    result = agent.ask(QUESTION, AssistantSession())
    assert result.render() == "Bạn có ảnh nhãn bánh cốm không?"
    assert next(e for e in agent.events if e["event"] == "partner")["sent"]["question"] == query
    assert agent.core.ask.call_args.args[0] == subquestion
    assert "question" in decisions(agent)[0]["calls"][0]["args"]


def test_partner_can_ask_for_clarification_across_user_turns():
    agent = setup({13}, [MISSING], "Bạn đi ngày nào?", [WEATHER], "Mang áo mưa nhé.")
    state = AssistantSession()
    first = agent.ask("Đến Hà Nội nên mặc gì?", state)
    clarification = agent.partners.samples[0]["ask_for_dates"]
    assert first.render() == "Bạn đi ngày nào?"
    assert agent.planner.start.return_value.step.call_args.args[1] == [{"text": clarification}]
    second = agent.ask("Từ 02 đến 04/01/2027.", state)
    context = json.loads(agent.planner.start.return_value.step.call_args_list[2].args[0])
    assert context["exchanges"] == [dict(turn=1, tool="weather", question=MISSING.args["question"],
                                         text=clarification)]
    assert "mưa" in second.facts[0].text
    assert first.facts[0].conversation_id == second.facts[0].conversation_id
    assert first.facts[0].trace_id != second.facts[0].trace_id
    requests = [e["sent"] for e in agent.events if e["event"] == "partner"]
    assert requests[1]["reply_to"] == first.facts[0].message_id
    assert requests[0]["message_id"] != requests[1]["message_id"]


def test_two_messages_to_one_agent_in_same_turn_and_an_independent_session():
    agent = setup({13}, [MISSING], [WEATHER], "Mang áo mưa.", [MISSING], "Bạn đi khi nào?")
    first, second = agent.ask(QUESTION, AssistantSession()).facts
    assert first.conversation_id == second.conversation_id and first.trace_id == second.trace_id
    other, = agent.ask("Hà Nội có mưa?", AssistantSession()).facts
    assert other.conversation_id != first.conversation_id
    context = json.loads(agent.planner.start.return_value.step.call_args_list[3].args[0])
    assert not agent.planner.start.call_args.kwargs["history"] and not context["exchanges"]


def test_launch_budget_enforced():
    agent = setup(ALL, [WEATHER, FOOD, TRAVEL, NEWS], [MISSING], "Mình chưa có thêm dự báo.")
    result = agent.ask(QUESTION, AssistantSession())
    assert len(result.facts) == 4
    assert "weather" not in decisions(agent)[1]["tools"]


def test_late_result_does_not_overwrite_newer_turn():
    state = AssistantSession()
    agent = setup(ALL, [DIRECT], "Kết quả [D1, tr. 1]")

    def other_turn(*args, **kwargs):
        state.core.history.append(("mới", "đã xong"))
        state.revision += 1
        return POLICY

    agent.core.ask.side_effect = other_turn
    assert "vừa thay đổi" in agent.ask("cũ", state).render()
    assert state.core.history == [("mới", "đã xong")]


def test_error_after_data_preserves_partial_even_if_outer_model_down():
    agent = setup(ALL, [TRAVEL, WEATHER, FOOD],
                  [ask(EXPERT, "Kiểm tra quà")],
                  ModelError("unavailable"), ModelError("still unavailable"))
    agent.core.ask.side_effect = ModelError("unavailable")
    reply = agent.ask(QUESTION, AssistantSession())
    assert "thử lại" in reply.render()
    assert [f.text for f in reply.facts] == [c["response"] for c in agent.partners.calls]
    agent.core.ask.assert_called_once()


def test_report_contains_sent_and_received_and_escapes_user_text(tmp_path):
    from scripts.demo.assistant_report import build

    agent = setup({13}, [WEATHER], "Áo khoác.")
    reply = agent.ask(QUESTION, AssistantSession())
    row = dict(case="one-13", turn=1, pipeline="parallel", model="sample", question="<script>alert(1)</script>",
               events=agent.events, requests={"core": 0, "supervisor": 2}, tokens=8, usage=[],
               online=[13], seconds=1.2, result=reply.render(), kind=None)
    (tmp_path / "sample.json").write_text(json.dumps(row), encoding="utf-8")
    build(tmp_path)
    text = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "team_13_weather_agent" in text and "Áo khoác." in text and "14–19°C" in text
    assert "<script>" not in text and "&lt;script&gt;" in text
    assert WEATHER.args["question"] in (tmp_path / "results.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("first", [[DIRECT], [ask(EXPERT, "Thử xách tay")]])
def test_unsubstantiated_insufficient_is_available_for_audit_but_not_published(first):
    agent = setup(set(), first, "Mình chưa đủ căn cứ để kết luận.")
    agent.core.ask.return_value = Answer("Bạn có thể mang món này.", {}, 2, [], [], "insufficient")
    state = AssistantSession()
    result = agent.ask("Món này có được xách tay không?", state)
    assert "có thể mang" not in result.render() and "chưa đủ căn cứ" in result.render()
    assert not state.core.history
    assert any(e.get("received", {}).get("kind") == "insufficient" for e in agent.events)
    assert "có thể mang" not in str(agent.planner.start.return_value.step.call_args.args[1])


def test_reject_bad_result_when_outer_model_was_already_unavailable():
    agent = setup(set(), ModelError("unavailable"), ModelError("down"))
    agent.core.ask.return_value = Answer("Bạn có thể mang món này.", {}, 2, [], [], "insufficient")
    assert "thử lại" in agent.ask("Kiểm tra thử", AssistantSession()).render()
    with pytest.raises(ModelError):
        agent.check("Kiểm tra một món", AssistantSession())


def test_transport_followup_uses_specialist_without_repeating_food_suggestion():
    check = "Hộp bánh cốm 500 g có được xách tay trên chuyến Vietjet Hà Nội – Đà Nẵng không?"
    agent = setup({8}, [FOOD], "Bạn cân nhắc bánh cốm nhé.", [ask(EXPERT, check)], CLARIFY.text)
    state = AssistantSession()
    agent.ask("Mình bay Vietjet từ Hà Nội về Đà Nẵng, mua đặc sản gì làm quà?", state)
    reply = agent.ask("Một hộp 500 g có xách tay được không?", state)
    assert [s["service"] for s in agent.partners.calls] == ["food"]
    assert agent.core.ask.call_args.args[0] == check
    assert reply.answer is CLARIFY


def test_model_replans_its_question_instead_of_fabricating_cabin_class():
    invented = "Hạng phổ thông, hành lý xách tay giới hạn gì?"
    revised = "Hành lý xách tay phụ thuộc hạng vé thế nào?"
    agent = setup(ALL, [ask(EXPERT, invented)],
                  [ask(EXPERT, revised)], "Bạn có vé không?")
    agent.ask(QUESTION, AssistantSession())
    agent.core.ask.assert_called_once()
    assert agent.core.ask.call_args.args[0] == revised
    assert "hạng vé" in agent.planner.start.return_value.step.call_args_list[1].args[1][0]["error"]


def test_peer_question_does_not_leak_personal_details():
    agent = setup(ALL, [ask("food", "Tìm món cho PNR AB1234")],
                  "Cần hỏi lại.")
    agent.ask("Hà Nội", AssistantSession())
    assert not agent.partners.calls


def test_last_sentence_in_freeform_answer_survives_long_answers():
    text = "A" * 2500 + " Bạn đi ngày nào?"
    agent = setup(ALL, text, "Mình đã nhận ngày.")
    state = AssistantSession()
    assert agent.ask("Tôi cần mang gì?", state).render() == text
    agent.ask("Ngày 2/1.", state)
    user, response = agent.planner.start.call_args.kwargs["history"][-1]
    assert user == "Tôi cần mang gì?"
    assert response.endswith("Bạn đi ngày nào?") and len(response) == 2000


@pytest.mark.parametrize("available,extra", [
    ([], []), (["news"], []), (["weather"], [PREPARATION]), (["travel"], [PREPARATION]),
    (["food"], [PURCHASES]), (["weather", "food"], [PREPARATION, PURCHASES]),
])
def test_backend_exposes_only_relevant_skill_names(available, extra):
    skill = next(tool for tool in declarations(available) if tool["name"] == LOAD_SKILL)
    assert skill["parametersJsonSchema"]["properties"]["name"]["enum"] == [PASSENGER, *extra]
    for name, spec in catalogue(["weather", "food"]).items():
        assert (spec.description in skill["description"]) == (name in [PASSENGER, *extra])
        assert spec.content not in str(skill)


def test_skill_only_delivered_on_demand_and_not_repeated():
    agent = setup({13}, [Call(LOAD_SKILL, {"name": PREPARATION})], [WEATHER], "Mang áo mưa.")
    agent.ask(QUESTION, AssistantSession())
    system, tools = agent.planner.start.call_args.args
    skill = catalogue(["weather"])[PREPARATION]
    assert skill.content not in system + str(tools)
    assert LOAD_SKILL not in system and PREPARATION not in system
    chat = agent.planner.start.return_value
    assert chat.step.call_args_list[1].args[1] == [{"name": PREPARATION, "content": skill.content}]
    assert PREPARATION not in str(chat.set_functions.call_args_list[0].args[0])
    assert "weather" in decisions(agent)[1]["tools"]
    assert len(agent.partners.calls) == 1


def test_unavailable_or_forged_skills_cannot_be_read():
    agent = setup({13}, [Call(LOAD_SKILL, {"name": name})
                         for name in (PURCHASES, "../assistant.md", "verify-policy-updates")],
                  "Bạn cần kiểm tra gì?")
    agent.ask("Chào bạn.", AssistantSession())
    results = agent.planner.start.return_value.step.call_args.args[1]
    assert len(results) == 3 and all("error" in r for r in results)
    assert not agent.partners.calls


def test_health_changed_while_choosing_skill():
    agent = setup({13}, [Call(LOAD_SKILL, {"name": PREPARATION})], "Bạn đi đâu?")
    agent.partners.health = Mock(side_effect=[agent.partners.health(), (), ()])
    agent.ask("Cần mang gì?", AssistantSession())
    assert PREPARATION in str(agent.planner.start.call_args.args[1])
    chat = agent.planner.start.return_value
    assert "error" in chat.step.call_args.args[1][0]
    tools = chat.set_functions.call_args.args[0]
    assert PREPARATION not in str(tools) and PASSENGER in str(tools)
    assert "weather" not in [t["name"] for t in tools]


def test_partner_message_is_redacted_and_expired_reply_is_not_injected():
    agent = setup({13}, [WEATHER], "Cần kiểm tra lại.", "Chưa có dự báo mới.")
    agent.partners.samples[0]["response"] = "PNR ABC123. Có mưa. Bạn ở quận nào?"
    state = AssistantSession()
    agent.ask(QUESTION, state)
    result, = agent.planner.start.return_value.step.call_args.args[1]
    assert result == {"text": "PNR …. Có mưa. Bạn ở quận nào?"}
    agent.clock = lambda: NOW + timedelta(hours=2)
    agent.ask("Quận Ba Đình.", state)
    assert json.loads(agent.planner.start.return_value.step.call_args.args[0])["exchanges"] == []


def test_conversation_through_chat_adapter_with_offline_responses():
    from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterChat

    def request_tool(uid, call):
        function = dict(name=call.name, arguments=json.dumps(call.args))
        return dict(role="assistant", tool_calls=[dict(id=uid, type="function", function=function)])

    agent = setup({13})
    transport = Mock()
    agent.planner.start.side_effect = lambda system, tools, **kw: OpenRouterChat(transport, system, tools, **kw)
    transport.request.side_effect = [
        request_tool("s", Call(LOAD_SKILL, {"name": PREPARATION})),
        request_tool("w1", MISSING), request_tool("w2", WEATHER),
        {"role": "assistant", "content": "Bạn mang thêm áo mưa nhé."},
    ]
    assert agent.ask(QUESTION, AssistantSession()).render() == "Bạn mang thêm áo mưa nhé."
    messages, tools = transport.request.call_args.args
    results = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
    assert results["s"]["name"] == PREPARATION
    assert results["w1"] == {"text": agent.partners.samples[0]["ask_for_dates"]}
    assert results["w2"] == {"text": agent.partners.samples[0]["response"]}
    assert tools and "conversation_id" not in str(messages)
