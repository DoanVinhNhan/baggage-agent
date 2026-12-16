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
from datetime import date, timedelta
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
    effective_status: EffectiveStatus = EffectiveStatus.ACTIVE,
    official_url: str | None = None,
    usage_rights: UsageRights = UsageRights.PUBLIC,
    verification_status: VerificationStatus = VerificationStatus.PRELIMINARY,
    document_number: str | None = None,
    last_verified_at: date | None = None,
    review_interval_days: int = 90,
    amends: list[str] | None = None,
    repeals: list[str] | None = None,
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
    today = date.today()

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
        collected_date=today,
        effective_from=effective_from,
        effective_status=effective_status,
        document_number=document_number,
        last_verified_at=last_verified_at or today,
        review_interval_days=review_interval_days,
        amends=list(amends or []),
        repeals=list(repeals or []),
        version=version,
        language=language,
        file_path=rel_posix,
        official_url=official_url,
        sha256=sha256,
        page_count=page_count,
        usage_rights=usage_rights,
        verification_status=verification_status,
    )

    updated_catalog = SourceCatalog(
        catalog_version=catalog.catalog_version,
        updated_at=today,
        documents=[*catalog.documents, new_doc],
    )
    _save_catalog(updated_catalog, catalog_path)
    return new_doc


def supersede_document_in_catalog(
    *,
    old_source_id: str,
    new_source_file: Path,
    new_source_id: str,
    title: str,
    publisher: str,
    doc_category: DocCategory,
    authority_tier: AuthorityTier,
    baggage_scope: BaggageScope = BaggageScope.BOTH,
    countries: list[str] | None = None,
    carriers: list[str] | None = None,
    version: str = "2026",
    language: str = "vi",
    new_effective_from: date | None = None,
    old_effective_to: date | None = None,
    official_url: str | None = None,
    usage_rights: UsageRights = UsageRights.PUBLIC,
    document_number: str | None = None,
    review_interval_days: int = 90,
    amends: list[str] | None = None,
    repeals: list[str] | None = None,
    target_subdir: str = "data/raw/imported",
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    repo_root: Path = REPO_ROOT,
) -> tuple[SourceDocumentMetadata, SourceDocumentMetadata]:
    """Register a replacement document and mark the old document as superseded (audit preserved)."""
    catalog = _load_catalog(catalog_path)
    by_id = catalog.by_id()
    old_doc = by_id.get(old_source_id)
    if old_doc is None:
        raise ValueError(f"Không tìm thấy tài liệu cũ '{old_source_id}' trong catalog.")

    merged_repeals = list(repeals or [])
    if old_source_id not in merged_repeals:
        merged_repeals.append(old_source_id)
    if old_doc.document_number and old_doc.document_number not in merged_repeals:
        merged_repeals.append(old_doc.document_number)

    eff_to = old_effective_to
    if eff_to is None:
        if new_effective_from is not None:
            candidate_to = new_effective_from - timedelta(days=1)
            eff_to = (
                candidate_to
                if (old_doc.effective_from is None or candidate_to >= old_doc.effective_from)
                else date.today()
            )
        else:
            eff_to = date.today()

    new_doc = register_file_into_catalog(
        source_file=new_source_file,
        source_id=new_source_id,
        title=title,
        publisher=publisher,
        doc_category=doc_category,
        authority_tier=authority_tier,
        baggage_scope=baggage_scope,
        countries=countries,
        carriers=carriers,
        version=version,
        language=language,
        effective_from=new_effective_from,
        official_url=official_url,
        usage_rights=usage_rights,
        document_number=document_number,
        last_verified_at=date.today(),
        review_interval_days=review_interval_days,
        amends=amends,
        repeals=merged_repeals,
        target_subdir=target_subdir,
        catalog_path=catalog_path,
        repo_root=repo_root,
    )

    refreshed = _load_catalog(catalog_path)
    updated_docs: list[SourceDocumentMetadata] = []
    updated_old: SourceDocumentMetadata | None = None
    for item in refreshed.documents:
        if item.source_id == old_source_id:
            updated_old = item.model_copy(
                update={
                    "effective_status": EffectiveStatus.SUPERSEDED,
                    "superseded_by": new_source_id,
                    "effective_to": eff_to,
                }
            )
            updated_docs.append(updated_old)
        else:
            updated_docs.append(item)

    assert updated_old is not None
    _save_catalog(
        SourceCatalog(
            catalog_version=refreshed.catalog_version,
            updated_at=date.today(),
            documents=updated_docs,
        ),
        catalog_path,
    )
    return updated_old, new_doc


