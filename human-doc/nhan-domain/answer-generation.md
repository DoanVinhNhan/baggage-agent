# Trả lời hành khách dựa trên tài liệu

> Tài liệu đối chiếu cho luồng cũ. [Agent một model](single-agent.md) là luồng mặc định của `--answer --text`. Thêm `--legacy` khi cần chạy lại luồng cũ.

Chạy từ thư mục gốc của repo sau khi đặt `GEMINI_API_KEY` trong môi trường. Cờ `--answer` bật bước đọc tài liệu và trả lời bằng tiếng Việt. Khi bỏ cờ này, lệnh vẫn hiển thị truy vấn hoặc các đoạn tìm được như trước.

```bash
uv run python scripts/dev/inspect_retrieval.py --legacy --answer --top-k 3 \
  --text 'Bắp rang có được xách tay lên máy bay không?'
```

| Bước | Cấu hình | Dữ liệu sử dụng |
| --- | --- | --- |
| Chuẩn hóa | `GEMINI_INPUT_MODEL` | Câu người dùng, danh mục và ba skill đọc câu. |
| Lập truy vấn | `GEMINI_QUERY_MODEL` | Dữ kiện đã kiểm tra và skill viết truy vấn song ngữ. |
| Tra cứu | `--backend gemini` | Kết hợp embedding của từng câu tìm với BM25. Dùng `--backend bm25` để chỉ tra cứu tại máy. |
| Trả lời | `GEMINI_ANSWER_MODEL` | Dữ kiện có liên quan, các đoạn tìm được và riêng [skill trả lời](../../src/flight_baggage_agent/application/skills/answer-baggage-question/SKILL.md). |

Model thứ ba mặc định là [Gemini 3.8 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash). Thay đổi `GEMINI_ANSWER_MODEL` để thử model khác có hỗ trợ đầu ra có cấu trúc. Ba bước sinh văn bản dùng chung khóa, mỗi bước có một lần gọi riêng. Các lượt tạo embedding được tính riêng. Khi embedding lỗi, lệnh báo nếu phải dùng BM25 thay thế.

## Thử riêng bước trả lời

Lệnh dưới đây dùng lại dữ kiện và truy vấn mẫu về nước mắm. Ứng dụng tra cứu trên chỉ mục BM25 tại máy rồi gửi một yêu cầu cho model trả lời nếu tìm được đoạn phù hợp. Không gọi hai model trước hoặc dịch vụ embedding.

```bash
uv run python scripts/dev/inspect_retrieval.py --legacy --answer --backend bm25 \
  --replay tests/fixtures/retrieval/fish_sauce_queries.json
```

Với tệp có hai phản hồi lưu bằng `inspect_input.py --with-queries --raw`, dùng `--replay` cùng `--text` để đối chiếu câu gốc. Xem [cách lưu và dùng lại kết quả](retrieval-planning.md#tái-sử-dụng-kết-quả). Cờ `--answer` không dùng chung với `--backend plan` vì bước trả lời cần tài liệu.

## Cách đọc kết quả

Ứng dụng hiển thị phạm vi hành lý, dữ kiện hành trình nếu có và lời giải thích. Mỗi số trong ngoặc vuông trỏ tới tên tài liệu, vị trí, phiên bản và liên kết gốc nếu có. Các thông tin này lấy từ kho tài liệu. Khi thiếu dữ kiện quyết định, hành khách nhận một câu hỏi tiếp theo. Lệnh xử lý một lượt và chưa tự lưu lịch sử trò chuyện.

- Nếu chưa rõ loại hành lý hoặc tên vật, ứng dụng dừng trước khi lập truy vấn.
- Nếu không có đoạn công khai phù hợp, ứng dụng báo chưa đủ căn cứ và bỏ qua model thứ ba.
- Khi nguồn đang chờ xác minh hoặc quá hạn rà soát, ứng dụng chỉ tiếp nhận ý kiến tham khảo hoặc thông báo mâu thuẫn từ nguồn đó. Việc chưa thấy một vật trong danh sách cấm không chứng minh vật đó được phép.
- Nếu trích dẫn sai hoặc gắn nhầm đối tượng, ứng dụng yêu cầu kiểm tra lại và loại lời giải thích không xác minh được. Khi hai nguồn mâu thuẫn, người dùng cần đối chiếu với đơn vị có thẩm quyền.

## Tích hợp trong Python

Dùng một `RetrievalResult` vừa tạo bởi `execute_plan` với bộ truy xuất và danh mục nguồn tin cậy. Không nhận trực tiếp trạng thái xác minh hoặc quyền chia sẻ tài liệu từ người dùng.

```python
from flight_baggage_agent.interfaces.cli.answer import build_answer_generator, render_answer

answer = build_answer_generator().answer(result)
print(render_answer(answer))
```

[AnswerGenerator](../../src/flight_baggage_agent/application/orchestrators/answer_generator.py) nhận một `LanguageModel` độc lập. `answer.output` là `AgentOutput`. `answer.citations` liên kết từng ý, đoạn trích, vật hoặc kiện và chặng tương ứng. Tránh ghi toàn bộ đối tượng này vào nhật ký vì nó có chứa câu gốc.

[Bước chuẩn bị dữ liệu](../../src/flight_baggage_agent/application/queries/answer_context.py) gửi các giá trị đã chuẩn hóa và một số dữ kiện hành trình cần đối chiếu. Câu gốc, mã hội thoại, số hiệu chuyến bay, thông tin y tế của hành khách và đường dẫn cục bộ được giữ ngoài yêu cầu thứ ba. Chỉ gửi đoạn công khai có quyền sử dụng phù hợp. Các đoạn được chọn lần lượt theo thứ hạng của từng nhu cầu, tối đa 40 đoạn và 60.000 ký tự trích đoạn. Đoạn trùng chỉ gửi một lần. Khi phải bỏ bớt nội dung, hệ thống không xác nhận toàn bộ hành lý đạt.

Python kiểm tra đoạn trích nguyên văn, phạm vi, hiệu lực, trạng thái xác minh và điều kiện hoàn tất của [mô hình nghiệp vụ](domain-models.md). Việc trích đúng chữ chưa bảo đảm mô hình diễn giải đúng nghĩa. Bộ kiểm tra quy tắc định lượng độc lập vẫn cần được triển khai.

## Kiểm thử ngoại tuyến

```bash
uv run --extra dev python -m pytest -q tests/unit/application/test_answer_generator.py \
  tests/integration/retrieval/test_answer_cli.py
```

Kiểm thử tích hợp dùng chỉ mục thật và mô phỏng các phản hồi HTTP. Kết quả kiểm thử đánh giá luồng xử lý và kiểm tra nguồn, chưa đo chất lượng phân tích của Gemini trên câu hỏi thực.
