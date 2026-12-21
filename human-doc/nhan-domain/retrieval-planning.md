# Lập kế hoạch truy xuất tài liệu

## Thử với một câu

Ở thư mục gốc của nhánh `feature/retrieval-planning`, đặt `GEMINI_API_KEY` trong môi trường. Chọn một trong các cách chạy bên dưới. Mỗi lần chạy với `--text` mà thiếu `--replay` sẽ gửi tối đa một yêu cầu tạo nội dung. Nếu đã đặt `GEMINI_INPUT_MODEL`, giá trị này được ưu tiên hơn model mặc định.

```bash
uv run python scripts/dev/inspect_retrieval.py --text 'Sữa rửa mặt 75 ml xách tay được không?'
```

Lệnh này in câu tìm tiếng Việt và tiếng Anh theo từng mục đích. Chế độ mặc định `--backend plan` dừng ở kế hoạch. Khi người dùng chỉ nói “đưa lên máy bay”, ứng dụng cần hỏi rõ xách tay hay ký gửi. Không có kết quả tra cứu trong lượt đó.

| Đầu vào | Viết truy vấn | Lượt tạo nội dung |
| --- | --- | --- |
| `--text` | LLM đọc câu và viết truy vấn trong cùng lượt | Một lần cho câu nhập |
| `--cases` và tệp kiểm thử | LLM nhận từng câu, giữ đáp án kỳ vọng ở máy | Tối đa một lần cho mỗi câu, có thể tốn nhiều quota |
| `--replay` | Đọc lại truy vấn và kiểm tra dữ kiện đã lưu | Không gọi model tạo nội dung |
| Tệp `NormalizedInput` hoặc không có đối số | Dùng mẫu Python cũ để so sánh | Không gọi model tạo nội dung |

| Cách tra | Hành vi sau khi có kế hoạch |
| --- | --- |
| `--backend plan` | Chỉ in kế hoạch, không tạo embedding. |
| `--backend bm25` | Tìm trên chỉ mục cục bộ và hiển thị đoạn trích. |
| `--backend gemini` | Gửi riêng từng câu sang dịch vụ embedding để tìm kết hợp với BM25. Có thể phát sinh nhiều lượt mã hóa. Khi dịch vụ mã hóa lỗi, kiểm tra cảnh báo `bm25_fallback`. |

Để xem trước toàn bộ nội dung gửi cho model trên máy, chạy lệnh sau khi đã cài các thư viện của dự án.

```bash
uv run --offline python scripts/dev/inspect_input.py --dry-run --raw --with-queries 'Sữa rửa mặt xách tay được không?'
```

## Tái sử dụng kết quả

Dùng [phản hồi mẫu](../../tests/fixtures/retrieval/fish_sauce_queries.json) để chạy cả luồng kiểm tra và tra BM25 mà không cần khóa. Đây là dữ liệu kiểm thử, chưa phải kết quả đo trên Gemini.

```bash
uv run --offline python scripts/dev/inspect_retrieval.py \
  --replay tests/fixtures/retrieval/fish_sauce_queries.json --backend bm25 --top-k 5
```

Có thể lưu phản hồi gốc từ một lượt Gemini và thử lại với các cách tìm khác nhau. Chỉ dùng dữ liệu thử nghiệm. Giữ tệp ngoài Git và xóa khi không cần vì nội dung có thể chứa thông tin người dùng.

```bash
question='Sữa rửa mặt 75 ml xách tay được không?'
reply_file="$(mktemp)"
uv run python scripts/dev/inspect_input.py --with-queries --raw "$question" > "$reply_file" &&
uv run python scripts/dev/inspect_retrieval.py --replay "$reply_file" --text "$question" --backend bm25
```

Lệnh thứ hai dùng đúng câu gốc để xác minh trích dẫn. Khi chạy `inspect_input.py --with-queries` mà không có `--raw`, kết quả là kế hoạch đã kiểm tra. Để chỉ lấy `NormalizedInput`, dùng [lệnh đọc câu](input-normalization.md) như trước.

## Vai trò của skill

[Skill viết truy vấn](../../src/flight_baggage_agent/application/skills/plan-baggage-queries/SKILL.md) hoạt động cùng ba skill đọc câu. LLM chọn các vấn đề liên quan tới từng vật hoặc kiện, mở rộng từ đồng nghĩa và viết riêng từng ngôn ngữ. Kết quả `search_needs` được kiểm tra tách biệt với dữ kiện về hành lý. Mỗi phần tử có mục đích, đối tượng nếu cần và hai câu `vi`, `en`. Trường `broader` là câu mở rộng tùy chọn. Các câu truy vấn không được coi là bằng chứng hay quy định.