def mark_verified_in_catalog(
    *,
    catalog_path: Path,
    source_id: str | None = None,
    all_active: bool = False,
    status: VerificationStatus = VerificationStatus.VERIFIED,
    verified_date: date | None = None,
) -> list[str]:
    """Update last_verified_at and verification_status for one or all active catalog records."""
    if not source_id and not all_active:
        raise ValueError("Cần chỉ định --source-id hoặc --all-active.")
    catalog = _load_catalog(catalog_path)
    vdate = verified_date or date.today()
    updated_ids: list[str] = []
    new_docs: list[SourceDocumentMetadata] = []

    for doc in catalog.documents:
        should_update = (source_id and doc.source_id == source_id) or (
            all_active
            and doc.effective_status
            in {
                EffectiveStatus.ACTIVE,
                EffectiveStatus.PARTIALLY_REPEALED,
                EffectiveStatus.ISSUED_NOT_EFFECTIVE,
            }
        )
        if should_update:
            updated_ids.append(doc.source_id)
            new_docs.append(
                doc.model_copy(
                    update={
                        "last_verified_at": vdate,
                        "verification_status": status,
                    }
                )
            )
        else:
            new_docs.append(doc)

    if source_id and not updated_ids:
        raise ValueError(f"Không tìm thấy source_id '{source_id}' trong catalog.")

    _save_catalog(
        SourceCatalog(
            catalog_version=catalog.catalog_version,
            updated_at=vdate,
            documents=new_docs,
        ),
        catalog_path,
    )
    return updated_ids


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
    eff_status = EffectiveStatus(target.get("effective_status", "active"))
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
        effective_status=eff_status,
        official_url=direct_url,
        usage_rights=UsageRights(target.get("usage_rights", "public")),
        document_number=target.get("document_number"),
        review_interval_days=int(target.get("review_interval_days", 90)),
        amends=target.get("amends", []),
        repeals=target.get("repeals", []),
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
        effective_status=EffectiveStatus(preset.get("effective_status", "active")),
        official_url=args.url or preset.get("portal_url"),
        usage_rights=UsageRights(args.usage_rights or preset.get("usage_rights", "public")),
        document_number=args.document_number or preset.get("document_number"),
        review_interval_days=int(args.review_interval_days or preset.get("review_interval_days", 90)),
        amends=preset.get("amends", []),
        repeals=preset.get("repeals", []),
        target_subdir=args.target_subdir or preset.get("target_subdir", "data/raw/imported"),
        catalog_path=Path(args.catalog),
    )
    print(f"Đã đăng ký '{doc.source_id}' -> {doc.file_path} (sha256={doc.sha256[:12]}...)")
    return 0


