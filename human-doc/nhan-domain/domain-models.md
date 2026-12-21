# Mô hình nghiệp vụ kiểm tra hành lý

Phiên bản nội bộ `0.1.0` nằm trong [domain](../../src/flight_baggage_agent/domain/). Các model Pydantic mô tả một lượt kiểm tra, các dữ kiện đã biết và kết quả cần bàn giao. Chúng kiểm tra cấu trúc và tính nhất quán của dữ liệu. [Bộ chuẩn hóa](input-normalization.md) chuyển câu nhập tự do thành `NormalizedInput`. Sinh truy vấn, tìm nguồn và thực thi quy định là các bước riêng.

## Chạy thử một lượt kiểm tra

Từ thư mục gốc của repo, dùng môi trường Python 3.11 trở lên đã cài project và nhóm phụ thuộc `dev`. Chạy bộ test domain độc lập cùng hai ca kiểm tra bộ lọc của bộ truy xuất bằng lệnh sau.

```bash
uv run --extra dev python -m pytest -q tests/unit/domain tests/contract/test_domain_retrieval.py
```

Để xem một kết quả, chạy đoạn Python sau ở gốc repo trong môi trường đã cài project.

```python
from pathlib import Path
from flight_baggage_agent.domain.decisions.result import AgentOutput

path = Path("tests/fixtures/domain/decisions/cabin-baggage.json")
result = AgentOutput.model_validate_json(path.read_bytes())
print(result.normalized_input.original_input.raw_text)
for item in result.item_results:
    print(item.item_id, item.status.value, item.reason)
if result.next_question:
    print(result.next_question.item_id, result.next_question.question)
```

Trong ví dụ, kiện xách tay có hai vật. Kéo đã có kết quả vi phạm giả lập. Pin còn thiếu thông số Wh. Giao diện có thể hiển thị cả hai kết quả ngay và chỉ hỏi thêm về pin.

## Mẫu bàn giao cho ứng dụng

Toàn bộ mẫu đều đánh dấu `synthetic=true`. Các kết luận và nguồn mẫu chỉ phục vụ kiểm thử. Không dùng chúng để tư vấn hành khách hoặc đưa vào chỉ mục tài liệu thật.

| Ý định | Mẫu | Điểm cần kiểm tra |
| --- | --- | --- |
| `check_cabin_item` | [Một sạc dự phòng](../../tests/fixtures/domain/decisions/cabin-item.json) | Giữ mAh, để Wh chưa biết và hiển thị một câu hỏi |
| `check_checked_item` | [Nước mắm](../../tests/fixtures/domain/decisions/checked-item.json) | Một vật thuộc hai nhóm, tổng dung tích khác dung tích từng chai |
| `check_cabin_baggage` | [Vali có pin và kéo](../../tests/fixtures/domain/decisions/cabin-baggage.json) | Giữ vi phạm và thông tin còn thiếu của hai vật riêng biệt |
| `check_checked_baggage` | [Vali ký gửi](../../tests/fixtures/domain/decisions/checked-baggage.json) | Hiển thị an toàn vật phẩm, khối lượng, kích thước và hạn mức riêng |

Các mẫu nhỏ trong [items](../../tests/fixtures/domain/items/), [baggage](../../tests/fixtures/domain/baggage/) và [trips](../../tests/fixtures/domain/trips/) có thể ghép thành một `NormalizedInput`. [Test ghép dữ liệu](../../tests/unit/domain/test_fixtures.py) minh họa hai kiện chỉ có tổng khối lượng và một hành trình nối chuyến.

## Tổ chức dữ liệu

| Kiểu | Trách nhiệm |
| --- | --- |
| `AgentInput` | Nhận `conversation_id` do ứng dụng cấp và `raw_text` nguyên văn. Có thể bổ sung ngôn ngữ, thời điểm có múi giờ, hành trình, hành khách và gợi ý ý định. |
| `NormalizedInput` | Giữ lượt gốc, ý định đã xác định, các vật, kiện, hành trình và phần văn bản còn mơ hồ. Cho phép thiếu ý định khi cần hỏi loại hành lý. |
| `Item` | Đại diện một vật hoặc nhóm vật đồng nhất. Hai chai có dung tích khác nhau có hai ID dù cùng danh mục. |
| `ItemClassification` | Gắn ID danh mục, danh mục con, nguồn, phương pháp và độ tin cậy. Một vật có thể chưa phân loại hoặc có nhiều danh mục khác nhau. |
| `BaggageCollection` | Ghi tổng khối lượng, số kiện khai báo và danh sách `BaggagePiece`. Các kiện tham chiếu vật bằng ID, mỗi vật thuộc tối đa một kiện. |
| `Trip` | Lưu các chặng theo thứ tự. Mỗi `FlightSegment` có hãng tiếp thị, hãng khai thác, sân bay, ngày bay và quyền lợi vé riêng. |
| `PassengerContext` | Lưu thông tin liên quan đến trẻ đi cùng, hỗ trợ di chuyển, yêu cầu y tế và quyền lợi hành lý. |
| `ConversationState` | Giữ dữ liệu hiện tại, số phiên bản, một câu hỏi đang chờ và kết quả các phiên bản trước. ID vật phải ổn định qua nhiều lượt. |

Dùng `model_validate` hoặc `model_validate_json` để kiểm tra dữ liệu khi tạo phiên bản mới. Các model bất biến, các danh sách dùng tuple. Tránh `model_copy(update=...)` với dữ liệu bên ngoài vì thao tác này bỏ qua kiểm tra dữ liệu cập nhật.

### Thuộc tính và đơn vị

