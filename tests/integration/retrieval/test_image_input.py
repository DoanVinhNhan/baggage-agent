"""Image attachments stay with the proper passenger turn, even across tool calls."""

import base64
import json
import sys
from unittest.mock import Mock

import httpx
import pytest
from PIL import Image

from flight_baggage_agent.__main__ import main
from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent, Session
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.queries.agent_tools import declaration
from flight_baggage_agent.infrastructure.llm.agent import GeminiChat
from flight_baggage_agent.infrastructure.llm.images import PassengerImages
from flight_baggage_agent.infrastructure.llm.openrouter import DEFAULT_MODEL, DEFAULT_VISION_MODEL, OpenRouterModel
from flight_baggage_agent.interfaces.cli.agent import read_image


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "offline-key")
    monkeypatch.setenv("LLM_MODEL", DEFAULT_MODEL)
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("network")))


def picture(tmp_path, name="ảnh mẫu.jpg"):
    photo = tmp_path / name
    Image.new("RGB", (4, 5)).save(photo)
    return photo


def response(message, reason="stop"):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": reason, "message": {"role": "assistant", **message}}],
        "usage": {"total_tokens": 15, "cost": 0.0001},
    })


def test_chat_multiple_attachments_and_reset(monkeypatch, tmp_path, capsys):
    photos = [picture(tmp_path, name) for name in ("a.jpg", "b.png", "c d.webp")]
    monkeypatch.setattr(sys, "argv", [
        "flight-baggage-agent", "--image", str(photos[0]), "--image", str(photos[1]),
        "--backend", "bm25", "--diagnostic", "--trace",
    ])
    turns = iter(["Mang được không?", f"/image {photos[2]}", "Thêm cái này nữa", "Mình bay nội địa",
                  f"/image {photos[0]}", "/reset", "Câu mới", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(turns))
    requests = []

    def post(url, **kwargs):
        req = kwargs["json"]
        requests.append(req)
        reply = ('{"route":"clarify","focus":"Thiếu thông tin"}'
                 if len(requests) % 2 else "Bạn đi đâu?")
        return response({"content": reply})

    monkeypatch.setattr(httpx, "post", post)
    main()
    captured = capsys.readouterr()
    assert "Ảnh · 2 mới · 0 trong lịch sử" in captured.err
    assert "Ảnh · 0 mới · 3 trong lịch sử" in captured.err
    assert len(requests) == 8
    data = [base64.b64encode(path.read_bytes()).decode() for path in photos]
    for index, req in enumerate(requests):
        turn = index // 2
        assert req["model"] == (DEFAULT_MODEL if turn == 3 else DEFAULT_VISION_MODEL)
        contents = [m["content"] for m in req["messages"] if m["role"] == "user"]
        actual = [
            [part["image_url"]["url"].split(",")[1] for part in content[1:]]
            if isinstance(content, list) else [] for content in contents
        ]
        assert actual == ([[data[0], data[1]], [data[2]], []][:turn + 1] if turn < 3 else [[]])
    for value in data:
        assert value not in captured.err + captured.out


def test_original_bytes_mime_and_invalid_file(tmp_path):
    photo = picture(tmp_path)
    renamed = photo.rename(tmp_path / "fake.png")
    image = read_image(renamed)
    assert image.media_type == "image/jpeg" and image.data == renamed.read_bytes()
    renamed.write_bytes(b"not an image")
    with pytest.raises(ValueError, match="JPEG"):
        read_image(renamed)
    with pytest.raises(ValueError, match="tệp ảnh"):
        read_image(photo)


def test_single_replacement_and_synthesis_keep_the_image(monkeypatch, tmp_path):
    image = read_image(picture(tmp_path))
    tool_call = {"id": "abc", "type": "function", "function": {"name": "read", "arguments": "{}"}}
    send = Mock(side_effect=[
        response({"content": None, "tool_calls": [tool_call]}, "tool_calls"),
        response({"content": "đã đọc"}), response({"content": "kết luận"}),
    ])
    monkeypatch.setattr(httpx, "post", send)
    chat = OpenRouterModel.from_env().start("system", [declaration("read")], images=((image,),))
    chat.step("first", [], tool_choice="auto")
    chat.replace_question("updated")
    chat.step(None, [{"matches": []}], tool_choice="auto")
    chat.reset_context("synthesis", ())
    chat.step("final", [], tool_choice="none")
    for call, text in zip(send.call_args_list, ("first", "updated", "final"), strict=True):
        req = call.kwargs["json"]
        assert req["model"] == DEFAULT_VISION_MODEL
        body, photo = req["messages"][1]["content"]
        assert body["text"] == text
        assert base64.b64decode(photo["image_url"]["url"].split(",")[1]) == image.data


def test_gemini_image_in_fork(tmp_path):
    image = read_image(picture(tmp_path))
    model = Mock()
    model.request.return_value = {"content": {"parts": [{"text": "ok"}]}}
    chat = GeminiChat(model, "prompt", [], images=PassengerImages(((image,),)))
    chat.fork("review", []).step("text", [], tool_choice="none")
    result = model.request.call_args.args[0]["contents"][0]["parts"]
    assert result[0] == {"text": "text"}
    assert result[1]["inlineData"]["mimeType"] == "image/jpeg"
    assert base64.b64decode(result[1]["inlineData"]["data"]) == image.data


def test_expired_and_failed_turns_do_not_leak_images(monkeypatch, tmp_path):
    image = read_image(picture(tmp_path))
    send = Mock(side_effect=[httpx.Response(503)] + [response({"content": "ok"}) for _ in range(7)])
    monkeypatch.setattr(httpx, "post", send)
    agent = BaggageAgent(OpenRouterModel.from_env(), Mock(), strict=False, max_requests=1)
    session = Session()
    with pytest.raises(ModelError):
        agent.ask("Lỗi", session, images=(image,))
    assert not session.history and not session.image_history
    agent.ask("Ảnh", session, images=(image,))
    for i in range(6):
        agent.ask(f"Câu {i}", session)
    assert not session.image_history
    assert send.call_args.kwargs["json"]["model"] == DEFAULT_MODEL
    assert "image_url" not in json.dumps(send.call_args.kwargs["json"])
