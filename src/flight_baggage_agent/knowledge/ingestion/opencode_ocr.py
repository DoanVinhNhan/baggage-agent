"""Zero-cost Vision OCR client powered by OpenCode free multimodal models.

Enforces three strict invariants from ``AGENTS.md`` & ``huy-data/guide.md``:
1. ``PrivacyGuard`` blocks sending restricted, licensed, or internal documents
   to third-party free cloud models (free models may log inputs).
2. ``resolve_live_free_vision_models`` filters ``models.dev`` to active,
   non-deprecated free models supporting image input.
3. Every OCR result is cached deterministically by SHA-256(image_bytes + prompt_version)
   under ``data/processed/ocr_cache/`` so repeated pipeline runs are 100% reproducible.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from flight_baggage_agent.knowledge.metadata.schema import (
    SourceDocumentMetadata,
    UsageRights,
)

OPENCODE_API_BASE = "https://opencode.ai/inference/openai/v1"
MODELS_DEV_URL = "https://models.dev/api.json"
OCR_PROMPT_VERSION = "v1"

# Active free vision models verified live on OpenCode Zen (non-deprecated).
DEFAULT_FREE_VISION_MODELS: tuple[str, ...] = (
    "deepseek-v4.1-flash-free",
    "nemotron-3.5-super-vl-free",
    "muse-ember-1.1-free",
    "mimo-v2.6-flash-free",
    "hy4-flash-free",
    "subq-savant-1.4-free",
)

AVIATION_OCR_PROMPT = (
    "Bạn là công cụ OCR chính xác tuyệt đối cho tài liệu quy định hàng không.\n"
    "Hãy chuyển toàn bộ nội dung trang tài liệu này sang Markdown tiếng Việt/tiếng Anh:\n"
    "1. Giữ nguyên văn từng con số, đơn vị (Wh, mAh, V, ml, kg, cm, %), mã văn bản và dấu tiếng Việt.\n"
    "2. Giữ nguyên cấu trúc tiêu đề mục, danh sách và ghi chú chân trang.\n"
    "3. Chuyển toàn bộ bảng biểu sang chuẩn GitHub Flavored Markdown Table (không bỏ sót hàng/cột).\n"
    "4. Không tóm tắt, không suy diễn, không thêm lời bình luận."
)

ALLOWED_FREE_CLOUD_OCR_RIGHTS: frozenset[UsageRights] = frozenset(
    {
        UsageRights.PUBLIC,
        UsageRights.PUBLIC_GUIDANCE_ONLY,
    }
)


class PrivacyGuard:
    """Blocks third-party free cloud OCR for non-public or sensitive documents."""

    @staticmethod
    def is_allowed_for_free_cloud_ocr(doc: SourceDocumentMetadata) -> bool:
        return doc.usage_rights in ALLOWED_FREE_CLOUD_OCR_RIGHTS

    @classmethod
    def ensure_allowed(cls, doc: SourceDocumentMetadata) -> None:
        if not cls.is_allowed_for_free_cloud_ocr(doc):
            raise PermissionError(
                f"PrivacyGuard từ chối gửi tài liệu '{doc.source_id}' "
                f"(usage_rights={doc.usage_rights.value}) lên OpenCode *-free model. "
                "Chỉ tài liệu 'public' hoặc 'public_guidance_only' mới được dùng cloud OCR miễn phí; "
                "tài liệu nội bộ phải xử lý local hoặc trên VM Google Colab Pro riêng biệt."
            )


def _extract_live_free_vision_models(models_dev_payload: dict) -> list[str]:
    opencode_models = models_dev_payload.get("opencode", {}).get("models", {})
    live: list[str] = []
    for model_id, info in opencode_models.items():
        if not isinstance(info, dict):
            continue
        if info.get("status") == "deprecated":
            continue
        cost = info.get("cost") or {}
        if cost.get("input", 1) != 0:
            continue
        modalities = (info.get("modalities") or {}).get("input") or []
        if "image" not in modalities:
            continue
        live.append(model_id)

    # Preserve our preferred priority order first, then any newly added live free VLM.
    priority = [m for m in DEFAULT_FREE_VISION_MODELS if m in live]
    remaining = sorted(m for m in live if m not in priority)
    return priority + remaining


def resolve_live_free_vision_models(
    *,
    cache_dir: Path | None = None,
    ttl_seconds: int = 86400,
    http_get: Callable[[str], dict] | None = None,
) -> list[str]:
    """Return active non-deprecated free vision model IDs on OpenCode."""
    cache_file = (cache_dir / "models_dev_free_vision.json") if cache_dir else None
    if cache_file and cache_file.is_file():
        age = time.time() - cache_file.stat().st_mtime
        if age <= ttl_seconds:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, list) and cached:
                    raw_cached = [str(x) for x in cached]
                    priority = [m for m in DEFAULT_FREE_VISION_MODELS if m in raw_cached]
                    remaining = [m for m in raw_cached if m not in priority]
                    return priority + remaining
            except Exception:
                pass

    try:
        if http_get is not None:
            payload = http_get(MODELS_DEV_URL)
        else:
            resp = httpx.get(MODELS_DEV_URL, timeout=10)
            resp.raise_for_status()
            payload = resp.json()
        models = _extract_live_free_vision_models(payload)
        if models:
            if cache_file is not None:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(
                    json.dumps(models, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            return models
    except Exception:
        pass

    return list(DEFAULT_FREE_VISION_MODELS)


@dataclass(frozen=True)
class OCRResult:
    markdown: str
    model: str
    cache_hit: bool
    cache_key: str


AsyncTransport = Callable[[str, bytes, str], Awaitable[str]]


class OpenCodeVisionOCR:
    """Async OpenCode Vision OCR client with deterministic SHA-256 disk caching."""

    def __init__(
        self,
        *,
        cache_dir: Path,
        models: list[str] | None = None,
        api_key: str | None = None,
        api_base: str = OPENCODE_API_BASE,
        max_concurrency: int = 4,
        transport: AsyncTransport | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.models = list(models) if models else list(DEFAULT_FREE_VISION_MODELS)
        self.api_key = api_key if api_key is not None else os.environ.get("OPENCODE_API_KEY")
        self.api_base = api_base.rstrip("/")
        self.max_concurrency = max(1, max_concurrency)
        self._transport = transport

    @staticmethod
    def build_cache_key(image_bytes: bytes, prompt_version: str = OCR_PROMPT_VERSION) -> str:
        h = hashlib.sha256()
        h.update(prompt_version.encode("utf-8"))
        h.update(b":")
        h.update(image_bytes)
        return h.hexdigest()

    def _cache_path(self, cache_key: str) -> Path:
        return self.cache_dir / f"{cache_key}.json"

    def get_cached(self, image_bytes: bytes) -> OCRResult | None:
        key = self.build_cache_key(image_bytes)
        path = self._cache_path(key)
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return OCRResult(
            markdown=data["markdown"],
            model=data["model"],
            cache_hit=True,
            cache_key=key,
        )

    def _save_cache(self, cache_key: str, model: str, markdown: str) -> None:
        path = self._cache_path(cache_key)
        path.write_text(
            json.dumps(
                {
                    "cache_key": cache_key,
                    "prompt_version": OCR_PROMPT_VERSION,
                    "model": model,
                    "markdown": markdown,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    async def _call_http(self, model: str, image_bytes: bytes, prompt: str) -> str:
        if not self.api_key:
            raise RuntimeError("OPENCODE_API_KEY is not configured")
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": model,
            "temperature": 0.0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{b64}"},
                        },
                    ],
                }
            ],
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                f"{self.api_base}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"Empty choices returned by model {model}")
        content = choices[0].get("message", {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError(f"Empty OCR text returned by model {model}")
        return content.strip()

    async def _call_cli(self, model: str, image_bytes: bytes, prompt: str) -> str:
        full_model = model if "/" in model else f"opencode/{model}"
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(image_bytes)
            tmp_path = Path(tmp.name)

        def _run_subprocess() -> str:
            exe = shutil.which("opencode") or "opencode"
            cmd = [
                exe,
                "run",
                "--standalone",
                "-m",
                full_model,
                "-f",
                str(tmp_path),
                prompt,
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                stdout_txt, stderr_txt = proc.communicate(timeout=45)
            except subprocess.TimeoutExpired as exc:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        check=False,
                    )
                else:
                    proc.kill()
                try:
                    proc.communicate(timeout=3)
                except Exception:
                    pass
                raise RuntimeError(f"opencode CLI timed out after 45s for {full_model}") from exc
            if proc.returncode != 0:
                raise RuntimeError(
                    f"opencode CLI exited with {proc.returncode}: {(stderr_txt or '').strip()}"
                )
            out = (stdout_txt or "").strip()
            if not out:
                raise RuntimeError(f"opencode CLI returned empty output for {full_model}")
            return out

        try:
            return await asyncio.to_thread(_run_subprocess)
        finally:
            tmp_path.unlink(missing_ok=True)

    async def ocr_image(
        self,
        image_bytes: bytes,
        *,
        doc: SourceDocumentMetadata,
        prompt: str = AVIATION_OCR_PROMPT,
    ) -> OCRResult:
        PrivacyGuard.ensure_allowed(doc)
        key = self.build_cache_key(image_bytes)
        cached = self.get_cached(image_bytes)
        if cached is not None:
            return cached

        errors: list[str] = []
        for model in self.models:
            try:
                if self._transport is not None:
                    text = await self._transport(model, image_bytes, prompt)
                elif self.api_key:
                    text = await self._call_http(model, image_bytes, prompt)
                else:
                    text = await self._call_cli(model, image_bytes, prompt)
                cleaned = text.strip()
                if cleaned:
                    self._save_cache(key, model, cleaned)
                    return OCRResult(markdown=cleaned, model=model, cache_hit=False, cache_key=key)
            except Exception as exc:
                errors.append(f"{model}: {exc}")

        raise RuntimeError(
            "Tất cả OpenCode free vision models đều thất bại khi OCR: " + " | ".join(errors)
        )

    async def ocr_batch(
        self,
        items: list[tuple[int, bytes]],
        *,
        doc: SourceDocumentMetadata,
        prompt: str = AVIATION_OCR_PROMPT,
    ) -> dict[int, OCRResult]:
        PrivacyGuard.ensure_allowed(doc)
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def _worker(page_num: int, img_bytes: bytes) -> tuple[int, OCRResult]:
            async with semaphore:
                res = await self.ocr_image(img_bytes, doc=doc, prompt=prompt)
                return page_num, res

        results = await asyncio.gather(*(_worker(p, b) for p, b in items))
        return dict(results)
