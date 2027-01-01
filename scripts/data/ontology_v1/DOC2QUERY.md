# Doc2Query cho ontology hành lý

Bộ này dùng để thử tìm nút phù hợp với câu hỏi của hành khách. Các câu hỏi mô phỏng không chứa đáp án đã xác minh. Trước khi kết luận vẫn phải đọc quy định theo đúng vật phẩm, hành trình và phạm vi áp dụng.

## Đọc dữ liệu

Bản trong repo ở `data/processed/ontology/doc2query_v1.json`. Trong gói độc lập, mở `doc2query-review.html` để tra cứu có dấu hoặc không dấu. Nhấn tên nhánh phía trên tên mục để xem các câu của nhóm cha. Bảng phẳng `artifact/questions.tsv` lưu từng câu trên một dòng. Tệp `artifact/doc2query_v1.json` nhóm câu theo nút.

| Cấp | Phạm vi | Số nút | Câu mỗi nút | Tổng |
|---|---|---:|---:|---:|
| 1 | Vật phẩm hoặc nghiệp vụ | 2 | 12 | 24 |
| 2 | Nhóm lớn | 25 | 8 | 200 |
| 3 | Loại vật phẩm hoặc tình huống chung | 150 | 5 | 750 |
| 4 | Vật phẩm hoặc thao tác cụ thể | 2.624 | 3 | 7.872 |

Giữ `node_id` để nối với `ontology_v1.json` và `path` để đi lên các cấp cha. Mỗi câu có `question_id` tính từ mã nút và văn bản chuẩn hóa. Khi lập chỉ mục, nên tính điểm theo nút để một nhóm có nhiều câu không chiếm hết kết quả. Tập này chưa được tích hợp vào chỉ mục hay luồng trả lời.

## Cách tạo

DeepSeek V4 Flash trên OpenRouter tạo câu hỏi tiếng Việt từ tên nút, nhánh cha và mô tả ngắn biên soạn theo chủ đề của tài liệu. Nội dung gốc và câu hỏi đánh giá được giữ ở máy. Tổng cộng có 68 chủ đề. Trong số này, 67 chủ đề có liên kết tới 163 đoạn thuộc 49 tài liệu. Một chủ đề riêng về sự cố pin dùng mô tả tình huống. Cấp 1 được xây dựng theo các hướng hỏi tổng quát. Các nút cấp 1–3 và từng nghiệp vụ cấp 4 được sinh riêng ở lượt hoàn thiện để tránh lẫn sang nhánh bên cạnh. Những vật phẩm cùng loại có thể được sinh theo lô.

| Trường | Ý nghĩa |
|---|---|
| `basis=overview` | 24 câu định hướng cấp 1. |
| `basis=topic_summary` | 8.811 câu có ngữ cảnh chủ đề. Một số vật phẩm được suy rộng từ nhóm cha. |
| `basis=ontology` | 11 câu chỉ từ mô tả sự cố pin hoặc thiết bị, cần tìm thêm nguồn. |
| `topic_ids` | Tra trong `topic_cards` để lấy mô tả và `reference_chunk_ids`. Các mã đoạn tham chiếu áp dụng cho chủ đề của nút. Mỗi câu có thể hỏi ngoài phần mà các đoạn này giải đáp. |
| `mention_examples` | Tối đa bốn đoạn khớp tên trong ontology v1. Khớp chữ có thể trùng nghĩa khác. |
| `generation` | Lượt tạo bộ câu được chọn. `single_node` là lượt tách riêng từng nút. |
| `edited` | Có đánh dấu ở 94 câu đã biên tập thêm hoặc sửa cách diễn đạt sau khi gọi mô hình. |

Trong 2.624 mục cấp 4, 536 mục có tên khớp trực tiếp với thân bài theo từ điển. Những mục khác vẫn có thể có quy định chung ở cấp cha. Không dùng các mã tham chiếu như nhãn đánh giá mặc định về mức liên quan của từng câu.

## Kiểm tra và dựng lại

Trong repo, chạy `python -m unittest discover -s tests/unit/knowledge -p 'test_doc2query_v1.py'`. Kiểm thử đối chiếu phiên bản cây, mã và số câu ở từng nút, tên vật phẩm, trường hợp dễ nhầm, trùng câu sau chuẩn hóa và mã đoạn. Các phép thử chưa chấm độ đúng về ngữ nghĩa của toàn bộ câu.

Gói độc lập có mã sinh câu, thẻ chủ đề, các lượt trả về và nhật ký chi phí trong `cache`. Để dựng lại từ dữ liệu đã lưu, chạy ở gốc gói bằng Python 3.12. Đặt `BAGGAGE_ROOT` trỏ tới repo có cùng phiên bản `data/processed/chunks.jsonl`. Nếu chỉ cần xem, dùng trực tiếp trang HTML.

```bash
export BAGGAGE_ROOT="/path/to/flight-baggage-agent"
export ONTOLOGY_LIVE=0
python code/build.py
python code/viewer.py
python code/test_doc2query_v1.py
```

Để sinh ứng viên mới, các bước trước khi biên dịch là `python code/doc2query.py generate`, `python code/review.py 1 2` rồi `python code/focus.py`. Chế độ mặc định chỉ đọc bộ nhớ đệm. Cần `httpx`, `OPENROUTER_API_KEY` và `ONTOLOGY_LIVE=1` để gửi yêu cầu còn thiếu có tính phí. Nên dùng bản sao của gói cho lần chạy mới và duyệt lại `code/edits.tsv` theo vị trí các câu đã thay đổi. Nếu số câu, tên mục hoặc kiểm tra trùng lặp chưa đạt, bước biên dịch dừng để chờ duyệt. Chi phí tại `checks/metrics.json` bao gồm chạy thử, thử lại và rà soát.
