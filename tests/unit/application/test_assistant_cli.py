"""No model or Registry connection required to exercise the passenger command."""

import sys
from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import Answer
from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.queries.agent_sources import Citation
from flight_baggage_agent.application.queries.assistant_tools import EXPERT
from flight_baggage_agent.interfaces.cli import assistant
from flight_baggage_agent.interfaces.cli.retrieval import agent_search


@pytest.mark.parametrize("pipeline", ["single", "parallel"])
def test_passenger_entry_uses_real_assistant_without_demo_partners(monkeypatch, capsys, pipeline):
    core, planner = Mock(), Mock()
    planner.start.return_value.step.side_effect = ["Mang áo mưa.", "Chọn áo gọn nhẹ.", "Chào bạn."]
    factory = Mock(side_effect=[core, planner])
    original = assistant.build_assistant
    created = []

    def build(library, **options):
        agent = original(library, model_factory=factory, **options)
        created.append(agent)
        return agent

    monkeypatch.setattr(assistant, "build_assistant", build)
    monkeypatch.setattr(assistant, "agent_backend", lambda args: Mock(search_options=agent_search(args)))
    monkeypatch.setattr(sys, "argv", ["flight-baggage-assistant", "--pipeline", pipeline, "--chat",
                                      "--text", "Dự báo có mưa, nên mang gì?"])
    turns = iter(["Loại nào?", "/reset", "Xin chào", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(turns))
    assistant.main()
    agent, = created
    assert agent.core.strict and agent.core.pipeline == pipeline and agent.partners is None
    assert [c.kwargs["history"] for c in planner.start.call_args_list] == [
        (), (("Dự báo có mưa, nên mang gì?", "Mang áo mưa."),), (),
    ]
    assert {t["name"] for t in planner.start.call_args.args[1]} == {EXPERT, "load_skill"}
    assert "Mang áo mưa." in capsys.readouterr().out
    core.start.assert_not_called()


def test_command_preserves_injected_partners_and_specialist_sources(monkeypatch, capsys):
    planner, partners = Mock(), Mock()
    partners.health.return_value = ()
    planner.start.return_value.step.side_effect = [
        [Call(EXPERT, {"question": "Ô gấp?"})], "Kiểm tra [D1, tr. 1]",
    ]
    original = assistant.build_assistant

    def build(library, **options):
        agent = original(library, model_factory=Mock(side_effect=[Mock(), planner]), **options)
        agent.core.ask = Mock(return_value=Answer("Trích dẫn [D1, tr. 1]",
                              {"D1, tr. 1": Citation("Nguồn mẫu", "Trang 1", "", True)},
                              1, [], [], "policy"))
        return agent

    monkeypatch.setattr(assistant, "build_assistant", build)
    monkeypatch.setattr(assistant, "agent_backend", lambda args: Mock(search_options=agent_search(args)))
    monkeypatch.setattr(sys, "argv", ["flight-baggage-assistant", "--text", "Ô gấp?"])
    assistant.main(partners=partners)
    result = capsys.readouterr().out
    assert partners.health.called and "Kiểm tra" in result
    assert "Nguồn mẫu" in result and "Thông tin tham khảo" in result