[Ứng dụng](../../src/flight_baggage_agent/application/queries/generated_queries.py) kiểm tra mã vật, mã kiện, phạm vi, độ dài và các trường ngoài hợp đồng. Giới hạn hiện tại là 48 cặp mỗi phản hồi, mỗi câu từ 3 đến 320 ký tự. Nếu thiếu truy vấn cho vật đã rõ hoặc phản hồi sai cấu trúc, ứng dụng báo lỗi và dừng. Bộ kiểm tra chỉ phát hiện được một số dấu hiệu định danh, câu chép nguyên văn và truy vấn trùng. Cần đánh giá riêng độ chính xác của thuật ngữ và ngôn ngữ.

Hãng khai thác, quốc gia, ngày bay, loại hành lý, loại tài liệu và số kết quả do Python áp dụng theo chặng. Khi chưa rõ hãng, truy vấn điều lệ được giữ riêng để xác nhận sau. Nếu LLM bỏ sót phần này, bộ lập kế hoạch dùng lại một cặp câu đã có của vật đó với bộ lọc riêng cho điều lệ. Chỉ tìm nhập cảnh ở điểm đến cuối và kiểm tra nối chuyến từ chặng thứ hai.

Khi bật `--broaden-empty`, bộ thực thi chỉ dùng câu mở rộng do LLM đã soạn nếu cả hai câu chính của cùng vấn đề đều trả về rỗng. Giữ nguyên bộ lọc. Không gọi lại LLM. Chế độ này chưa phát hiện đoạn có kết quả nhưng sai ngữ nghĩa.

## Kết nối các thành phần

```python
from pathlib import Path

from flight_baggage_agent.application.orchestrators.retrieval_planner import RetrievalPlanner
from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter

reader = build_normalizer(Path("data/processed/ontology/ontology_v0.json"))
turn = AgentInput(conversation_id="demo", raw_text="Tôi ký gửi nước mắm được không?")
plan = RetrievalPlanner(top_k=5).plan_turn(turn, reader)
result = execute_plan(plan, KnowledgeRetrievalAdapter(retriever))
for need in plan.needs:
    for hit in result.evidence_for(need.need_id):
        print(need.item_id, need.purpose, hit.source_id, hit.locator)
```

Ví dụ trên dùng `retriever` đã nạp chỉ mục. Dùng `plan_turn` với câu nhập. Khi đã có cặp `context, drafts` từ `normalize_with_queries`, dùng `plan(context, drafts=drafts)` để giữ câu của LLM. `plan(context)` chỉ dùng để đối chiếu cách ghép từ khóa cũ.

[Adapter](../../src/flight_baggage_agent/knowledge/retrieval/adapter.py) chuyển từng `SearchQuery` sang kiểu truy vấn hiện có. [Bộ thực thi](../../src/flight_baggage_agent/application/orchestrators/retrieval_executor.py) chỉ gọi tìm kiếm một lần khi nội dung, bộ lọc và số kết quả trùng nhau trong cùng kế hoạch. Hai vật có thể dùng chung một đoạn. Danh sách `evidence` lưu mỗi đoạn một lần theo `chunk_id`. Dùng `evidence_for` để lấy các trích đoạn đúng thứ tự cùng mã nhu cầu và mã chặng. Nếu một nhu cầu có nhiều truy vấn, các kết quả được ghép theo thứ tự truy vấn và giữ lần xuất hiện đầu tiên. `traces` lưu riêng thứ hạng, chế độ tìm kiếm và cảnh báo của từng lượt.

## Khi thông tin chưa đủ

| Tín hiệu | Cách xử lý ở bước tiếp theo |
| --- | --- |
| `PlanningError` | Hỏi rõ xách tay hay ký gửi, tên vật hoặc vị trí bị mâu thuẫn trước khi tìm. |
| `unplanned_item_ids` | Kiểm tra các vật chưa lập được truy vấn dù phần còn lại của hành lý đã được tìm. |
| `unscoped_policy_need_ids` | Xác nhận hãng khai thác. Kết quả thăm dò có thể chứa chính sách của nhiều hãng. |
| `empty_need_ids` | Kiểm tra độ phủ của kho theo nước, ngày, hãng và loại hành lý. Không suy ra vật được phép mang theo từ việc thiếu kết quả. |
| Cảnh báo về nguồn | Đối chiếu bản gốc. Kết quả thuộc nhiều cấp thẩm quyền cần được kiểm tra trước khi xem là xung đột. |

Một truy vấn có kết quả vẫn có thể chỉ khớp từ khóa chung. Khi đánh giá chất lượng cần đối chiếu với đoạn đích của từng nhu cầu. Tỷ lệ lập kế hoạch thành công và số đoạn thu được không đo độ chính xác của câu trả lời cuối.

## Kiểm thử ngoại tuyến

```bash
uv run --extra dev python -m pytest -q tests/unit/application \
  tests/integration/retrieval/test_planned_retrieval.py
```

Bộ kiểm thử dùng chỉ mục BM25 thực cho nước mắm và kiểm tra khả năng tìm lại trang 16 của điều lệ Vietjet. Phản hồi sinh truy vấn và mã hóa được mô phỏng. Các kiểm thử này không cần khóa Gemini.
