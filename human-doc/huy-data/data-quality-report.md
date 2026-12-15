# Báo cáo Kiểm định Chất lượng Dữ liệu & Retrieval (v0)

- Ngày cập nhật: `2026-12-15`
- Nhánh: `feature/data-foundation`
- Pipeline version: `0.1.0`
- Chế độ chạy đánh giá hiện tại: `BM25 + Ontology (Local)` (sẵn sàng kích hoạt Hybrid Dense Vector `BAAI/bge-m3` khi chạy `colab_offload.py --task embed`)

## 1. Tổng hợp Inventory & Ingestion trên 5 PDF Hiện có

| `source_id` | Loại tài liệu | Trạng thái hiệu lực | Số trang | Số chunks | Phương thức bóc tách |
| --- | --- | --- | ---: | ---: | --- |
| `proj-baggage-agent-plan` | `project_specification` | `active` | 14 | 42 | `pdfplumber_layout` |
| `infra-agent-team-auth-guide` | `technical_integration` | `active` | 5 | 9 | `pdfplumber_layout` |
| `infra-auth-contract-guide` | `technical_integration` | `active` | 5 | 8 | `pdfplumber_layout` |
| `infra-agent-registry-guide` | `technical_integration` | `active` | 5 | 10 | `pdfplumber_layout` |
| `infra-broker-guide-legacy` | `technical_integration` | `superseded` (bởi `infra-agent-team-auth-guide`) | 4 | 6 | `pdfplumber_layout` |
| **Tổng cộng** | **5 tài liệu** | **4 active, 1 superseded** | **33** | **75** | **100% deterministic** |

- `chunks_sha256` (`data/processed/chunks.jsonl`): `453a9926c7273b278b1bc8e06c86f9045fa9ff5a60a22d9f81715ef63c01e62c` (chạy lại pipeline hai lần cho kết quả giống hệt 100%).
- Toàn bộ 5/5 file gốc khớp checksum tại `human-doc/pdf-checksums.sha256`.

## 2. Kết quả Đánh giá Tự động (`data/eval/eval_report_v0.json`)

| Chỉ số | Kết quả đo được | Ngưỡng mục tiêu |
| --- | ---: | --- |
| `metadata_completeness_rate` | **100.0%** | 100% |
| `valid_locator_rate` (truy ngược được file, trang, mục) | **100.0%** | 100% |
| `source_recall@5` (8 query chuẩn trên corpus thật) | **100.0%** | >= 85% |
| `MRR` (Mean Reciprocal Rank) | **0.9167** | >= 0.75 |
| `ontology_mapping_accuracy` (13 case có/không dấu & đa vật) | **100.0%** | >= 90% |
| `cross_baggage_leak_rate` (nhầm xách tay/ký gửi) | **0.0%** | 0.0% |
| `outdated_doc_filter_rate` (lọc tài liệu hết hiệu lực/thay thế) | **100.0%** | 100% |

Ngoài bộ đánh giá trên 5 PDF thật, bộ integration test trên fixture nghiệp vụ (`tests/fixtures/knowledge/synthetic_policy_corpus.json`) cũng xác nhận **0% rò rỉ giữa `cabin` và `checked`**, lọc chính xác theo hãng (`VN` vs `VJ`), lọc bản `expired`, cảnh báo xung đột liên tầng (Cấp 1 vs Cấp 2) và hợp nhất Hybrid RRF với ma trận `embeddings_v0.npz` từ Google Colab Pro.

## 3. Danh sách Nguồn Nghiệp vụ Còn Cần Thu thập Tiếp theo (Kế hoạch Nạp Corpus Thật)

Các mục tiêu dưới đây đã được khai báo sẵn trong `data/raw/source_targets.json` để nạp ngay ở bước thu thập dữ liệu thật cùng **Nhân**:

1. **Pháp luật & An ninh HKVN (Cấp 1 — Bắt buộc)**:
   - `vn-caav-qd-1541`: Quyết định 1541/QĐ-CHK (Cục Hàng không VN) — dùng **OpenCode Free Vision OCR** nếu bản tải về là PDF scan dấu đỏ.
   - `vn-caav-ct-1027-lithium`: Chỉ thị 1027/CT-CHK (2025) về tăng cường kiểm soát pin Lithium.
   - `vn-mot-tt-13-2019-avsec`: Thông tư 13/2019/TT-BGTVT (văn bản hợp nhất Chương trình an ninh hàng không VN).
2. **Quốc tế (Cấp 1 — Public Guidance)**:
   - `iata-lithium-battery-guidance`: PDF hướng dẫn hành khách miễn phí trên `iata.org` (có thể tải thẳng bằng `acquire_source.py fetch --target-id iata-lithium-battery-guidance`).
3. **Vietnam Airlines & Vietjet Air (Cấp 2–3)**:
   - `vna-baggage-overview` & `vna-conditions-of-carriage` (`vietnamairlines.com`).
   - `vj-baggage-and-dg-policy` & `vj-conditions-of-carriage` (`vietjetair.com` — lưu bằng trình duyệt `Ctrl+P -> Save as PDF` rồi nạp qua `acquire_source.py register`).
4. **Hải quan & Cửa khẩu VN**:
   - `vn-customs-nd-134-duty-free`: Nghị định 134/2016/NĐ-CP (sửa đổi bởi NĐ 18/2021/NĐ-CP) Điều 6 định mức hành lý miễn thuế nhập cảnh.