def _cmd_supersede(args: argparse.Namespace) -> int:
    targets = _load_targets(Path(args.targets)) if Path(args.targets).is_file() else {}
    preset = targets.get(args.new_id, {})
    catalog = _load_catalog(Path(args.catalog))
    old_doc = catalog.by_id().get(args.old_id)
    if old_doc is None:
        print(f"Không tìm thấy old_id '{args.old_id}' trong catalog.", file=sys.stderr)
        return 1

    title = args.title or preset.get("title")
    publisher = args.publisher or preset.get("publisher") or old_doc.publisher
    if not title:
        print("Cần truyền --title (hoặc dùng --new-id đã khai báo trong source_targets.json).", file=sys.stderr)
        return 1

    eff_from_str = args.effective_from or preset.get("effective_from")
    eff_from = date.fromisoformat(eff_from_str) if eff_from_str else None
    eff_to = date.fromisoformat(args.effective_to) if args.effective_to else None
    carriers = (
        [c.strip().upper() for c in args.carriers.split(",") if c.strip()]
        if args.carriers
        else preset.get("carriers", old_doc.scope.carriers)
    )

    old_updated, new_doc = supersede_document_in_catalog(
        old_source_id=args.old_id,
        new_source_file=Path(args.file),
        new_source_id=args.new_id,
        title=title,
        publisher=publisher,
        doc_category=DocCategory(args.doc_category or preset.get("doc_category", old_doc.doc_category.value)),
        authority_tier=AuthorityTier(int(args.authority_tier or preset.get("authority_tier", old_doc.authority_tier.value))),
        baggage_scope=BaggageScope(args.baggage_scope or preset.get("baggage_scope", old_doc.scope.baggage_scope.value)),
        countries=preset.get("countries", old_doc.scope.countries),
        carriers=carriers,
        version=args.version or preset.get("version", "2026"),
        language=args.language or preset.get("language", old_doc.language),
        new_effective_from=eff_from,
        old_effective_to=eff_to,
        official_url=args.url or preset.get("direct_url") or preset.get("portal_url"),
        usage_rights=UsageRights(args.usage_rights or preset.get("usage_rights", old_doc.usage_rights.value)),
        document_number=args.document_number or preset.get("document_number"),
        review_interval_days=int(args.review_interval_days or preset.get("review_interval_days", 90)),
        amends=preset.get("amends", []),
        repeals=preset.get("repeals", []),
        target_subdir=args.target_subdir or preset.get("target_subdir", str(Path(old_doc.file_path).parent.as_posix())),
        catalog_path=Path(args.catalog),
    )
    print(
        f"Đã thay thế '{old_updated.source_id}' (status={old_updated.effective_status.value}, effective_to={old_updated.effective_to}) "
        f"-> '{new_doc.source_id}' ({new_doc.file_path})."
    )
    return 0


def _cmd_mark_verified(args: argparse.Namespace) -> int:
    vdate = date.fromisoformat(args.verified_date) if args.verified_date else date.today()
    updated = mark_verified_in_catalog(
        catalog_path=Path(args.catalog),
        source_id=args.source_id,
        all_active=args.all_active,
        status=VerificationStatus(args.status),
        verified_date=vdate,
    )
    print(f"Đã cập nhật last_verified_at={vdate.isoformat()} ({args.status}) cho {len(updated)} nguồn: {updated}")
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
    reg_p.add_argument("--document-number")
    reg_p.add_argument("--review-interval-days", type=int)
    reg_p.add_argument("--target-subdir")

    sup_p = sub.add_parser("supersede", help="Đánh dấu tài liệu cũ là superseded và nạp bản thay thế mới")
    sup_p.add_argument("--old-id", required=True)
    sup_p.add_argument("--new-id", required=True)
    sup_p.add_argument("--file", required=True)
    sup_p.add_argument("--title")
    sup_p.add_argument("--publisher")
    sup_p.add_argument("--doc-category")
    sup_p.add_argument("--authority-tier", type=int)
    sup_p.add_argument("--baggage-scope")
    sup_p.add_argument("--carriers")
    sup_p.add_argument("--version")
    sup_p.add_argument("--language")
    sup_p.add_argument("--effective-from")
    sup_p.add_argument("--effective-to")
    sup_p.add_argument("--url")
    sup_p.add_argument("--usage-rights")
    sup_p.add_argument("--document-number")
    sup_p.add_argument("--review-interval-days", type=int)
    sup_p.add_argument("--target-subdir")

    ver_p = sub.add_parser("mark-verified", help="Cập nhật last_verified_at & verification_status sau khi rà soát")
    ver_p.add_argument("--source-id")
    ver_p.add_argument("--all-active", action="store_true")
    ver_p.add_argument("--status", default="verified", choices=[s.value for s in VerificationStatus])
    ver_p.add_argument("--verified-date")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list-targets":
        return _cmd_list_targets(args)
    if args.command == "fetch":
        return _cmd_fetch(args)
    if args.command == "register":
        return _cmd_register(args)
    if args.command == "supersede":
        return _cmd_supersede(args)
    if args.command == "mark-verified":
        return _cmd_mark_verified(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
