# Processed data

Lưu dữ liệu được tạo từ raw data cùng pipeline version và locator về nguồn gốc.

## Tóm tắt đề mục và đoạn

`chunk_previews.json` lưu một tóm tắt tiếng Việt dài 1–2 câu theo từng `chunk_id`, kèm SHA-256 của nguyên văn, phiên bản, model và prompt. Khi chọn mã C, agent thấy bản tóm tắt. Mở đoạn để đọc nguyên văn và lấy trích dẫn theo tài liệu và trang từ trường `citation`. Tóm tắt không tham gia chỉ mục tìm kiếm.

Chạy tại thư mục gốc để kiểm tra ngoại tuyến.

```bash
uv run python scripts/data/build_chunk_previews.py
uv run python scripts/data/build_section_summaries.py
```

Sau khi cập nhật kho, dùng lệnh dưới đây để tạo các bản còn thiếu, sai định dạng hoặc không khớp nội dung. Lệnh gọi DeepSeek V4 Flash qua OpenRouter có tính phí và cần `OPENROUTER_API_KEY`. Công cụ kiểm tra quyền sử dụng và checksum của nguồn trước khi gửi.

```bash
uv run --env-file .env python scripts/data/build_chunk_previews.py --generate
uv run --env-file .env python scripts/data/build_section_summaries.py --generate
```

`section_summaries.json` lưu tóm tắt 1–2 câu theo `section_id` cho đề mục có nhiều đoạn. Model nhận tiêu đề tài liệu, tên đề mục và toàn bộ nguyên văn các đoạn thuộc đề mục. Đề mục chỉ có một đoạn dùng lại nguyên tóm tắt của đoạn đó. Cả ba cấp dùng trường `summary`.

Tiến độ nằm trong `.cache/` để có thể chạy tiếp. Tệp tương ứng trong `data/processed` chỉ được thay khi đã có đủ tóm tắt. Nếu tóm tắt đoạn bị thiếu hoặc lỗi thời, agent dùng tên đề mục hoặc tiêu đề tài liệu để định vị đoạn.

