# Từ điển hành lý v1

Bản nháp dùng để mở rộng truy vấn theo tên cụ thể, nhóm cha và từ đồng nghĩa. Mỗi vật phẩm hoặc tình huống cấp 4 thuộc một nhánh cấp 3. Đặc tính và quan hệ được lưu riêng. Ví dụ, một vật phẩm có thể chứa pin nhưng hành khách chưa chắc đã mang theo pin. Khi tra cứu, giữ cả tên gốc và mục đích sử dụng. Quyết định vận chuyển cần có căn cứ trực tiếp trong tài liệu phù hợp.

## Tra cứu ngoại tuyến

Từ gốc repo, chạy bằng Python 3.12.

```bash
python scripts/data/ontology_v1/lookup.py 'bánh mì mang lên ăn'
python scripts/data/ontology_v1/lookup.py 'bút tiêm insulin và túi gel lạnh'
python -m unittest discover -s tests/unit/knowledge -p 'test_ontology_v1.py'
```

Trong gói tra cứu độc lập, mở `ontology-review.html` hoặc chạy `python code/lookup.py 'banh mi'`. Chạy `python code/test_ontology_v1.py` để kiểm thử. Đặt `BAGGAGE_ROOT` trỏ đến repo nếu muốn kiểm tra mã đoạn gốc trong kho.

Tệp `data/processed/ontology/ontology_v1.json` trong repo tương ứng với `artifact/ontology_v1.json` trong gói. Có thể chọn bản khác bằng `--file`. Agent hiện vẫn dùng v0.

| Trường | Cách đọc |
| --- | --- |
| `nodes`, `concepts` | Cấp 1–3 và cấp 4. Đi theo `parent_id` để tìm nhóm cha. Mã cấp 4 phụ thuộc vào nhánh và tên tiếng Việt đã chuẩn hóa. |
| `facets`, `relations` | Các đặc tính và liên kết hỗ trợ tìm kiếm. Cần kiểm chứng riêng từng thuộc tính còn chưa rõ. |
| `origin`, `review_status` | Phân biệt mục biên tập và ứng viên do mô hình đề xuất. |
| `mention_count`, `mention_examples` | Số đoạn khớp tên trong thân bài và tối đa bốn mã đoạn để đối chiếu. |
| `catalog_refs` | Đối chiếu tên với danh mục ngoài. Có thể khớp từ đa nghĩa. |
| `legacy`, `legacy_subtype_hints` | Liên kết từ v0 sang các mục có thể tương ứng. |

## Tạo dữ liệu

Tên nhánh nằm trong `tree.tsv`. Các tệp `terms.tsv`, `actions.tsv`, `extra.tsv` chứa mục biên tập. Các tệp `labels.tsv`, `legacy.tsv`, `relations.tsv` lần lượt bổ sung tên gọi, gợi ý ánh xạ từ phiên bản cũ và quan hệ.

DeepSeek V4 Flash đề xuất tên thông dụng cho từng nhánh cấp 3. Ba lượt độc lập theo nhóm cấp 2 tìm thêm vật dụng hay mang khi đi xa, trường hợp ít gặp và cách gọi ở Việt Nam. Mỗi nhóm được rà soát tối đa năm vòng. Dừng khi hai vòng liên tiếp bổ sung dưới 2% số tên khác nhau trước bước lọc. Chỉ số này đo số tên mới, chưa đo mức đầy đủ của cây.

Hai bước lọc kiểm tra tính phù hợp của tên và phân nhóm. Khi biên dịch, mục biên tập được ưu tiên. Ứng viên do mô hình sinh chỉ giữ cặp tên Việt và Anh. Mã nguồn rà soát tại máy toàn bộ thân bài, tóm tắt và đề mục. Tóm tắt và đề mục chỉ góp vào danh sách nhóm của từng tài liệu. Các lần gọi mô hình chỉ dùng tên nhóm và các đề xuất thuật ngữ.

Tên vật phẩm được đối chiếu với [Google Product Taxonomy](https://support.google.com/merchants/answer/6324436?hl=en), [Open Food Facts](https://world.openfoodfacts.org/data/taxonomies/categories.json) và [FAA PackSafe](https://www.faa.gov/hazmat/packsafe/printable-chart). Các đối chiếu này giúp kiểm tra từ vựng. Khớp tên chưa xác nhận phạm vi áp dụng của quy định.

## Dựng lại

Cần repo có `catalog.json`, `chunks.jsonl`, `document_guides` và `ontology_v0.json` đồng bộ. Ví dụ sau dùng mã ở gốc repo và đặt `ONTOLOGY_OUT` trỏ tới thư mục giải nén có sẵn `cache`. Cần `pdftotext` khi trích văn bản từ biểu đồ FAA. Bước `sources.py` tải các danh mục công khai còn thiếu. Lưu bản gốc `external/sources.json` để so sánh mã SHA-256 nếu các danh mục thay đổi.

```bash
set -e
export BAGGAGE_ROOT="$PWD"
export ONTOLOGY_OUT="/path/to/ontology-v1"
export BENCH_DIR="/path/to/benchmarks"
export ONTOLOGY_LIVE=0
builder=scripts/data/ontology_v1
python "$builder/sources.py"
python "$builder/compile_tree.py"
python "$builder/audit.py"
python "$builder/evaluate.py"
python "$builder/viewer.py"
```

Dùng `builder="$ONTOLOGY_OUT/code"` nếu chạy mã trong gói. Bốn tệp `generated.json`, `rounds.json`, `selected.json`, `screened.json` trong `cache` đủ để biên dịch lại mà không gọi mô hình. Nếu thiếu bộ câu hỏi, có thể bỏ bước `evaluate.py` và xem kết quả lưu sẵn khi dữ liệu giữ nguyên. Thư mục mặc định của mã trong repo là `.build` bên cạnh mã tạo dữ liệu. Bước biên dịch ghi vào `artifact` bên trong thư mục đầu ra.

Muốn tạo đề xuất mới, chạy lần lượt `generate.py`, `filter.py` và `screen.py` trước khi biên dịch. Chỉ khi đặt `ONTOLOGY_LIVE=1` mới gọi OpenRouter cho yêu cầu thiếu trong bộ nhớ đệm. Khi đó cần `httpx` và `OPENROUTER_API_KEY`. Biến `ONTOLOGY_BUDGET` mặc định là 0.50 USD, tính theo nhật ký chi phí của thư mục đầu ra. Các yêu cầu đã gửi song song vẫn có thể làm tổng phí vượt mức này.

## Đánh giá

`BENCH_DIR` chứa `independent-baggage-questions-30.txt` và `baggage-flexibility-bench-30.txt`, mỗi câu một dòng theo thứ tự ban đầu. Nhãn kỳ vọng được gán thủ công trong `evaluate.py`. Phép thử đo số khái niệm mục tiêu có cụm từ khớp, mỗi vị trí chỉ được dùng một lần. F07 chưa đủ thông tin để gán vật phẩm. Điểm chưa phản ánh độ chính xác của xếp hạng tài liệu, chất lượng câu trả lời hay các kết quả khớp thừa.

Xem `checks/branches.tsv` để rà soát nhánh ít căn cứ, `checks/documents.tsv` và `checks/matches.tsv` để truy ngược đoạn gốc, `checks/review-terms.tsv` để kiểm tra các cụm còn nghi vấn, `checks/evaluation.tsv` để xem từng câu. Các cụm cần xem xét có thể chứa tiêu đề và nhiễu văn bản. Nên kiểm tra thủ công những từ đa nghĩa trước khi bật mở rộng truy vấn tự động.
