# Báo cáo Kiểm định Chất lượng Dữ liệu & Retrieval (v0.4 — Chống Lỗi Thời Pháp Lý & Nạp Thông tư 48/2026/TT-BXD)

- Ngày cập nhật: `2026-12-16`
- Nhánh: `feature/data-foundation`
- Pipeline version: `0.1.0`
- Chế độ đánh giá hiện tại: **Hybrid `$0` (`BM25 + gemini-embedding-001` Free Tier 768d, Incremental Re-embedding) & Dự phòng (`BAAI/bge-m3` Colab Pro GPU)**

---

## 1. Tổng hợp Inventory & Ingestion trên 12 Tài liệu Thật

Đã nâng cấp `source_targets.json` lên khung pháp lý 2026 mới nhất và tải tự động thêm **Thông tư 48/2026/TT-BXD** (*Quy định về vận tải hàng không*, hiệu lực `01/07/2026`, bãi bỏ TT 81/2014 & TT 14/2015), nâng tổng corpus lên **12 tài liệu / 100 trang / 255 chunks**:

| `source_id` | Loại tài liệu | Trạng thái | Số trang | Số chunks | Nguồn / Phương thức |
| --- | --- | --- | ---: | ---: | --- |
| `vn-bxd-tt-48-2026-transport` | `national_law_security` (Tier 1, `48/2026/TT-BXD`) | `active` | 26 | 78 | `caa.gov.vn` PDF (`pdfplumber_layout`, `Chương/Điều`) |
| `iata-lithium-battery-guidance` | `international_regulation` (Tier 1) | `active` | 36 | 44 | `iata.org` PDF (`pdfplumber_layout`) |
| `vna-carry-on-baggage` | `airline_policy` (`VN`, `cabin`, Tier 2) | `active` | 1 | 10 | `vietnamairlines.com` (`html_clean`) |
| `vna-checked-baggage` | `airline_policy` (`VN`, `checked`, Tier 2) | `active` | 1 | 17 | `vietnamairlines.com` (`html_clean`) |
| `vna-restricted-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 12 | `vietnamairlines.com` (`html_clean`) |
| `vna-special-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 9 | `vietnamairlines.com` (`html_clean`) |
| `vna-conditions-of-carriage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 8 | `vietnamairlines.com` (`html_clean`) |
| `proj-baggage-agent-plan` | `project_specification` (Tier 5) | `active` | 14 | 47 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-team-auth-guide` | `technical_integration` (Tier 5) | `active` | 5 | 10 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-auth-contract-guide` | `technical_integration` (Tier 5) | `active` | 5 | 8 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-registry-guide` | `technical_integration` (Tier 5) | `active` | 5 | 7 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-broker-guide-legacy` | `technical_integration` (Tier 5) | `superseded` | 4 | 5 | `human-doc/` PDF (`pdfplumber_layout`) |
| **Tổng cộng** | **12 tài liệu** | **11 active, 1 superseded** | **100** | **255** | **100% valid locator** |

- `chunks_sha256` (`data/processed/chunks.jsonl`): `ea855aa4df06e32c9ff0a3f27edb2ae92a1013d99a8f6897e5fb74dbf92d57ea` (chạy lại tất định 100%).
- Vector index chính (`$0` Gemini Free Tier, Incremental): `data/indexes/embeddings_gemini_v0.npz` (`225 × 768`, `float16`, `gemini-embedding-001` — **tái sử dụng `114` vector cũ**, chỉ gọi API cho **`111` chunk mới** với `5` batch requests = `0.5%` RPD; tự động bỏ qua `30` chunk nội bộ qua `PrivacyGuard`).
- Radar chống lỗi thời (`check_freshness.py --check-urls --scan-caav`): kiểm tra `7/7` URL công khai (`HTTP 200`, **`UNCHANGED = 7`**) và quét 2 trang CAAV tìm ra **7 ứng viên mới** lưu tại `data/eval/freshness_report.json`.

---

## 2. Kết quả Đánh giá Retrieval

### v0.4 (20 câu hỏi — sau khi nạp Thông tư 48/2026/TT-BXD & Incremental Gemini)

| Chỉ số | Hybrid `gemini-embedding-001` (Chính, 768d) |
| --- | ---: |
| `metadata_completeness_rate` | **100.0%** |
| `valid_locator_rate` | **100.0%** |
| `source_recall@5` | **100.0% (20/20)** |
| `MRR` | **0.9000** |
| `ontology_mapping_accuracy` | **100.0% (13/13)** |
| `cross_baggage_leak_rate` | **0.0%** |
| `outdated_doc_filter_rate` | **100.0%** |

### Baseline 3 Chiều (v0.3 — 18 câu hỏi trước khi nạp Thông tư 48/2026)

Đánh giá trên **18 câu hỏi retrieval** (bao gồm 4 câu hỏi tiếng Việt truy vấn xuyên ngôn ngữ vào tài liệu tiếng Anh của IATA) và **13 case ontology**:

| Chỉ số | BM25-only (Local) | Hybrid `gemini-embedding-001` (Chính, Free Tier 768d) | Hybrid `BAAI/bge-m3` (Dự phòng, Colab T4 1024d) |
| --- | ---: | ---: | ---: |
| `metadata_completeness_rate` | 100.0% | **100.0%** | **100.0%** |
| `valid_locator_rate` | 100.0% | **100.0%** | **100.0%** |
| `source_recall@5` | 77.8% (14/18) | **100.0% (18/18)** | **100.0% (18/18)** |
| `MRR` | 0.7407 | **0.8491** | **0.8935** |
| `ontology_mapping_accuracy` | 100.0% | **100.0%** | **100.0%** |
| `cross_baggage_leak_rate` | 0.0% | **0.0%** | **0.0%** |
| `outdated_doc_filter_rate` | 100.0% | **100.0%** | **100.0%** |
| Chi phí / Tốc độ | `$0` / `< 5 ms` | **`$0`** / `1.15s` API (LRU cache `11.19 ms`) | `$0` API / `6.09 ms` (khi dùng precomputed vector) |

### Smoke-test Sống Lúc Runtime (Câu hỏi mới chưa từng thấy)
- Truy vấn: `"pin sạc dự phòng 160Wh có cần xin phép hãng trước khi bay không"` (`cabin`, `VN`, `GeminiQueryEncoder`):
  - Lần 1 (gọi sống Gemini Free Tier): `retrieval_mode="hybrid"`, `fallback_reason=None`, `1148.87 ms` -> Top-1 trả chính xác **`vna-restricted-baggage`** (`Trang 1, Mục Vật phẩm vận chuyển có điều kiện`), Top-2/3 trả **`iata-lithium-battery-guidance`**.
  - Lần 2 (LRU cache RAM): `retrieval_mode="hybrid"`, **`11.19 ms`**.

### Kết quả Kiểm thử OpenCode Free Vision OCR (Thực tế)
- Đã kiểm thử sống trên trang 7 của `baggage-agent-plan.pdf` (trang có 2 bảng booktabs không đường kẻ dọc): model **`opencode/deepseek-v4.1-flash-free`** bóc tách chuẩn xác cả 2 bảng sang GitHub Flavored Markdown Table trong **25.9 giây**, chi phí **$0**, và tự động lưu cache SHA-256 tại `data/processed/ocr_cache/` để các lần chạy sau đọc tức thì (`0 ms`).

---

## 3. Các Nguồn Còn Lại Huy Sẽ Tải & Đăng ký Thủ công (Đã Cập nhật Theo Chuẩn 2026)

1. **Vietjet Air** (lưu `Ctrl+P -> Save as PDF` từ trình duyệt):
   - `vj-baggage-and-dg-policy` (`https://www.vietjetair.com/vi/pages/hanh-ly-1608025392466`)
   - `vj-conditions-of-carriage` (`https://www.vietjetair.com/vi/pages/dieu-le-van-chuyen-635b5a86d5d5904bb6bf0c3f`)
2. **Pháp luật & An ninh Hàng không Việt Nam (Cập nhật mới nhất 2026)**:
   - `vn-caav-qd-1541` (*Quyết định 1541/QĐ-CHK*, tải PDF từ `caa.gov.vn` -> nếu là PDF scan dấu đỏ, chạy `run_ingestion.py --ocr-mode auto` để OpenCode OCR tự bóc bảng).
   - `vn-caav-ct-3557-lithium` (*Chỉ thị 3557/CT-CHK* ngày 24/06/2026, hiệu lực 01/07/2026 về sạc dự phòng / pin Lithium — thay cho `1027/CT-CHK` trong kế hoạch cũ).
   - `vn-bca-tt-14-2026-avsec` (*Thông tư 14/2026/TT-BCA* ngày 03/02/2026 của Bộ Công an — thay thế hoàn toàn `13/2019/TT-BGTVT` đã hết hiệu lực).
3. **Hải quan Việt Nam**:
   - `vn-customs-nd-134-duty-free` (*Nghị định 134/2016/NĐ-CP* Điều 6 miễn thuế hành lý xuất nhập cảnh, từ `vanban.chinhphu.vn/default.aspx?pageid=27160&docid=186252`).
