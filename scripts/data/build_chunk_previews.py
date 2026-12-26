"""Generate Vietnamese navigation summaries once, separately from the search indexes."""

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/data"))
from build_document_guides import ENDPOINT, MODEL, load_pages, load_sources  # noqa: E402

from flight_baggage_agent.knowledge.retrieval.chunk_previews import (  # noqa: E402
    FILENAME, VERSION, clean_summary, fingerprint, load_previews,
)

PROMPT = (
    "Tóm tắt bằng tiếng Việt những vấn đề mà đoạn tài liệu này đề cập để hỗ trợ tra cứu. "
    "Viết 1–2 câu ngắn, bao quát các chủ đề và mục đích liên quan. "
    "Không đưa ra kết luận nghiệp vụ hoặc liệt kê chi tiết."
)
METADATA = {"version": VERSION, "model": MODEL, "prompt": PROMPT}
FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "chunk_preview", "strict": True,
        "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {"summary": {"type": "string"}}, "required": ["summary"],
        },
    },
}


def generate(client, chunk, *, prompt=PROMPT):
    payload = {
        "model": MODEL, "temperature": 0.1, "reasoning": {"enabled": False},
        "provider": {"require_parameters": True}, "response_format": FORMAT,
        "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": chunk.text}],
    }
    cost = 0.0
    for attempt in range(4):
        if attempt:
            time.sleep(2 ** attempt)
        try:
            response = client.post(ENDPOINT, json=payload)
            response.raise_for_status()
            data = response.json()
            cost += float((data.get("usage") or {}).get("cost") or 0)
            choice = data["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ValueError("Phản hồi không hoàn chỉnh.")
            raw = json.loads(choice["message"]["content"])
            try:
                summary = clean_summary(raw["summary"])
            except ValueError:
                # Repeat the language/length instruction after foreign-language text.
                payload["messages"][-1]["content"] = (
                    chunk.text + "\n\nTóm tắt đoạn trên bằng 1–2 câu tiếng Việt. "
                    "Chỉ viết tiếng Việt trong trường summary."
                )
                continue
            return summary, cost, attempt + 1
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (408, 429, 500, 502, 503, 504):
                raise
        except (httpx.TransportError, KeyError, IndexError, ValueError, TypeError):
            pass
    return None, cost, 4


def existing(path, chunks, metadata=METADATA):
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if any(data.get(key) != value for key, value in metadata.items()):
        raise ValueError("Khác phiên bản, model hoặc prompt tạo tóm tắt.")
    return load_previews(path, chunks)


def save(path, chunks, summaries, metadata=METADATA):
    rows = {
        c.chunk_id: {"sha256": fingerprint(c), "summary": summaries[c.chunk_id]}
        for c in chunks if c.chunk_id in summaries
    }
    partial = path.with_suffix(".tmp")
    partial.write_text(
        json.dumps({**metadata, "items": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    partial.replace(path)


def main():
    parser = argparse.ArgumentParser(description="Kiểm tra preview cho từng đoạn tài liệu.")
    parser.add_argument("--generate", action="store_true", help="Gọi OpenRouter có phí cho đoạn còn thiếu.")
    parser.add_argument("--workers", type=int, choices=range(1, 25), default=8)
    args = parser.parse_args()
    # Validate public usage rights, source checksums and page bindings before any API call.
    docs = load_sources(ROOT, load_pages(ROOT))
    chunks = [c for _, group in docs for c in group]
    return build(chunks, FILENAME, METADATA, args, parser)


def build(chunks, filename, metadata, args, parser):
    dest = ROOT / "data/processed" / filename
    summaries = existing(dest, chunks, metadata)
    print(f"{filename} · {len(summaries)}/{len(chunks)} tóm tắt hợp lệ.", flush=True)
    if not args.generate:
        return int(len(summaries) != len(chunks) or
                   len(json.loads(dest.read_bytes())["items"]) != len(chunks))

    checkpoint = ROOT / ".cache" / filename
    checkpoint.parent.mkdir(exist_ok=True)
    summaries = {**existing(checkpoint, chunks, metadata), **summaries}
    pending = [c for c in chunks if c.chunk_id not in summaries]
    if not pending:
        save(dest, chunks, summaries, metadata)
        return 0
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        parser.error("Thiếu OPENROUTER_API_KEY.")
    print(f"Cần tạo {len(pending)} đoạn.", flush=True)
    cost = 0.0
    calls = 0
    with httpx.Client(headers={"Authorization": "Bearer " + key}, timeout=90) as client:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = {pool.submit(generate, client, c, prompt=metadata["prompt"]): c.chunk_id for c in pending}
            try:
                for i, future in enumerate(as_completed(jobs), 1):
                    cid = jobs[future]
                    summary, price, attempts = future.result()
                    cost += price
                    calls += attempts
                    if summary:
                        summaries[cid] = summary
                    else:
                        print(f"Chưa tạo được {cid}", flush=True)
                    if i % 50 == 0 or i == len(pending):
                        save(checkpoint, chunks, summaries, metadata)
                        print(f"{len(summaries)}/{len(chunks)} | {calls} requests | {cost:.8f} USD", flush=True)
            except BaseException:
                for future in jobs:
                    future.cancel()
                save(checkpoint, chunks, summaries, metadata)
                raise
    if len(summaries) != len(chunks):
        return 1
    save(dest, chunks, summaries, metadata)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
