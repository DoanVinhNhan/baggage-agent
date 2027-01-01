"""Offline ontology builder. Generated concepts are retrieval hints, never regulations."""

import csv
import datetime
import hashlib
import json
import os
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(
    os.getenv("ONTOLOGY_OUT", HERE.parent if HERE.name == "code" else HERE / ".build")
)
REPO = Path(
    os.environ.get(
        "BAGGAGE_ROOT",
        str(
            next(
                (p for p in HERE.parents if (p / "data/raw/catalog.json").is_file()),
                Path.cwd(),
            )
        ),
    )
)
CACHE = OUT / "cache"
ART = OUT / "artifact"
EXT = OUT / "external"
for folder in (CACHE, ART, EXT, OUT / "checks"):
    folder.mkdir(parents=True, exist_ok=True)
MODEL = "deepseek/deepseek-v4-flash"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
TREE = {
    r["id"]: r
    for r in csv.DictReader(
        (HERE / "tree.tsv").read_text().splitlines(), delimiter="\t"
    )
}


def norm(t):
    return " ".join(unicodedata.normalize("NFC", t).casefold().split())


def fold(t):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", norm(t).replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def save(path, x):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(x, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def key():
    if os.getenv("OPENROUTER_API_KEY"):
        return os.environ["OPENROUTER_API_KEY"]
    for line in (REPO / ".env").read_text().splitlines():
        if line.startswith("OPENROUTER_API_KEY="):
            return line.partition("=")[2].strip().strip("'\"")
    raise RuntimeError("Missing OPENROUTER_API_KEY")


LOCK = threading.Lock()


def spent():
    return (
        sum(
            json.loads(t)["cost"]
            for t in (CACHE / "usage.jsonl").read_text().splitlines()
            if t
        )
        if (CACHE / "usage.jsonl").exists()
        else 0
    )


def call(
    label,
    system,
    prompt,
    limit,
    validate=lambda obj: isinstance(obj.get("rows"), list),
    temperature=0.25,
):
    """Never logs prompts, headers or key. Resume exactly identical requests only."""
    data = {
        "model": MODEL,
        "temperature": temperature,
        "max_tokens": limit,
        "reasoning": {"enabled": False},
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    }
    path = CACHE / (label + "-" + digest(dump(data))[:14] + ".json")
    if path.exists():
        obj = read(path)
        if validate(obj):
            return obj
    if os.getenv("ONTOLOGY_LIVE") != "1":
        raise RuntimeError(
            "Missing cached response "
            + label
            + ". Set ONTOLOGY_LIVE=1 to use OpenRouter."
        )
    import httpx

    for trial in range(3):
        with LOCK:
            if spent() >= float(os.getenv("ONTOLOGY_BUDGET", "0.50")):
                raise RuntimeError("Budget threshold reached")
        try:
            r = httpx.post(
                ENDPOINT,
                headers={"Authorization": "Bearer " + key()},
                json=data,
                timeout=95,
            )
            if r.status_code not in (429, 408, 500, 502, 503, 504):
                if r.status_code != 200:
                    raise RuntimeError("OpenRouter HTTP " + str(r.status_code))
            else:
                raise ValueError("HTTP " + str(r.status_code))
            payload = r.json()
            u = payload.get("usage", {})
            if u.get("cost") is None:
                raise RuntimeError("Usage cost missing. Abort.")
            record = {
                "task": label,
                "file": path.name,
                "model": payload.get("model"),
                "input": u.get("prompt_tokens"),
                "output": u.get("completion_tokens"),
                "cost": float(u["cost"]),
                "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            with LOCK, (CACHE / "usage.jsonl").open("a") as f:
                f.write(dump(record) + "\n")
            result = payload["choices"][0]
            if result.get("finish_reason") == "length":
                raise ValueError("length")
            obj = json.loads(
                result["message"]["content"]
                .strip()
                .removeprefix("```json")
                .removesuffix("```")
            )
            if not isinstance(obj, dict) or not validate(obj):
                raise ValueError("invalid format")
            save(path, obj)
            return obj
        except (KeyError, IndexError, ValueError, TypeError, httpx.TransportError) as e:
            print(
                "Retry",
                label,
                type(e).__name__,
                str(e)[:75] if isinstance(e, ValueError) else "",
                flush=True,
            )
            if trial == 2:
                raise RuntimeError("Failed " + label) from None
            if str(e) == "length":
                data["max_tokens"] += limit // 2
            time.sleep(2 ** (trial + 1))


def batch(fn, jobs, workers=8):
    jobs = list(jobs)
    results = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        runtime = {pool.submit(fn, j): j for j in jobs}
        for i, f in enumerate(as_completed(runtime), 1):
            try:
                results[runtime[f]] = f.result()
            except Exception:
                for t in runtime:
                    t.cancel()
                raise
            if i % 10 == 0 or i == len(jobs):
                print(i, "/", len(jobs), "USD", round(spent(), 6), flush=True)
    return {k: results[k] for k in jobs}
