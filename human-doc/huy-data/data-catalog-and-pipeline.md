# Data Catalog, Pipeline Ingestion & Sổ tay Vận hành (Huy)

Tài liệu này mô tả kiến trúc kho dữ liệu, quy ước metadata/locator dùng chung với **Nhân, Mạnh, Huệ**, cách thu thập nguồn chính thống và cách giảm tải phần cứng bằng **OpenCode Free OCR** + **Google Colab Pro**.

## 1. Cấu trúc kho dữ liệu & Quy ước `source_id` / `locator`

- `data/raw/catalog.json`: Manifest quản lý toàn bộ tài liệu gốc bất biến (`SourceCatalog`). File gốc không bao giờ bị sửa trực tiếp; mọi bản ghi đều mang mã băm `sha256`, số hiệu văn bản (`document_number`), quan hệ sửa đổi/bãi bỏ (`amends`, `repeals`, `superseded_by`), lịch sử rà soát (`last_verified_at`, `review_interval_days`) và 7 trạng thái pháp lý (`active`, `issued_not_effective`, `partially_repealed`, `suspended`, `expired`, `superseded`, `draft`).
- `data/raw/source_targets.json`: Danh sách mục tiêu thu thập nguồn chính thức 4 lớp (Luật/Thông tư Bộ Xây dựng, Bộ Công an, Cục HKVN, IATA Public Guidance, Vietnam Airlines, Vietjet Air, Hải quan VN) sẵn sàng nhập kho qua `scripts/data/acquire_source.py`.
- `data/processed/chunks.jsonl`: Chứng cứ đã bóc tách (tạo từ `pipeline_version = "0.1.0"`).
- `data/processed/ontology/ontology_v0.json`: 12 nhóm vật phẩm chuẩn hóa theo `baggage-agent-plan.pdf` (Trang 7–8) kèm alias tiếng Việt có dấu, không dấu và tiếng Anh.
- `data/indexes/`: Chỉ mục tái tạo được gồm `bm25_v0.json` và (khi chạy Colab GPU) `embeddings_v0.npz` + `index_manifest.json`.

### Đề xuất chốt mục TBD với Mạnh & Huệ (`Contract v0`)

Mỗi `DocumentChunk` chuyển trực tiếp sang cấu trúc `Source` của `Contract v0` thông qua `chunk.to_contract_source(doc)`:

- `source_id`: Chữ thường `^[a-z0-9][a-z0-9_-]{2,63}$`, phân nhóm theo tiền tố (`proj-*`, `infra-*`, `vn-caav-*`, `vn-mot-*`, `iata-*`, `vna-*`, `vj-*`, `vn-customs-*`).
- `locator`: Chuỗi chuẩn hóa từ `ChunkLocator.format_locator()`, ví dụ:
  `"Trang 7, Mục 3.3 Gợi ý danh mục khi người dùng nhập, Bảng 1"`.

## 2. Giao diện gọi từ Module khác (`KnowledgeRetriever` & `QueryEncoder`)

Chi tiết quyết định kiến trúc `$0` xem tại [adr-001-hybrid-retrieval-and-embedding-strategy.md](adr-001-hybrid-retrieval-and-embedding-strategy.md).

```python
from pathlib import Path
from flight_baggage_agent.knowledge.metadata.schema import BaggageScope
from flight_baggage_agent.knowledge.retrieval import (
    GeminiQueryEncoder,
    KnowledgeRetriever,
    RetrievalQuery,
)

# Nếu có GEMINI_API_KEY trong env và dùng index Gemini: tự chạy Hybrid + LRU cache;
# nếu thiếu key / gặp 429 / lệch model: tự rơi êm về BM25 + Ontology (< 5ms).
retriever = KnowledgeRetriever.from_paths(
    catalog_path=Path("data/raw/catalog.json"),
    chunks_path=Path("data/processed/chunks.jsonl"),
    bm25_path=Path("data/indexes/bm25_v0.json"),
    embeddings_path=Path("data/indexes/embeddings_gemini_v0.npz"),
    index_manifest_path=Path("data/indexes/index_manifest_gemini.json"),
    ontology_path=Path("data/processed/ontology/ontology_v0.json"),
    query_encoder=GeminiQueryEncoder(),
)
resp = retriever.retrieve(
    RetrievalQuery(
        query_text="pin dự phòng 20000mAh",
        baggage_type=BaggageScope.CABIN,
        carrier="VN",
        top_k=5,
    )
)
# resp.retrieval_mode: "hybrid" | "bm25_only" | "bm25_fallback"
```

