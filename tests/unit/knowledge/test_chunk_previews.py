"""Check incremental generation and separation of summaries from evidence."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from flight_baggage_agent.knowledge.retrieval.chunk_previews import (
    FILENAME, clean_summary, load_previews,
)

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("build_chunk_previews", ROOT / "scripts/data/build_chunk_previews.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def test_checkpoints_bind_preview_to_chunk_id_and_original_text(tmp_path):
    path = tmp_path / FILENAME
    a = SimpleNamespace(chunk_id="a", text="old")
    b = SimpleNamespace(chunk_id="b", text="other")
    original = "Điều 12.4 nêu điều kiện mang thực phẩm theo người. " + "Đồ ăn " * 40 + "cho trẻ nhỏ."
    assert build.existing(path, [a, b]) == {}
    build.save(path, [a, b], {"a": original, "b": "Thông tin về thuốc."})
    assert build.existing(path, [b, a])["a"] == original
    b.text = "modified without changing id"
    assert load_previews(path, [b, a]) == {"a": original}
    a.chunk_id = "c"
    assert not load_previews(path, [a])


@pytest.mark.parametrize("value", [
    "", "Tài liệu…", "Tài liệu chưa hoàn chỉnh", "English text.", "出入境物品申报。",
    "Đoạn một. Đoạn hai. Đoạn ba.",
])
def test_validate_preview(value):
    with pytest.raises(ValueError):
        clean_summary(value)


def test_generation_retries_invalid_response_without_clipping(monkeypatch):
    chunk = SimpleNamespace(text="the original")
    answers = iter(["Wrong language.", "Nội dung về vận chuyển thuốc."])
    monkeypatch.setattr(build.time, "sleep", lambda _: None)

    def reply(request):
        body = json.loads(request.content)
        assert body["messages"][0] == {"role": "system", "content": build.PROMPT}
        assert body["messages"][1]["content"].startswith(chunk.text)
        content = json.dumps({"summary": next(answers)})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"cost": 0.01},
        })

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert build.generate(client, chunk) == ("Nội dung về vận chuyển thuốc.", 0.02, 2)


def test_previews_cover_whole_current_corpus():
    chunks = [c for _, group in build.load_sources(ROOT, build.load_pages(ROOT)) for c in group]
    path = ROOT / "data/processed" / FILENAME
    rows = json.loads(path.read_bytes())["items"]
    summaries = build.existing(path, chunks)
    assert set(rows) == set(summaries) == {c.chunk_id for c in chunks}
    assert all(rows[key]["summary"] == text for key, text in summaries.items())
