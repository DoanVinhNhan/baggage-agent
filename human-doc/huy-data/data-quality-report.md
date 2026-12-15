# Báo cáo Kiểm định Chất lượng Dữ liệu & Retrieval (v0.3 — Đã Build & Kiểm chứng Sống Gemini Free Tier)

- Ngày cập nhật: `2026-12-15`
- Nhánh: `feature/data-foundation`
- Pipeline version: `0.1.0`
- Chế độ đánh giá hiện tại: **Hybrid `$0` (`BM25 + gemini-embedding-001` Free Tier 768d) & Dự phòng (`BAAI/bge-m3` Colab Pro GPU)**

---

## 1. Tổng hợp Inventory & Ingestion trên 11 Tài liệu Thật

Sau khi chạy `acquire_source.py fetch`, kho `data/raw/` đã có thêm **6 tài liệu nghiệp vụ thật** (IATA Lithium Battery Guidance PDF + 5 trang chính thức của Vietnam Airlines), nâng tổng corpus lên **11 tài liệu / 74 trang / 177 chunks**:

| `source_id` | Loại tài liệu | Trạng thái | Số trang | Số chunks | Nguồn / Phương thức |
| --- | --- | --- | ---: | ---: | --- |
| `iata-lithium-battery-guidance` | `international_regulation` (Tier 1) | `active` | 40 | 44 | `iata.org` PDF (`pdfplumber_layout`) |
| `vna-carry-on-baggage` | `airline_policy` (`VN`, `cabin`, Tier 2) | `active` | 1 | 10 | `vietnamairlines.com` (`html_clean`) |
| `vna-checked-baggage` | `airline_policy` (`VN`, `checked`, Tier 2) | `active` | 1 | 18 | `vietnamairlines.com` (`html_clean`) |
| `vna-restricted-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 13 | `vietnamairlines.com` (`html_clean`) |
| `vna-special-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 9 | `vietnamairlines.com` (`html_clean`) |
| `vna-conditions-of-carriage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 8 | `vietnamairlines.com` (`html_clean`) |
| `proj-baggage-agent-plan` | `project_specification` (Tier 5) | `active` | 14 | 47 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-team-auth-guide` | `technical_integration` (Tier 5) | `active` | 5 | 10 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-auth-contract-guide` | `technical_integration` (Tier 5) | `active` | 5 | 8 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-registry-guide` | `technical_integration` (Tier 5) | `active` | 5 | 5 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-broker-guide-legacy` | `technical_integration` (Tier 5) | `superseded` | 4 | 5 | `human-doc/` PDF (`pdfplumber_layout`) |
| **Tổng cộng** | **11 tài liệu** | **10 active, 1 superseded** | **74** | **177** | **100% valid locator** |

- `chunks_sha256` (`data/processed/chunks.jsonl`): `b904d2a58c96c7f46a316cbc9f404c536478484fa5f100c5270e97569082c902` (chạy lại tất định 100%).
- Vector index chính (`$0` Free Tier): `data/indexes/embeddings_gemini_v0.npz` (`214 KB`, `149 × 768`, `float16`, `gemini-embedding-001`, tự động bỏ qua 28 chunk nội bộ qua `PrivacyGuard`).
- Vector index dự phòng (Colab Pro GPU): `data/indexes/embeddings_v0.npz` (`337 KB`, `177 × 1024`, `float16`, `BAAI/bge-m3` trên **`Tesla T4`** trong `43.46s`).

---

## 2. So sánh Hiệu quả Thực nghiệm (3 Chiều): BM25-only vs. Hybrid Gemini Free Tier vs. Hybrid Colab `bge-m3`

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

## 3. Các Nguồn Còn Lại Huy Sẽ Tải & Đăng ký Thủ công

Các mục tiêu còn lại trong `data/raw/source_targets.json` (do web SPA/tải tay PDF hoặc văn bản scan dấu đỏ) chỉ cần tải về rồi chạy 1 lệnh `acquire_source.py register`:

1. **Vietjet Air** (lưu `Ctrl+P -> Save as PDF` từ trình duyệt):
   - `vj-baggage-and-dg-policy` (`https://www.vietjetair.com/vi/pages/hanh-ly-1608025392466`)
   - `vj-conditions-of-carriage` (`https://www.vietjetair.com/vi/pages/dieu-le-van-chuyen-635b5a86d5d5904bb6bf0c3f`)
2. **Pháp luật & An ninh Hàng không Việt Nam**:
   - `vn-caav-qd-1541` (*Quyết định 1541/QĐ-CHK*, tải PDF từ `caa.gov.vn` -> nếu là PDF scan dấu đỏ, chạy `run_ingestion.py --ocr-mode auto` để OpenCode OCR tự bóc bảng!).
   - `vn-caav-ct-1027-lithium` (*Chỉ thị 1027/CT-CHK* về pin Lithium, từ `caa.gov.vn`).
   - `vn-mot-tt-13-2019-avsec` (*Thông tư 13/2019/TT-BGTVT* hợp nhất, từ `vbpl.vn`).
3. **Hải quan Việt Nam**:
   - `vn-customs-nd-134-duty-free` (*Nghị định 134/2016/NĐ-CP* Điều 6 miễn thuế, từ `vanban.chinhphu.vn/default.aspx?pageid=27160&docid=186252` — URL `134.signed.pdf` năm cũ trả 404 nên lưu trực tiếp trang văn bản hoặc tải file từ cổng VBPL).
