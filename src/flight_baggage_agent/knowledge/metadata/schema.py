"""Pydantic v2 metadata schema for source documents, locators, and chunks.

Covers all 14 required metadata fields specified in ``human-doc/huy-data/guide.md``
and maps directly to the ``Source`` structure of ``Contract v0`` without coupling
``knowledge`` to ``interfaces``.
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

SOURCE_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{2,63}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"


class DocCategory(str, Enum):
    """Document classification aligned with baggage-agent-plan.pdf Section 4.2."""

    INTERNATIONAL_REGULATION = "international_regulation"  # ICAO / IATA
    NATIONAL_LAW_SECURITY = "national_law_security"  # Luật HKVN, Cục HKVN, An ninh
    AIRLINE_POLICY = "airline_policy"  # Vietnam Airlines (VN), Vietjet Air (VJ)
    AIRPORT_CUSTOMS = "airport_customs"  # Hải quan, cửa khẩu, sân bay
    TECHNICAL_INTEGRATION = "technical_integration"  # Registry, Identity, Broker PDFs
    PROJECT_SPECIFICATION = "project_specification"  # Kế hoạch nghiệp vụ nội bộ


class AuthorityTier(int, Enum):
    """Source priority order from baggage-agent-plan.pdf Section 4.4 (1 = highest)."""

    MANDATORY_REGULATION = 1  # Pháp luật, an ninh, hàng nguy hiểm bắt buộc
    OPERATING_CARRIER = 2  # Quy định của hãng thực tế khai thác
    COMMERCIAL_FARE = 3  # Điều kiện thương mại và hạn mức gắn với vé
    EXPLANATORY_GUIDANCE = 4  # Tài liệu hướng dẫn giải thích hỗ trợ
    INTERNAL_TECHNICAL = 5  # Tài liệu kỹ thuật/kế hoạch nội bộ dự án


class BaggageScope(str, Enum):
    """Strict carry-on vs checked baggage separation."""

    CABIN = "cabin"
    CHECKED = "checked"
    BOTH = "both"
    NOT_APPLICABLE = "not_applicable"


class RouteType(str, Enum):
    DOMESTIC = "domestic"
    INTERNATIONAL = "international"
    TRANSIT = "transit"


class UsageRights(str, Enum):
    """Controls copyright compliance and whether free cloud OCR is allowed."""

    PUBLIC = "public"  # Văn bản nhà nước / chính sách hãng công khai
    PUBLIC_GUIDANCE_ONLY = "public_guidance_only"  # Tài liệu hướng dẫn hành khách miễn phí (IATA)
    LICENSED = "licensed"  # Tài liệu được cấp phép có điều kiện
    INTERNAL_NON_SECRET = "internal_non_secret"  # Tài liệu dự án nội bộ không chứa secret
    RESTRICTED = "restricted"  # Cấm gửi ra dịch vụ bên thứ ba


class VerificationStatus(str, Enum):
    UNVERIFIED = "unverified"
    PRELIMINARY = "preliminary"
    VERIFIED = "verified"
    SYNTHETIC_TEST_FIXTURE = "synthetic_test_fixture"


class EffectiveStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    DRAFT = "draft"
    ISSUED_NOT_EFFECTIVE = "issued_not_effective"
    PARTIALLY_REPEALED = "partially_repealed"
    SUSPENDED = "suspended"


class ExtractionMethod(str, Enum):
    PYMUPDF_NATIVE = "pymupdf_native"
    PDFPLUMBER_LAYOUT = "pdfplumber_layout"
    HTML_CLEAN = "html_clean"
    OPENCODE_VLM_OCR = "opencode_vlm_ocr"


class ComputeBackend(str, Enum):
    LOCAL_CPU = "local_cpu"
    OPENCODE_FREE_VLM = "opencode_free_vlm"
    COLAB_PRO_GPU = "colab_pro_gpu"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ApplicabilityScope(_StrictModel):
    """Jurisdiction, airport, carrier, and baggage applicability of a document."""

    countries: list[str] = Field(
        default_factory=list,
        description="Mã quốc gia ISO 3166-1 alpha-2 (ví dụ: ['VN']) hoặc ['INTL']",
    )
    airports: list[str] = Field(
        default_factory=list,
        description="Mã IATA sân bay áp dụng riêng (rỗng = mọi sân bay trong quốc gia)",
    )
    carriers: list[str] = Field(
        default_factory=list,
        description="Mã IATA hãng hàng không (ví dụ: ['VN'], ['VJ']; rỗng = áp dụng chung)",
    )
    baggage_scope: BaggageScope = BaggageScope.BOTH
    route_types: list[RouteType] = Field(
        default_factory=lambda: [RouteType.DOMESTIC, RouteType.INTERNATIONAL, RouteType.TRANSIT]
    )


class SourceDocumentMetadata(_StrictModel):
    """Complete metadata record for an immutable raw document in the corpus."""

    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    title: str = Field(min_length=3)
    publisher: str = Field(min_length=2)
    doc_category: DocCategory
    authority_tier: AuthorityTier
    scope: ApplicabilityScope
    collected_date: date
    effective_from: date | None = None
    effective_to: date | None = None
    effective_status: EffectiveStatus = EffectiveStatus.ACTIVE
    superseded_by: str | None = Field(
        default=None,
        description="source_id của văn bản thay thế nếu tài liệu này bị thay thế một phần/toàn bộ",
    )
    document_number: str | None = Field(
        default=None,
        description="Số hiệu văn bản chuẩn (ví dụ: '48/2026/TT-BXD', '14/2026/TT-BCA')",
    )
    last_verified_at: date | None = Field(
        default=None,
        description="Ngày gần nhất đã kiểm chứng hiệu lực từ nguồn gốc",
    )
    review_interval_days: int = Field(
        default=90,
        ge=1,
        le=730,
        description="Chu kỳ tối đa (ngày) phải rà soát lại độ mới của nguồn",
    )
    amends: list[str] = Field(
        default_factory=list,
        description="Danh sách source_id hoặc số hiệu văn bản mà tài liệu này sửa đổi một phần",
    )
    repeals: list[str] = Field(
        default_factory=list,
        description="Danh sách source_id hoặc số hiệu văn bản mà tài liệu này bãi bỏ/thay thế",
    )
    version: str = Field(min_length=1)
    language: str = Field(default="vi", min_length=2, max_length=10)
    original_source_id: str | None = Field(
        default=None,
        description="Liên kết tới bản gốc nếu tài liệu này là bản dịch (guide.md)",
    )
    file_path: str = Field(
        min_length=1,
        description="Đường dẫn tương đối chuẩn POSIX từ gốc repo tới file gốc bất biến",
    )
    official_url: str | None = None
    sha256: str = Field(pattern=SHA256_PATTERN)
    page_count: int | None = Field(default=None, ge=1)
    usage_rights: UsageRights
    verification_status: VerificationStatus
    notes: str | None = None

    @model_validator(mode="after")
    def _validate_temporal_and_supersede_rules(self) -> SourceDocumentMetadata:
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to < self.effective_from
        ):
            raise ValueError("effective_to cannot be earlier than effective_from")
        if self.effective_status == EffectiveStatus.SUPERSEDED and not self.superseded_by:
            raise ValueError("superseded documents must specify superseded_by source_id")
        if "\\" in self.file_path or self.file_path.startswith("/"):
            raise ValueError("file_path must be a relative POSIX path (use forward slashes)")
        return self

    def is_stale(self, reference_date: date | None = None) -> bool:
        """Return True when an active/pending source exceeded its review_interval_days."""
        if self.effective_status in {
            EffectiveStatus.EXPIRED,
            EffectiveStatus.SUPERSEDED,
            EffectiveStatus.DRAFT,
            EffectiveStatus.SUSPENDED,
        }:
            return False
        ref = reference_date or date.today()
        anchor = self.last_verified_at or self.collected_date
        return (ref - anchor).days > self.review_interval_days

    def is_effective_on(self, target_date: date | None = None) -> bool:
        """Return True when the document legally applies on target_date (default: today)."""
        if self.effective_status in {EffectiveStatus.DRAFT, EffectiveStatus.SUSPENDED}:
            return False

        if self.effective_status in {EffectiveStatus.EXPIRED, EffectiveStatus.SUPERSEDED}:
            # Current-time queries never return expired/superseded documents;
            # historical temporal queries match only when target_date falls inside [effective_from, effective_to].
            if target_date is None or self.effective_to is None:
                return False
            if self.effective_from is not None and target_date < self.effective_from:
                return False
            return target_date <= self.effective_to

        ref_date = target_date or date.today()
        if self.effective_from is not None and ref_date < self.effective_from:
            return False
        if self.effective_to is not None and ref_date > self.effective_to:
            return False
        return True


class ChunkLocator(_StrictModel):
    """Exact page, section, and table pointer back to the original document."""

    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    section_path: list[str] = Field(default_factory=list)
    section_title: str | None = None
    table_index: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_page_range(self) -> ChunkLocator:
        if self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        return self

    def format_locator(self) -> str:
        """Render human-readable Vietnamese locator compatible with Contract v0."""
        page_part = (
            f"Trang {self.page_start}"
            if self.page_start == self.page_end
            else f"Trang {self.page_start}-{self.page_end}"
        )
        parts = [page_part]
        if self.section_path:
            parts.append(f"Mục {' > '.join(self.section_path)}")
        elif self.section_title:
            parts.append(self.section_title)
        if self.table_index is not None:
            parts.append(f"Bảng {self.table_index}")
        return ", ".join(parts)


class DocumentChunk(_StrictModel):
    """Processed chunk traceable to raw document, page, section, and pipeline version."""

    chunk_id: str = Field(min_length=6)
    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    pipeline_version: str = Field(pattern=SEMVER_PATTERN)
    chunk_index: int = Field(ge=0)
    text: str = Field(min_length=1)
    char_count: int = Field(ge=1)
    has_markdown_table: bool = False
    locator: ChunkLocator
    baggage_scope: BaggageScope
    carriers: list[str] = Field(default_factory=list)
    doc_category: DocCategory
    authority_tier: AuthorityTier
    item_categories: list[str] = Field(default_factory=list)
    extraction_method: ExtractionMethod = ExtractionMethod.PDFPLUMBER_LAYOUT
    compute_backend: ComputeBackend = ComputeBackend.LOCAL_CPU
    ocr_model: str | None = None
    linked_original_chunk_id: str | None = None

    def to_contract_source(self, doc: SourceDocumentMetadata) -> dict[str, Any]:
        """Convert this chunk + parent metadata into Contract v0 ``Source`` dict."""
        payload: dict[str, Any] = {
            "source_id": doc.source_id,
            "title": doc.title,
            "publisher": doc.publisher,
            "version": doc.version,
            "locator": self.locator.format_locator(),
        }
        if doc.effective_from is not None:
            payload["effective_date"] = doc.effective_from.isoformat()
        if doc.official_url is not None:
            payload["url"] = doc.official_url
        return payload


class SourceCatalog(_StrictModel):
    """Versioned inventory of raw source documents."""

    catalog_version: str = Field(pattern=SEMVER_PATTERN)
    updated_at: date
    documents: list[SourceDocumentMetadata] = Field(default_factory=list)

    def by_id(self) -> dict[str, SourceDocumentMetadata]:
        return {doc.source_id: doc for doc in self.documents}
