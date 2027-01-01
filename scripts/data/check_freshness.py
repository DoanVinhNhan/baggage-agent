"""Regulatory & policy freshness radar ($0, local/public HTTP only).

Combines three non-destructive checks:
1. Local catalog SLA check (review_interval_days, expiring soon, unverified, partially_repealed).
2. Public URL drift detection for active sources with ``official_url`` (PDF SHA-256 or cleaned HTML hash).
3. CAAV portal radar scanning CAAV's legal catalog & latest documents pages for baggage-relevant laws.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.metadata.schema import (  # noqa: E402
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
    VerificationStatus,
)

CAAV_RADAR_URLS: tuple[str, ...] = (
    "https://caa.gov.vn/pho-bien-phap-luat/tong-hop-danh-muc-cac-van-ban-quy-pham-phap-luat-ve-hang-khong-dan-dung-viet-nam-20261021085825889.htm",
    "https://caa.gov.vn/van-ban.htm",
)

RELEVANT_CAAV_KEYWORDS: tuple[str, ...] = (
    "hành lý",
    "nguy hiểm",
    "lithium",
    "sạc dự phòng",
    "vận tải hàng không",
    "an ninh",
    "hành khách",
    "48/2026",
    "208/2026",
    "1541",
    "3557",
    "130/2025",
    "51/2026",
)

_DOC_NUMBER_RE = re.compile(
    r"\b(\d{1,4}/(?:\d{4}/)?(?:QH\d+|NĐ-CP|TT-[A-ZĐ]+|QĐ-[A-ZĐ]+|CT-[A-ZĐ]+|VBHN-[A-ZĐ]+))\b",
    re.IGNORECASE,
)

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}


def normalize_html_for_hash(html_text: str) -> str:
    """Strip dynamic chrome, scripts, nav, and whitespace so HTML drift check ignores CSRF/timestamps."""
    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form", "iframe"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_catalog_sla(
    catalog: SourceCatalog,
    *,
    reference_date: date | None = None,
    expiring_within_days: int = 30,
) -> list[dict[str, Any]]:
    """Evaluate freshness SLA, expiry horizon, and verification state for each catalog entry."""
    ref = reference_date or date.today()
    results: list[dict[str, Any]] = []

    for doc in catalog.documents:
        anchor = doc.last_verified_at or doc.collected_date
        days_since_verified = (ref - anchor).days

        if doc.effective_status in {EffectiveStatus.EXPIRED, EffectiveStatus.SUPERSEDED}:
            status = "INACTIVE_HISTORICAL"
        elif doc.effective_status in {EffectiveStatus.DRAFT, EffectiveStatus.SUSPENDED}:
            status = "BLOCKED_STATUS"
        elif doc.effective_status == EffectiveStatus.PARTIALLY_REPEALED:
            status = "PARTIALLY_REPEALED"
        elif doc.effective_to is not None and doc.effective_to < ref:
            status = "EXPIRED_BY_DATE"
        elif doc.is_stale(ref):
            status = "STALE"
        elif doc.effective_to is not None and (doc.effective_to - ref).days <= expiring_within_days:
            status = "EXPIRING_SOON"
        elif doc.verification_status in {VerificationStatus.UNVERIFIED, VerificationStatus.PRELIMINARY}:
            status = "UNVERIFIED"
        else:
            status = "OK"

        results.append(
            {
                "source_id": doc.source_id,
                "document_number": doc.document_number,
                "effective_status": doc.effective_status.value,
                "verification_status": doc.verification_status.value,
                "last_verified_at": anchor.isoformat(),
                "days_since_verified": days_since_verified,
                "review_interval_days": doc.review_interval_days,
                "status": status,
            }
        )
    return results


def _local_clean_hash(doc: SourceDocumentMetadata, repo_root: Path) -> str | None:
    raw_path = repo_root / doc.file_path
    if not raw_path.is_file():
        return None
    if raw_path.suffix.lower() in {".html", ".htm"}:
        html_text = raw_path.read_text(encoding="utf-8", errors="replace")
        return sha256_text(normalize_html_for_hash(html_text))
    return doc.sha256


def check_public_urls(
    catalog: SourceCatalog,
    *,
    repo_root: Path = REPO_ROOT,
    client: httpx.Client | None = None,
    timeout: float = 25.0,
) -> list[dict[str, Any]]:
    """Compare live public official_url responses against stored raw files."""
    results: list[dict[str, Any]] = []
    owns_client = client is None
    active_client = client or httpx.Client(headers=_BROWSER_HEADERS, follow_redirects=True, timeout=timeout)

    try:
        for doc in catalog.documents:
            if not doc.official_url:
                continue
            if doc.effective_status in {EffectiveStatus.EXPIRED, EffectiveStatus.SUPERSEDED, EffectiveStatus.DRAFT}:
                continue

            local_path = repo_root / doc.file_path
            is_html = local_path.suffix.lower() in {".html", ".htm"}
            local_hash = _local_clean_hash(doc, repo_root)

            try:
                resp = active_client.get(doc.official_url)
                if resp.status_code >= 400:
                    results.append(
                        {
                            "source_id": doc.source_id,
                            "url": doc.official_url,
                            "http_status": resp.status_code,
                            "drift_status": "HTTP_ERROR",
                        }
                    )
                    continue

                if is_html:
                    remote_hash = sha256_text(normalize_html_for_hash(resp.text))
                else:
                    remote_hash = sha256_bytes(resp.content)

                changed = local_hash is not None and remote_hash != local_hash
                results.append(
                    {
                        "source_id": doc.source_id,
                        "url": doc.official_url,
                        "http_status": resp.status_code,
                        "etag": resp.headers.get("etag"),
                        "last_modified": resp.headers.get("last-modified"),
                        "local_hash": local_hash[:12] if local_hash else None,
                        "remote_hash": remote_hash[:12],
                        "drift_status": "CONTENT_CHANGED" if changed else "UNCHANGED",
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "source_id": doc.source_id,
                        "url": doc.official_url,
                        "http_status": None,
                        "drift_status": "FETCH_ERROR",
                        "error": str(exc)[:180],
                    }
                )
    finally:
        if owns_client:
            active_client.close()

    return results


def parse_caav_candidates(
    html_text: str,
    *,
    base_url: str,
    existing_doc_numbers: set[str],
    existing_urls: set[str],
) -> list[dict[str, Any]]:
    """Extract relevant aviation legal links from a CAAV portal page not yet tracked in catalog."""
    soup = BeautifulSoup(html_text, "html.parser")
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    existing_nums_upper = {n.strip().upper() for n in existing_doc_numbers if n.strip()}

    for anchor in soup.find_all("a", href=True):
        href_raw = anchor["href"].strip()
        if not href_raw or href_raw.startswith("javascript:") or href_raw == "#":
            continue
        full_url = urljoin(base_url, href_raw)
        if full_url in seen_urls:
            continue

        link_text = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        use_parent = (
            anchor.parent is not None
            and anchor.parent.name not in {"body", "html", "div"}
            and len(anchor.parent.find_all("a")) <= 2
        )
        parent_text = (
            re.sub(r"\s+", " ", anchor.parent.get_text(" ", strip=True)).strip()
            if use_parent
            else link_text
        )
        context_text = parent_text if 0 < len(parent_text) <= 280 else link_text
        haystack_lower = f"{context_text} {full_url}".lower()

        if not any(kw in haystack_lower for kw in RELEVANT_CAAV_KEYWORDS):
            continue

        doc_num_match = _DOC_NUMBER_RE.search(link_text) or _DOC_NUMBER_RE.search(context_text)
        doc_number = doc_num_match.group(1) if doc_num_match else None
        if doc_number and doc_number.upper() in existing_nums_upper:
            continue
        if full_url in existing_urls:
            continue

        seen_urls.add(full_url)
        candidates.append(
            {
                "document_number": doc_number,
                "title": context_text[:180],
                "url": full_url,
                "status": "NEW_CANDIDATE_FOUND",
            }
        )

    return candidates


def scan_caav_radar(
    catalog: SourceCatalog,
    *,
    radar_urls: tuple[str, ...] = CAAV_RADAR_URLS,
    client: httpx.Client | None = None,
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Fetch CAAV legal summary pages and list relevant documents missing from catalog."""
    existing_doc_nums = {d.document_number for d in catalog.documents if d.document_number}
    existing_urls = {d.official_url for d in catalog.documents if d.official_url}
    all_candidates: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen_candidate_urls: set[str] = set()

    owns_client = client is None
    active_client = client or httpx.Client(headers=_BROWSER_HEADERS, follow_redirects=True, timeout=timeout)
    try:
        for page_url in radar_urls:
            try:
                resp = active_client.get(page_url)
                resp.raise_for_status()
                found = parse_caav_candidates(
                    resp.text,
                    base_url=str(resp.url),
                    existing_doc_numbers=existing_doc_nums,
                    existing_urls=existing_urls,
                )
                for item in found:
                    if item["url"] not in seen_candidate_urls:
                        seen_candidate_urls.add(item["url"])
                        item["radar_source"] = page_url
                        all_candidates.append(item)
            except Exception as exc:
                errors.append({"url": page_url, "error": str(exc)[:180]})
    finally:
        if owns_client:
            active_client.close()

    return {"candidates": all_candidates, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Radar kiểm tra độ mới tri thức & thay đổi nguồn quy định hàng không")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data/raw/catalog.json"))
    parser.add_argument("--check-urls", action="store_true", help="Kiểm tra HTTP drift trên các official_url công khai")
    parser.add_argument("--scan-caav", action="store_true", help="Quét 2 trang danh mục văn bản của Cục HKVN")
    parser.add_argument("--offline", action="store_true", help="Chỉ chạy kiểm tra SLA nội bộ, không kết nối mạng")
    parser.add_argument("--output-json", default="")
    args = parser.parse_args(argv)

    catalog = SourceCatalog.model_validate_json(Path(args.catalog).read_text(encoding="utf-8"))
    sla_items = check_catalog_sla(catalog)
    stale_count = sum(1 for i in sla_items if i["status"] in {"STALE", "EXPIRED_BY_DATE", "PARTIALLY_REPEALED"})

    url_results: list[dict[str, Any]] = []
    caav_result: dict[str, Any] = {"candidates": [], "errors": []}

    if not args.offline:
        if args.check_urls:
            url_results = check_public_urls(catalog, repo_root=REPO_ROOT)
        if args.scan_caav:
            caav_result = scan_caav_radar(catalog)

    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "total_documents": len(catalog.documents),
        "sla_attention_count": stale_count,
        "sla_items": sla_items,
        "url_drift_checks": url_results,
        "caav_radar": caav_result,
    }

    if args.output_json:
        out_path = Path(args.output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    changed_urls = [r["source_id"] for r in url_results if r["drift_status"] == "CONTENT_CHANGED"]
    print(
        f"[check_freshness] docs={len(catalog.documents)} | sla_attention={stale_count} | "
        f"url_checked={len(url_results)} (changed={len(changed_urls)}) | "
        f"caav_new_candidates={len(caav_result['candidates'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
