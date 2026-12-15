# Báo cáo Kiểm định Chất lượng Dữ liệu & Retrieval (v0.5 — Phủ Kín 4 Lớp Nghiệp Vụ với 18 Tài liệu Thật 2026)

- Ngày cập nhật: `2026-12-16`
- Nhánh: `feature/data-foundation`
- Pipeline version: `0.1.0`
- Chế độ đánh giá hiện tại: **Hybrid `$0` (`BM25 + gemini-embedding-001` Free Tier 768d, Incremental Re-embedding) & Dự phòng (`BAAI/bge-m3` Colab Pro GPU)**

---

## 1. Tổng hợp Inventory & Ingestion trên 18 Tài liệu Thật (Đủ 4 Lớp Nghiệp Vụ)

Đã hoàn tất đăng ký & bóc tách đủ **18 tài liệu** (gồm **6 nguồn thủ công mới** sau rà soát chống bỏ sót toàn văn: `1541/QĐ-CHK`, `3557/CT-CHK`, `14/2026/TT-BCA` trích lọc 66/215 trang, `134/2016/NĐ-CP` trích lọc 40 Điều giữ Điều 1/6/7/8/29/31/38, `Vietjet Conditions of Carriage`, `Vietjet Baggage Service` OCR 9 trang), nâng tổng corpus lên **18 tài liệu / 209 trang / 559 chunks**:

