"""Inbound capabilities exercised with scripted models and offline partner fixtures."""

from unittest.mock import Mock

import pytest

from scripts.demo.assistant import NOW, SamplePartners
from flight_baggage_agent.application.orchestrators.baggage_agent import Answer
from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession, BaggageAssistant,
)
from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.ports.baggage import AGENT_ID, Capability
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.queries.agent_sources import Citation
from flight_baggage_agent.application.queries.assistant_tools import CLARIFY, EXPERT
from flight_baggage_agent.interfaces.broker.baggage_handler import answer_request
from flight_baggage_agent.interfaces.contracts.v1 import CONTRACT_VERSION, RESPONSE

WEATHER = Call("weather", {"question": "Hà Nội ngày 02/01/2027 có mưa không?"})
CHECK = Call(EXPERT, {"question": "Ô gấp xách tay thì sao?"})
SOURCE = Citation("Tài liệu mẫu", "Trang 1", "https://example.org/source", True, version="1")
POLICY = Answer("Xem điều kiện [D1, tr. 1]", {"D1, tr. 1": SOURCE}, 2, [], [], "policy")


def setup(*steps, online=(4, 8, 13)):
    core, planner = Mock(strict=True), Mock()
    core.ask.return_value = POLICY
    planner.start.return_value.step.side_effect = steps
    partners = SamplePartners(online)
    partners.query = Mock(wraps=partners.query)
    return BaggageAssistant(core, planner, partners, clock=lambda: NOW)


def submit(agent, capability=Capability.PACKING, *, session=None, sender="caller",
           question="Mang gì đi Hà Nội?", trace="trace-1", **fields):
    payload = dict(contract_version=CONTRACT_VERSION, capability=capability.value,
                   question=question, **fields)
    answer = answer_request(agent, payload, sender=sender, trace_id=trace,
                            session=session or AssistantSession())
    RESPONSE.validate_python(answer)
    return answer


@pytest.mark.parametrize("capability,focus", [
    (Capability.CHECK, "từng vật"),
    (Capability.ALLOWANCE, "hạn mức"),
])
def test_direct_services_pass_whole_input_and_citations_without_discovery(capability, focus):
    agent = setup()
    agent.partners.health = Mock(side_effect=AssertionError("unexpected discovery"))
    question = "Một vali và túi máy ảnh, xách tay hay ký gửi?"
    body = submit(agent, capability, question=question, context="Vé ghi 7 kg, PNR ABC123")
    args, kwargs = agent.core.ask.call_args
    assert question in args[0] and "7 kg" in args[0] and "ABC123" not in args[0]
    assert focus in kwargs["focus"]
    assert body["capability"] == capability and body["status"] == "ok"
    assert body["sources"] == [dict(label="D1, tr. 1", title=SOURCE.title, url=SOURCE.url,
                                    locator=SOURCE.locator, version="1", advisory=True)]
    assert body["contributors"] == [] and body["mock"] is False
    agent.planner.start.assert_not_called()


def test_packing_can_consult_other_teams_and_the_expert_in_one_turn():
    agent = setup([WEATHER], [CHECK], "Chuẩn bị đồ đi mưa. Xem điều kiện [D1, tr. 1]")
    body = submit(agent, sender="team04_planner", context="Chuyến đi ngày 02/01/2027")
    tools = {tool["name"] for tool in agent.planner.start.call_args.args[1]}
    assert {"weather", "food", EXPERT, CLARIFY} <= tools and "travel" not in tools
    endpoint, request = agent.partners.query.call_args.args
    assert endpoint.agent_id == "team_13_weather_agent"
    assert request.question == WEATHER.args["question"] and request.trace_id == "trace-1"
    assert request.via == ("team04_planner", AGENT_ID)
    assert "mưa" in agent.planner.start.return_value.step.call_args_list[1].args[1][0]["text"]
    assert body["sources"][0]["title"] == SOURCE.title
    assert body["contributors"] == [dict(agent_id=endpoint.agent_id, capability="forecast")]
    assert body["mock"] is True
    agent.core.ask.assert_called_once()


@pytest.mark.parametrize("call,group", [
    (Call("food", {"question": "Mua quà gì ở Hà Nội?"}), 8),
    (Call("travel", {"question": "Đi bộ ở đâu?"}), 4),
    (Call("news", {"question": "Tin hành lý mới?"}), 10),
    (WEATHER, 13),
])
def test_partner_context_remains_distinct_from_policy_evidence(call, group):
    agent = setup([call], "Gợi ý theo chuyến đi.", online=(group,))
    body = submit(agent)
    assert body["contributors"] and not body["sources"]
    assert agent.partners.calls[0]["group"] == group
    agent.core.ask.assert_not_called()


def test_filter_entire_path_even_when_model_requests_a_forbidden_tool():
    travel = Call("travel", {"question": "Gợi ý hoạt động"})
    agent = setup([travel, WEATHER], "Bạn mang thêm một lớp áo nhẹ nhé.")
    body = submit(agent, sender="team04_planner", via=["team_13_weather_agent"])
    assert "travel" not in {tool["name"] for tool in agent.planner.start.call_args.args[1]}
    assert not body["contributors"]
    agent.partners.query.assert_not_called()