Bộ lọc cứng luôn đảm bảo:
1. Không bao giờ trả quy định `checked`-only cho truy vấn `cabin` và ngược lại.
2. **Temporal Retrieval đúng thời điểm (`flight_date`)**:
   - Truy vấn hiện tại (`flight_date=None`): luôn chặn `draft`, `suspended`, `issued_not_effective` chưa tới ngày, `expired` và `superseded`.
   - Truy vấn chuyến bay quá khứ: tự động đối chiếu được văn bản `expired`/`superseded` nếu `flight_date` nằm trong `[effective_from, effective_to]`.
   - Truy vấn chuyến bay tương lai: tự động kích hoạt văn bản `issued_not_effective` nếu `flight_date >= effective_from`.
3. Gắn `resp.conflict_warning` khi kết quả đồng thời xuất hiện quy định bắt buộc (Cấp 1) và chính sách hãng (Cấp 2).
4. **Runtime Freshness Notice**: Gắn `resp.freshness_warning` kèm danh sách `stale_sources`, `unverified_sources`, `partially_repealed_sources` để lớp Agent không kết luận cứng khi nguồn chưa xác minh hoặc quá hạn rà soát.

## 3. Hướng dẫn Vận hành (Thu thập nguồn, OpenCode Free OCR & Colab Pro)

### 3.1. Nhập kho nguồn pháp luật & chính sách hãng

```powershell
# Xem danh sách mục tiêu 4 lớp nguồn
python scripts/data/acquire_source.py list-targets

# Tải tự động nguồn có direct_url công khai (ví dụ IATA Lithium Battery Guidance PDF)
python scripts/data/acquire_source.py fetch --target-id iata-lithium-battery-guidance

# Đăng ký PDF lưu từ trình duyệt (Ctrl+P -> Save as PDF cho Vietjet Air / VNA / QĐ 1541)
python scripts/data/acquire_source.py register --file path/to/vj-baggage.pdf --source-id vj-baggage-and-dg-policy
```

### 3.2. Bóc tách PDF & OCR miễn phí qua OpenCode (`PrivacyGuard`)

```powershell
# Chế độ mặc định (auto): trang text sạch chạy local (<5ms), trang scan/lỗi font/bảng phức tạp tự dùng OpenCode Free VLM OCR
python scripts/data/run_ingestion.py --ocr-mode auto

# Chế độ offline hoàn toàn (không gọi ra ngoài)
python scripts/data/run_ingestion.py --ocr-mode never

# Smoke-test OCR 1 trang PDF công khai
python scripts/data/test_opencode_ocr.py --pdf human-doc/baggage-agent-plan.pdf --page 7
```

**Quy tắc `PrivacyGuard`**: Chỉ tài liệu `usage_rights` là `public` hoặc `public_guidance_only` mới được phép gửi tới các model `*-free` của OpenCode (`nemotron-3.5-super-vl-free`, `deepseek-v4.1-flash-free`, `muse-ember-1.1-free`...). Tài liệu `internal_non_secret` hay `restricted` bị chặn cứng, chỉ chạy local hoặc trên VM Google Colab Pro riêng biệt.

### 3.3. Build Vector Embedding `$0` & Incremental Re-embedding (Gemini Chính + Colab Pro `bge-m3` Dự phòng)

```powershell
# Phương án chính ($0, Gemini Embedding 768d - mặc định tái sử dụng vector cũ theo sha256(chunk.text)):
python scripts/data/build_gemini_embeddings.py --dry-run
python scripts/data/build_gemini_embeddings.py

# Nếu cần ép embed lại toàn bộ từ đầu:
python scripts/data/build_gemini_embeddings.py --force-rebuild

# Phương án dự phòng (GPU Google Colab Pro BAAI/bge-m3, kiểm tra whitelist không gửi secret):
python scripts/data/colab_offload.py --task all --gpu T4 --dry-run
python scripts/data/colab_offload.py --task all --gpu L4

# Kiểm tra không còn VM nào bị treo sau khi chạy
colab sessions
```

### 3.4. Chống lỗi thời tri thức & Vòng đời Văn bản (`check_freshness.py` / `supersede`)

```powershell
# 1. Kiểm tra SLA rà soát nội bộ (offline) + dò thay đổi URL công khai + radar quét 2 trang CAAV:
python scripts/data/check_freshness.py --check-urls --scan-caav --output-json data/eval/freshness_report.json

# 2. Khi phát hiện văn bản mới thay thế văn bản cũ (giữ nguyên file cũ để đối chiếu lịch sử):
python scripts/data/acquire_source.py supersede --old-id <old_id> --new-id <new_id> --file <path/to/new.pdf>

# 3. Xác nhận hoàn tất kiểm chứng hiệu lực sau khi rà soát thủ công:
python scripts/data/acquire_source.py mark-verified --source-id <source_id> --status verified

# 4. Chạy lại ingestion -> incremental embedding -> kiểm định & benchmark 3 chỉ mục:
python scripts/data/run_ingestion.py --ocr-mode auto
python scripts/data/build_gemini_embeddings.py
python scripts/data/verify_catalog.py
python scripts/data/run_benchmark_suite.py
```