| `source_id` | Loại tài liệu | Trạng thái | Số trang | Số chunks | Nguồn / Phương thức |
| --- | --- | --- | ---: | ---: | --- |
| `vn-bxd-tt-48-2026-transport` | `national_law_security` (Tier 1, `48/2026/TT-BXD`) | `active` | 26 | 78 | `caa.gov.vn` PDF (`pdfplumber_layout`, `Chương/Điều`) |
| `vn-caav-qd-1541` | `national_law_security` (Tier 1, `1541/QĐ-CHK`) | `active` | 1 | 11 | HTML Word gốc (`html_clean`, tách riêng `cabin`/`checked`) |
| `vn-caav-ct-3557-lithium` | `national_law_security` (Tier 1, `3557/CT-CHK`) | `active` | 1 | 1 | `caa.gov.vn` PDF (`pdfplumber_layout`) |
| `vn-bca-tt-14-2026-avsec` | `national_law_security` (Tier 1, `14/2026/TT-BCA`) | `active` | 66 | 156 | PDF trích lọc 66/215tr (`64` text + `2` OpenCode OCR) |
| `vn-customs-nd-134-duty-free` | `airport_customs` (Tier 1, `134/2016/NĐ-CP`) | `active` | 1 | 19 | HTML trích lục Điều 1,6,7,8,29,31,38 (`html_clean`) |
| `iata-lithium-battery-guidance` | `international_regulation` (Tier 1) | `active` | 36 | 52 | `iata.org` PDF (`pdfplumber_layout`) |
| `vna-carry-on-baggage` | `airline_policy` (`VN`, `cabin`, Tier 2) | `active` | 1 | 10 | `vietnamairlines.com` (`html_clean`) |
| `vna-checked-baggage` | `airline_policy` (`VN`, `checked`, Tier 2) | `active` | 1 | 17 | `vietnamairlines.com` (`html_clean`) |
| `vna-restricted-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 12 | `vietnamairlines.com` (`html_clean`) |
| `vna-special-baggage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 9 | `vietnamairlines.com` (`html_clean`) |
| `vna-conditions-of-carriage` | `airline_policy` (`VN`, `both`, Tier 2) | `active` | 1 | 8 | `vietnamairlines.com` (`html_clean`) |
| `vj-conditions-of-carriage` | `airline_policy` (`VJ`, `en`, Tier 2) | `active` | 30 | 81 | PDF chính thức (`pdfplumber_layout`, Article 9 tr.15–20) |
| `vj-baggage-and-dg-policy` | `airline_policy` (`VJ`, `en`, Tier 2) | `active` | 10 | 30 | PDF ảnh (`9` trang OpenCode Free OCR + `1` text) |
| `proj-baggage-agent-plan` | `project_specification` (Tier 5) | `active` | 14 | 47 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-team-auth-guide` | `technical_integration` (Tier 5) | `active` | 5 | 8 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-auth-contract-guide` | `technical_integration` (Tier 5) | `active` | 5 | 8 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-agent-registry-guide` | `technical_integration` (Tier 5) | `active` | 5 | 7 | `human-doc/` PDF (`pdfplumber_layout`) |
| `infra-broker-guide-legacy` | `technical_integration` (Tier 5) | `superseded` | 4 | 5 | `human-doc/` PDF (`pdfplumber_layout`) |
| **Tổng cộng** | **18 tài liệu** | **17 active, 1 superseded** | **209** | **559** | **100% valid locator (OCR: 11 trang)** |

- `chunks_sha256` (`data/processed/chunks.jsonl`): `be1b8825944acf9a861fafffeec28d51df7f8efec2374ed0f2768ec7a0946a20`.
- Vector index chính (`$0` Gemini Free Tier, Incremental): `data/indexes/embeddings_gemini_v0.npz` (`531 × 768`, `float16`, `gemini-embedding-001` — **tái sử dụng `211` vector cũ**, chỉ gọi API cho **`320` chunk mới + `6` queries mới** với `14/1000` RPD; tự động bỏ qua `28` chunk nội bộ qua `PrivacyGuard`).
- OpenCode Free OCR: tự động OCR thành công **11 trang** (`9` trang `vj-baggage-and-dg-policy.pdf` + `2` trang `vn-bca-tt-14-2026-avsec.pdf`) bằng `deepseek-v4.1-flash-free` ($0), lưu cache SHA-256 tại `data/processed/ocr_cache/`.

---

## 2. Kết quả Đánh giá Retrieval

### v0.5 (26 câu hỏi — Full Corpus 18 tài liệu / 559 chunks)

| Chỉ số | Hybrid `gemini-embedding-001` (Chính, 768d) |
| --- | ---: |
| `metadata_completeness_rate` | **100.0%** |
| `valid_locator_rate` | **100.0%** |
| `source_recall@5` | **96.2% (25/26)** |
| `MRR` | **0.7994** |
| `ontology_mapping_accuracy` | **100.0% (13/13)** |
| `cross_baggage_leak_rate` | **0.0%** |
| `outdated_doc_filter_rate` | **100.0%** |

*(Cả 6 câu hỏi mới cho `1541/QĐ-CHK`, `3557/CT-CHK`, `14/2026/TT-BCA`, `134/2016/NĐ-CP`, `Vietjet Baggage` và `Vietjet Conditions of Carriage` đều đạt `100%` `recall@5`. Query duy nhất ngoài top-5 là `q-iata-xling-02` vì 2 luật VN mới `1541/QĐ-CHK` và `3557/CT-CHK` được ưu tiên đúng tầng vào top-5 cùng Vietnam Airlines.)*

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

## 3. Trạng thái Hoàn thiện Nguồn Mục tiêu

Toàn bộ **12 nguồn mục tiêu nghiệp vụ** trong `data/raw/source_targets.json` **đã hoàn tất thu thập và nạp kho 100%** (18 tài liệu tổng cộng tính cả 5 PDF nền nội bộ + `48/2026/TT-BXD`).

Gợi ý mở rộng tùy chọn nếu cần ở giai đoạn sau:
- **Thông tư 15/2011/TT-NHNN** (khai báo tiền mặt / ngoại tệ khi xuất nhập cảnh — không nhầm với `11/2011/TT-NHNN` về vàng).
- Sau này có thể chạy lại `python scripts/data/colab_offload.py --task embed --gpu T4` nếu muốn đồng bộ chỉ mục dự phòng offline `BAAI/bge-m3` (`embeddings_v0.npz`) lên bản 559 chunks mới.