def test_depth_limit_still_allows_local_advice():
    agent = setup("Bạn có thể dùng đồ sẵn có.")
    agent.partners.health = Mock(side_effect=AssertionError("lookup beyond budget"))
    assert submit(agent, via=["a", "b", "caller"])["status"] == "ok"


def test_followup_keeps_peer_thread_and_can_switch_capabilities():
    ask = Call(CLARIFY, {"question": "Bạn ở Hà Nội ngày nào?"})
    agent = setup([Call("weather", {"question": "Hà Nội có mưa không?"})], [ask],
                  [WEATHER], "Mang áo mưa nhé.")
    session = AssistantSession()
    first = submit(agent, session=session)
    assert first["status"] == "needs_information" and first["next_question"] == ask.args["question"]
    second = submit(agent, session=session, question="Ngày 02/01/2027", trace="trace-2")
    assert second["status"] == "ok"
    requests = [call.args[1] for call in agent.partners.query.call_args_list]
    assert requests[0].conversation_id == requests[1].conversation_id
    assert requests[1].reply_to and requests[1].trace_id == "trace-2"
    agent.core.ask.return_value = Answer("Còn 0,8 kg theo số liệu bạn nêu.", {}, 1, [], [], "calculation")
    third = submit(agent, Capability.ALLOWANCE, question="7 kg trừ 6,2 kg?", session=session)
    assert third["status"] == "ok" and third["sources"] == []
    assert agent.core.ask.call_args.args[1].history[-1][1] == second["answer"]
    assert session.revision == 3


def test_missing_source_is_not_a_request_to_fill_a_form():
    agent = setup()
    agent.core.ask.side_effect = [
        Answer("Bạn đi hãng nào?", {}, 1, [], [], "clarify"),
        Answer("Chưa tìm được tài liệu phù hợp.", {}, 1, [], [], "insufficient"),
    ]
    session = AssistantSession()
    assert submit(agent, Capability.CHECK, session=session)["next_question"] == "Bạn đi hãng nào?"
    result = submit(agent, Capability.CHECK, session=session, question="Vietnam Airlines")
    assert result["status"] == "insufficient_information" and "next_question" not in result


def test_transient_failure_does_not_commit_history():
    agent = setup(ModelError("offline"), ModelError("offline"))
    session = AssistantSession()
    with pytest.raises(ModelError):
        submit(agent, session=session)
    assert session == AssistantSession()


def test_malformed_path_never_reaches_planner():
    agent = setup()
    assert submit(agent, via=[AGENT_ID])["error"]["code"] == "routing_loop"
    agent.planner.start.assert_not_called()


def tools_and_skills(tools):
    by_name = {t["name"]: t for t in tools}
    names = by_name["load_skill"]["parametersJsonSchema"]["properties"]["name"]["enum"]
    return set(by_name) - {EXPERT, CLARIFY, "load_skill"}, set(names)


@pytest.mark.parametrize("online,services,skills", [
    ((), set(), set()),
    ((10,), {"news"}, set()),
    ((13,), {"weather"}, {"advise-baggage-preparation"}),
    ((4,), {"travel"}, {"advise-baggage-preparation"}),
    ((8,), {"food"}, {"assess-travel-purchases"}),
    ((4, 8, 10, 13), {"weather", "travel", "food", "news"},
     {"advise-baggage-preparation", "assess-travel-purchases"}),
])
def test_inbound_keeps_existing_dynamic_catalogue(online, services, skills):
    agent = setup("Đã tư vấn.", online=online)
    submit(agent)
    tools = agent.planner.start.call_args.args[1]
    assert tools_and_skills(tools) == (services, skills | {"advise-passenger"})


def test_availability_changes_between_planning_and_execution():
    agent = setup(online={13})
    chat = agent.planner.start.return_value
    food = Call("food", {"question": "Hà Nội có món gì làm quà?"})

    def decide(*args, **kwargs):
        if chat.step.call_count == 1:
            agent.partners.online = {8}
            return [WEATHER]
        if chat.step.call_count == 2:
            assert "error" in args[1][0]
            return [food]
        return "Bạn có thể cân nhắc bánh cốm."

    chat.step.side_effect = decide
    body = submit(agent)
    initial = tools_and_skills(agent.planner.start.call_args.args[1])
    updated = tools_and_skills(chat.set_functions.call_args_list[0].args[0])
    assert initial == ({"weather"}, {"advise-passenger", "advise-baggage-preparation"})
    assert updated == ({"food"}, {"advise-passenger", "assess-travel-purchases"})
    assert [c["service"] for c in agent.partners.calls] == ["food"]
    assert body["contributors"][0]["agent_id"] == "team_08_food"


def test_another_provider_of_the_same_service_stays_visible():
    agent = setup([Call("travel", {"question": "Đi bộ ở đâu?"})], "Chọn giày đi bộ.", online={4, 5})
    submit(agent, sender="team_05_travel_hanoi")
    assert [c["group"] for c in agent.partners.calls] == [4]


def test_stale_consultation_cannot_overwrite_a_newer_turn():
    agent = setup()
    state = AssistantSession()

    def concurrent(*args, **kwargs):
        state.revision += 1
        state.history.append({"user": "Lượt khác"})
        return POLICY

    agent.core.ask.side_effect = concurrent
    with pytest.raises(ValueError, match="Phiên vừa thay đổi"):
        submit(agent, Capability.CHECK, session=state)
    assert state.history == [{"user": "Lượt khác"}]