`Attribute` phân biệt giá trị được cung cấp (`provided`), được suy ra (`inferred`), chưa biết (`unknown`) và không liên quan (`not_applicable`). Giá trị suy ra phải có nguồn, cách suy ra và độ tin cậy trong khoảng 0 đến 1. Cờ `confirmed` ghi nhận xác nhận của người dùng. Giá trị `False` khác với chưa biết.

`Measurement` lưu số thập phân và đơn vị chuẩn. Dùng `Charge` cho mAh, `Energy` cho Wh, `Voltage` cho V, `Weight` cho kg và `Length` cho cm. `Volume` mô tả dung tích vật chứa, `LiquidAmount` mô tả lượng chất lỏng thực tế và có thể bằng 0. Cả hai dùng ml. Dữ liệu JSON có thể ghi số thập phân dưới dạng chuỗi để bảo toàn độ chính xác.

`Item` lưu khối lượng của vật và trạng thái tắt nguồn khi có thông tin. Các nhóm thuộc tính chuyên biệt mô tả pin, chất lỏng, nồng độ cồn theo thể tích, vật sắc nhọn và cách đóng gói. Giá trị chưa biết không được tự suy ra từ tên vật. Nếu hai kiện chỉ biết tổng 40 kg, giữ khối lượng từng kiện chưa biết. Tương tự, tổng ba chiều không xác định ba cạnh.

## Truy xuất và nguồn

Một `RetrievalPlan` giữ `NormalizedInput` và các `EvidenceNeed`. Mỗi nhu cầu nêu mục đích, đối tượng, chặng liên quan và một hoặc nhiều `SearchQuery`. Truy vấn về hạn mức cả hành trình có thể không gắn một vật cụ thể. Hai vật có cùng tên vẫn có thể cần hai nhóm truy vấn độc lập.

Phần tích hợp giữ `query_id` để đối chiếu kết quả, chuyển các trường còn lại của `SearchQuery` sang `RetrievalQuery` bằng `model_dump(mode="json", exclude={"query_id"})`. [Test tương thích](../../tests/contract/test_domain_retrieval.py) kiểm tra hai loại hành lý. Bộ lọc mặc định chỉ chọn bốn loại tài liệu nghiệp vụ. Khi chưa biết hãng khai thác, giữ `carrier` trống.

`Evidence` lưu mã tài liệu, mã đoạn, phiên bản, vị trí, trích đoạn, phạm vi hành lý và trạng thái nguồn. Bộ tích hợp cần lấy `chunk_id` và nội dung từ đoạn gốc, ngày hiệu lực và trạng thái xác minh từ metadata tài liệu. Điểm tương đồng của truy vấn được giữ ở tầng truy xuất.

Mỗi quyết định có nội dung cụ thể phải dẫn đến bằng chứng đã xác minh, đang hiệu lực, đúng loại hành lý và ngoài nhóm tài liệu nội bộ. Nguồn gắn chặng được đối chiếu theo ngày khởi hành của chặng đó. Nguồn chung được đối chiếu với tất cả ngày bay đã biết. Khi thiếu ngày bay, model chỉ kiểm tra trạng thái nguồn đã cung cấp. Việc xác minh nội dung, luật áp dụng cho từng quốc gia và phạm vi chính sách hãng cần bước kiểm tra nghiệp vụ riêng.

## Rule và kết quả

[Rule mẫu](../../tests/fixtures/domain/rules/sample-rule.json) dùng cùng ID bằng chứng với mẫu nước mắm. Một `Rule` có phiên bản, phạm vi, điều kiện, ngoại lệ, các thuộc tính cần có, kết luận và ID bằng chứng. Cây điều kiện hỗ trợ `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `exists`, `all` và `any`. Điều kiện chỉ là dữ liệu. Mã hiện tại chưa tính kết quả bằng cách chạy rule.

`AgentOutput` giữ kết luận tổng thể, kết quả theo từng vật và từng kiện, đề xuất, dữ kiện thiếu, câu hỏi tiếp theo, xung đột và bằng chứng. Mỗi `CheckResult` có lý do và một trong sáu trạng thái sau.

| Trạng thái | Ý nghĩa |
| --- | --- |
| `allowed` | Được phép trong phạm vi đã xét |
| `prohibited` | Không được phép trong phạm vi đã xét |
| `conditional` | Có điều kiện kèm yêu cầu cụ thể |
| `airline_approval_required` | Cần hãng chấp thuận |
| `insufficient_information` | Thiếu dữ kiện quyết định |
| `manual_review` | Cần kiểm tra thủ công |

Ứng dụng dùng `processing_status` để biết lượt kiểm tra đang ở đâu.

- `completed` yêu cầu có kết quả cho các đối tượng đã khai báo. Muốn xác nhận toàn bộ hành lý đạt, phải biết đủ danh sách kiện và nội dung từng kiện, kèm bốn kết quả kiểm tra của từng kiện.
- `needs_information` yêu cầu một câu hỏi trỏ đúng vật, kiện hoặc chặng và thuộc tính còn thiếu. Một vật khác vẫn có thể đã bị xác định vi phạm.
- `needs_review` đi cùng kết luận `manual_review`. Một xung đột phải chỉ ra ít nhất hai bằng chứng khác nhau. Việc tìm thấy cả chính sách hãng và văn bản pháp luật tự nó chưa chứng minh hai nguồn mâu thuẫn.

Các model này dùng nội bộ. Khi tích hợp API hoặc Broker, lớp ứng dụng cần chuyển đổi sang hợp đồng được công bố trong [contracts](../../contracts/README.md). Tránh ghi nguyên văn yêu cầu và dữ liệu hành khách vào log.
