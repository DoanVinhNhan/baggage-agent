"""Semi-automated raw source acquisition and catalog registration tool.

Supports two sanctioned workflows (never bypasses CAPTCHAs or anti-bot gates):
1. ``list-targets``: Display planned authoritative sources from ``data/raw/source_targets.json``.
2. ``fetch``: Download a direct public PDF/HTML URL when ``direct_url`` is configured.
3. ``register``: Copy a locally downloaded / browser-saved PDF or HTML file into ``data/raw/``,
   compute SHA-256, detect duplicates, and register complete metadata in ``data/raw/catalog.json``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

import fitz
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.metadata.schema import (  # noqa: E402
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    DocCategory,
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.metadata.validator import compute_file_sha256  # noqa: E402

DEFAULT_CATALOG_PATH = REPO_ROOT / "data" / "raw" / "catalog.json"
DEFAULT_TARGETS_PATH = REPO_ROOT / "data" / "raw" / "source_targets.json"


def _load_catalog(catalog_path: Path) -> SourceCatalog:
    return SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))


def _save_catalog(catalog: SourceCatalog, catalog_path: Path) -> None:
    payload = catalog.model_dump(mode="json")
    catalog_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_targets(targets_path: Path) -> dict[str, dict[str, Any]]:
    raw = json.loads(targets_path.read_text(encoding="utf-8"))
    return {item["source_id"]: item for item in raw.get("targets", [])}


def _detect_page_count(file_path: Path) -> int | None:
    if file_path.suffix.lower() == ".pdf":
        with fitz.open(file_path) as doc:
            return len(doc)
    return 1 if file_path.suffix.lower() in {".html", ".htm", ".md", ".txt"} else None


def register_file_into_catalog(
    *,
    source_file: Path,
    source_id: str,
    title: str,
    publisher: str,
    doc_category: DocCategory,
    authority_tier: AuthorityTier,
    baggage_scope: BaggageScope = BaggageScope.BOTH,
    countries: list[str] | None = None,
    carriers: list[str] | None = None,
    version: str = "2026",
    language: str = "vi",
    effective_from: date | None = None,
    official_url: str | None = None,
    usage_rights: UsageRights = UsageRights.PUBLIC,
    target_subdir: str = "data/raw/imported",
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    repo_root: Path = REPO_ROOT,
) -> SourceDocumentMetadata:
    """Copy an immutable raw file into data/raw and register its metadata in catalog.json."""
    if not source_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy file nguồn: {source_file}")

    catalog = _load_catalog(catalog_path)
    existing_by_id = catalog.by_id()
    if source_id in existing_by_id:
        raise ValueError(f"source_id '{source_id}' đã tồn tại trong catalog.")

    sha256 = compute_file_sha256(source_file)
    for doc in catalog.documents:
        if doc.sha256 == sha256:
            raise ValueError(
                f"File có mã SHA-256 trùng với tài liệu '{doc.source_id}' ({doc.file_path})."
            )

    dest_dir = repo_root / target_subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = source_file.suffix.lower() or ".pdf"
    dest_path = dest_dir / f"{source_id}{ext}"
    if source_file.resolve() != dest_path.resolve():
        shutil.copy2(source_file, dest_path)

    rel_posix = dest_path.relative_to(repo_root).as_posix()
    page_count = _detect_page_count(dest_path)

    new_doc = SourceDocumentMetadata(
        source_id=source_id,
        title=title,
        publisher=publisher,
        doc_category=doc_category,
        authority_tier=authority_tier,
        scope=ApplicabilityScope(
            countries=countries or ["VN"],
            carriers=carriers or [],
            baggage_scope=baggage_scope,
        ),
        collected_date=date.today(),
        effective_from=effective_from,
        effective_status=EffectiveStatus.ACTIVE,
        version=version,
        language=language,
        file_path=rel_posix,
        official_url=official_url,
        sha256=sha256,
        page_count=page_count,
        usage_rights=usage_rights,
        verification_status=VerificationStatus.PRELIMINARY,
    )

    updated_catalog = SourceCatalog(
        catalog_version=catalog.catalog_version,
        updated_at=date.today(),
        documents=[*catalog.documents, new_doc],
    )
    _save_catalog(updated_catalog, catalog_path)
    return new_doc


def _cmd_list_targets(args: argparse.Namespace) -> int:
    targets = _load_targets(Path(args.targets))
    for sid, item in targets.items():
        method = item.get("acquisition_method", "")
        url = item.get("direct_url") or item.get("portal_url") or ""
        print(f"- {sid:30} | {item['doc_category']:24} | {method:28} | {url}")
    return 0


def _cmd_fetch(args: argparse.Namespace) -> int:
    targets = _load_targets(Path(args.targets))
    target = targets.get(args.target_id)
    if target is None:
        print(f"Không tìm thấy target_id '{args.target_id}'.", file=sys.stderr)
        return 1
    direct_url = target.get("direct_url")
    if not direct_url:
        print(
            f"Target '{args.target_id}' không cấu hình direct_url tự động. "
            f"Hãy tải/Save-as-PDF từ '{target.get('portal_url')}' rồi dùng lệnh 'register'.",
            file=sys.stderr,
        )
        return 2

    resp = httpx.get(
        direct_url,
        headers={"User-Agent": "Mozilla/5.0 (FlightBaggageAgentCorpusBuilder/0.1)"},
        timeout=30,
        follow_redirects=True,
    )
    resp.raise_for_status()
    content_type = resp.headers.get("content-type", "").lower()
    ext = ".pdf" if "pdf" in content_type or direct_url.lower().endswith(".pdf") else ".html"

    tmp_dir = REPO_ROOT / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = tmp_dir / f"{args.target_id}{ext}"
    tmp_file.write_bytes(resp.content)

    eff_from = date.fromisoformat(target["effective_from"]) if target.get("effective_from") else None
    doc = register_file_into_catalog(
        source_file=tmp_file,
        source_id=target["source_id"],
        title=target["title"],
        publisher=target["publisher"],
        doc_category=DocCategory(target["doc_category"]),
        authority_tier=AuthorityTier(int(target["authority_tier"])),
        baggage_scope=BaggageScope(target.get("baggage_scope", "both")),
        countries=target.get("countries", ["VN"]),
        carriers=target.get("carriers", []),
        version=target.get("version", "2026"),
        language=target.get("language", "vi"),
        effective_from=eff_from,
        official_url=direct_url,
        usage_rights=UsageRights(target.get("usage_rights", "public")),
        target_subdir=target.get("target_subdir", "data/raw/imported"),
        catalog_path=Path(args.catalog),
    )
    tmp_file.unlink(missing_ok=True)
    print(f"Đã tải và đăng ký '{doc.source_id}' -> {doc.file_path} (sha256={doc.sha256[:12]}...)")
    return 0


def _cmd_register(args: argparse.Namespace) -> int:
    targets = _load_targets(Path(args.targets)) if Path(args.targets).is_file() else {}
    preset = targets.get(args.source_id, {})

    title = args.title or preset.get("title")
    publisher = args.publisher or preset.get("publisher")
    if not title or not publisher:
        print("Cần truyền --title và --publisher (hoặc dùng --source-id có sẵn trong source_targets.json).", file=sys.stderr)
        return 1

    eff_str = args.effective_from or preset.get("effective_from")
    eff_date = date.fromisoformat(eff_str) if eff_str else None
    carriers = [c.strip().upper() for c in args.carriers.split(",") if c.strip()] if args.carriers else preset.get("carriers", [])

    doc = register_file_into_catalog(
        source_file=Path(args.file),
        source_id=args.source_id,
        title=title,
        publisher=publisher,
        doc_category=DocCategory(args.doc_category or preset.get("doc_category", "airline_policy")),
        authority_tier=AuthorityTier(int(args.authority_tier or preset.get("authority_tier", 2))),
        baggage_scope=BaggageScope(args.baggage_scope or preset.get("baggage_scope", "both")),
        countries=preset.get("countries", ["VN"]),
        carriers=carriers,
        version=args.version or preset.get("version", "2026"),
        language=args.language or preset.get("language", "vi"),
        effective_from=eff_date,
        official_url=args.url or preset.get("portal_url"),
        usage_rights=UsageRights(args.usage_rights or preset.get("usage_rights", "public")),
        target_subdir=args.target_subdir or preset.get("target_subdir", "data/raw/imported"),
        catalog_path=Path(args.catalog),
    )
    print(f"Đã đăng ký '{doc.source_id}' -> {doc.file_path} (sha256={doc.sha256[:12]}...)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Thu thập và đăng ký nguồn tài liệu gốc vào data/raw/catalog.json")
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG_PATH))
    parser.add_argument("--targets", default=str(DEFAULT_TARGETS_PATH))
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-targets", help="Liệt kê danh mục nguồn mục tiêu trong source_targets.json")

    fetch_p = sub.add_parser("fetch", help="Tải tự động một nguồn có direct_url công khai")
    fetch_p.add_argument("--target-id", required=True)

    reg_p = sub.add_parser("register", help="Đăng ký file PDF/HTML đã tải về hoặc Save-as-PDF từ trình duyệt")
    reg_p.add_argument("--file", required=True)
    reg_p.add_argument("--source-id", required=True)
    reg_p.add_argument("--title")
    reg_p.add_argument("--publisher")
    reg_p.add_argument("--doc-category")
    reg_p.add_argument("--authority-tier", type=int)
    reg_p.add_argument("--baggage-scope")
    reg_p.add_argument("--carriers", help="Mã IATA phân cách dấu phẩy, ví dụ: VN hoặc VJ")
    reg_p.add_argument("--version")
    reg_p.add_argument("--language")
    reg_p.add_argument("--effective-from")
    reg_p.add_argument("--url")
    reg_p.add_argument("--usage-rights")
    reg_p.add_argument("--target-subdir")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list-targets":
        return _cmd_list_targets(args)
    if args.command == "fetch":
        return _cmd_fetch(args)
    if args.command == "register":
        return _cmd_register(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
