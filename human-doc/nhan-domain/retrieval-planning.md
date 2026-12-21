# Lập kế hoạch truy xuất tài liệu

Mục tiêu là tìm được đoạn tài liệu liên quan đến từng vật và từng chặng. Kết quả của bước này là các trích đoạn kèm nguồn, thứ hạng và những nội dung còn thiếu. Bước đánh giá quy định sẽ kiểm tra tính áp dụng trước khi đưa ra kết luận cho hành khách.

## Chạy thử tại thư mục gốc

Lệnh đầu chỉ in kế hoạch. Lệnh sau chạy BM25 trên chỉ mục có sẵn. Cả hai đều dùng [mẫu nước mắm ký gửi](../../tests/fixtures/retrieval/fish_sauce.json) và chạy ngoại tuyến.

```bash
uv run python scripts/dev/inspect_retrieval.py
uv run python scripts/dev/inspect_retrieval.py --backend bm25 --top-k 5
```

Có thể truyền đường dẫn đến một tệp `NormalizedInput` sau tên chương trình. Giá trị `--top-k` giới hạn số đoạn của từng truy vấn, từ 1 đến 50. Mặc định là 5.

Khi cần thử truy xuất kết hợp, đặt `GEMINI_API_KEY` trong môi trường rồi chạy lệnh dưới đây. Chế độ này gửi văn bản truy vấn đã chuẩn hóa tới dịch vụ embedding. Nên xem kế hoạch trước và chỉ dùng dữ liệu thử nghiệm. Mỗi truy vấn khác nhau có thể phát sinh một lượt gọi. Chương trình hiển thị `hybrid` khi dùng cả hai chỉ mục và `bm25_fallback` cùng lý do khi bộ mã hóa không trả được vector phù hợp.

```bash
uv run python scripts/dev/inspect_retrieval.py --backend gemini --top-k 5
```

Sau khi tích hợp phần đọc câu bằng LLM, chế độ `--cases` cần `GEMINI_API_KEY`. Mỗi câu gốc được gửi một lần tới Gemini cùng ba skill, kể cả khi dùng `--backend bm25` hoặc `--backend plan`. Chỉ dùng câu thử nghiệm phù hợp. Các đáp án kỳ vọng và mã tình huống được giữ cục bộ. Để chạy hoàn toàn ngoại tuyến, truyền mẫu `NormalizedInput` đã có và chọn `plan` hoặc `bm25`.

```bash
uv run python scripts/dev/inspect_retrieval.py \
  --cases data/eval/domain/input-normalization-v1.json --backend bm25 --top-k 3
```

## Từ một vật đến các truy vấn

Với nước mắm ký gửi trên chặng nội địa do Vietjet khai thác, kế hoạch tìm năm loại thông tin. Mỗi dòng trong bảng là một nhu cầu có thứ hạng riêng.

| Mục đích | Từ khóa tiêu biểu | Cần kiểm tra khi đọc nguồn |
| --- | --- | --- |
| Điều kiện vận chuyển | Nước mắm, thực phẩm dạng lỏng, fish sauce | Đoạn có đề cập đến đúng loại thực phẩm và cách mang không? |
| Thể tích | Dung tích vật chứa, tổng thể tích, 5000 ml | Giới hạn áp dụng cho từng chai hay cho tổng lượng? |
| Đóng gói | Chống rò rỉ, leak-proof, food packing | Đoạn có nêu yêu cầu đóng gói cho loại vật này không? |
| Mùi | Thực phẩm có mùi, unpleasant odour, fermented foods | Đoạn có nêu trực tiếp nước mắm hay chỉ nêu nhóm thực phẩm? |
| Chính sách hãng | Vietjet Air, conditions of carriage | Văn bản có thuộc đúng hãng và áp dụng cho ngày bay không? |

Ca kiểm thử trên chỉ mục BM25 phiên bản 0 đối chiếu truy vấn về mùi với trang 16 của [Điều lệ vận chuyển Vietjet](../../data/raw/airlines/vj/vj-conditions-of-carriage.pdf#page=16), mã tài liệu `vj-conditions-of-carriage`. Việc tìm thấy cụm “fish sauce” chỉ xác nhận khả năng tìm đúng đoạn. Cần đọc điều khoản, ngoại lệ và trạng thái xác minh trước khi dùng đoạn đó.

## Kết nối các thành phần

[RetrievalPlanner](../../src/flight_baggage_agent/application/orchestrators/retrieval_planner.py) nhận `NormalizedInput` và tạo `RetrievalPlan`. [Từ vựng truy xuất](../../src/flight_baggage_agent/application/queries/retrieval_terms.py) sử dụng tên chuẩn, nhóm vật, nhóm con và các số đo liên quan. Không ghép nguyên văn câu hỏi, tên thô hoặc mã hội thoại vào truy vấn. Trường hợp chỉ có danh mục dự đoán đang chờ xác nhận sẽ được giữ lại để hỏi thêm.

Mỗi nhu cầu có mã riêng và gắn với một vật, một kiện hoặc cả hành lý. Với nhiều chặng, bộ lập kế hoạch tách hãng khai thác, nước xuất phát và ngày bay của từng chặng. Quy định nối chuyến và nhập cảnh dùng nhóm nguồn địa phương riêng. Khi chỉ biết nước đến, truy vấn nhập cảnh là bước thăm dò và vẫn cần xác nhận có qua biên giới hay không. Hãng bán vé không được tự động dùng làm hãng khai thác.

Đoạn dưới dùng `context` do bộ chuẩn hóa tạo và `retriever` là một `KnowledgeRetriever` đã nạp chỉ mục.

```python
from flight_baggage_agent.application.orchestrators.retrieval_planner import RetrievalPlanner
from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter

plan = RetrievalPlanner(top_k=5).plan(context)
result = execute_plan(plan, KnowledgeRetrievalAdapter(retriever))
for need in plan.needs:
    for hit in result.evidence_for(need.need_id):
        print(need.item_id, need.segment_id, need.purpose, hit.source_id, hit.locator)
```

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

Bộ kiểm thử dùng chỉ mục BM25 thực cho nước mắm, dữ liệu giả lập để kiểm tra phạm vi và phản hồi HTTP mô phỏng để kiểm tra nội dung gửi vào bộ mã hóa. Không cần khóa Gemini.
