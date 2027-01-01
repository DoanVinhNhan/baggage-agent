# Contract v0 - Baggage Agent payload

> Bản lưu 0.1.0 phục vụ đối chiếu và kiểm thử tương thích. Dịch vụ mới dùng [hợp đồng v1](../v1/README.md).
- Agent: `team_2_baggage`
- Nguồn sự thật: `src/flight_baggage_agent/interfaces/contracts/v0.py`
- JSON Schema sinh tự động: `request.schema.json`, `response.schema.json`
- Ví dụ: `examples/`

Contract này mô tả **payload** nằm trong envelope của Broker (`envelope.payload`). Envelope do Broker quy định; contract không đổi envelope.

## 1. Envelope Broker

| Trường envelope | Bắt buộc | Quy ước trong contract v0 |
| --- | --- | --- |
| `message_id` | Có | UUID, là idempotency key. Gửi lại đúng tin (cùng nội dung) khi lỗi mạng: Broker trả `duplicate: true` |
| `timestamp` | Có | UTC, ISO 8601 |
| `from` / `to` | Có | Agent ID; `from` phải trùng `sub` trong JWT |
| `type` | Có | `request` cho yêu cầu; `response` cho mọi trả lời, kể cả lỗi (xem mục 5) |
| `payload` | Có | Request payload hoặc response payload của contract này |
| `conversation_id` | Nên có | Giữ nguyên qua mọi lượt hỏi tăng dần. Thiếu thì Agent dùng chính `message_id` của request làm `conversation_id` khi trả lời |
| `reply_to` | Có trong trả lời | `message_id` của request được trả lời |
| `X-Trace-Id` / `trace_id` | Nên có | Gửi qua header `X-Trace-Id`; Broker trả lại trong trường `trace_id` khi nhận. Trả lời giữ nguyên trace |

Broker chỉ chấp nhận `type` là `request`, `response` hoặc `final`. **Không có type `error`**: lỗi được gửi bằng `type: response` với `payload.status: "error"`.

## 2. Operation và capability

| Capability (Registry) | `operation` | Kết quả chính |
| --- | --- | --- |
| `baggage_check_cabin_item` | `check_cabin_item` | Kết luận một vật trong hành lý xách tay |
| `baggage_check_checked_item` | `check_checked_item` | Kết luận một vật trong hành lý ký gửi |
| `baggage_check_cabin` | `check_cabin_baggage` | Kết luận toàn bộ hành lý xách tay |
| `baggage_check_checked` | `check_checked_baggage` | Kết luận toàn bộ hành lý ký gửi |
| `baggage_detect_items` | `detect_items` | Danh sách vật phẩm nhận dạng từ đầu vào (`result.items`) |
| `baggage_policy_sources` | `get_policy_sources` | Danh sách nguồn áp dụng (`result.sources`) |

## 3. Request payload

```json
{
  "contract_version": "0.1.0",
  "operation": "check_cabin_item",
  "input": {
    "raw_text": "Tôi mang pin dự phòng 20000mAh lên máy bay được không?",
    "items": [{ "item_id": "item-1", "raw_name": "pin dự phòng 20000mAh", "attributes": {} }],
    "trip": { "origin": "HAN", "destination": "SGN" },
    "baggage": [],
    "locale": "vi"
  },
  "answers": []
}
```

| Trường | Bắt buộc | Ghi chú |
| --- | --- | --- |
| `contract_version` | Có | SemVer |
| `operation` | Có | Một trong 6 operation ở mục 2 |
| `input.raw_text` | Có | Văn bản gốc, 1-4000 ký tự; luôn được giữ để kiểm toán |
| `input.items[]` | Không | Vật phẩm đã tách sẵn. `raw_name` bắt buộc; `item_id` ổn định trong conversation |
| `input.items[].attributes` | Không | Thuộc tính quyết định; giá trị số dùng `{value, unit, raw}` |
| `input.trip` | Không | Ngày bay, IATA sân bay, quá cảnh, hãng bán vé, hãng khai thác, hạng, gói giá |
| `input.baggage[]` | Không | Từng kiện: loại, khối lượng, kích thước, danh sách `item_ids` |
| `answers[]` | Không | Trả lời `next_question` trước đó: `{question_id, value}` |

Nguyên tắc dữ liệu: chỉ gửi trường đã biết, không điền giá trị mặc định có thể làm đổi kết luận; giữ giá trị gốc trong `raw`.

## 4. Response payload thành công

`status: "ok"` và có `result`:

| Trường `result` | Ý nghĩa |
| --- | --- |
| `decision.status` | Trạng thái kết luận tổng (mục 4.1) |
| `decision.summary` | Câu kết luận trực tiếp |
| `baggage_type` | `cabin` hoặc `checked` |
| `trip_scope` | Phạm vi hành trình đang xét |
| `items[]` | Kết luận từng vật: `decision`, `conditions`, `violations`, `missing_information`, `source_ids` |
| `conditions[]`, `violations[]` | Điều kiện phải đáp ứng, điểm chưa phù hợp; mỗi mục có `source_ids` |
| `missing_information[]` | Dữ liệu còn thiếu có thể làm đổi kết luận |
| `next_question` | Một câu hỏi có giá trị cao nhất, hoặc không có |
| `recommended_actions[]` | Hành động người dùng nên làm |
| `sources[]` | Nguồn, phiên bản, ngày hiệu lực, vị trí trong tài liệu |
| `confidence` | 0-1, có thể không có |
| `manual_review_required` | Cờ cần người có thẩm quyền xác nhận |
| `warnings[]` | Cảnh báo, ví dụ `mock_response` |
| `mock` | `true` khi kết quả đến từ handler mô phỏng |

### 4.1. Trạng thái kết luận

| `decision.status` | Ý nghĩa (agent-specification.md) |
| --- | --- |
| `allowed` | Được phép |
| `not_allowed` | Không được phép |
| `allowed_with_conditions` | Được phép có điều kiện |
| `airline_approval_required` | Cần hãng chấp thuận |
| `insufficient_information` | Chưa đủ thông tin |
| `manual_review_required` | Cần kiểm tra thủ công |

### 4.2. Hỏi tăng dần

1. Agent trả `insufficient_information` kèm `next_question` (`question_id`, `text`, `field`, `expected_type`, `unit`).
2. Bên gọi gửi request mới, **cùng `conversation_id`**, cùng `operation`, kèm `answers: [{question_id, value}]` và lặp lại `input` đã biết.
3. Agent trả kết luận mới hoặc câu hỏi tiếp theo.

Ví dụ: `examples/request-check-cabin-item.json` → `examples/response-insufficient-information.json` → `examples/request-followup-answer.json` → `examples/response-allowed-with-conditions.json`.

## 5. Response payload lỗi

Envelope `type: response`, payload `status: "error"` và có `error`:

```json
{
  "contract_version": "0.1.0",
  "operation": "check_cabin_item",
  "status": "error",
  "error": { "code": "invalid_payload", "message": "...", "retryable": false, "details": [] }
}
```

| `error.code` | Khi nào | `retryable` | Bên gọi nên làm |
| --- | --- | --- | --- |
| `invalid_payload` | Payload sai schema; `details` chỉ chứa `field` và `error`, không lặp lại dữ liệu người dùng | false | Sửa payload, gửi message mới |
| `unsupported_contract_version` | `contract_version` khác `0.1.x` | false | Đổi sang phiên bản được hỗ trợ |
| `unsupported_operation` | `operation` không có trong mục 2 | false | Kiểm tra capability |
| `internal_error` | Agent lỗi nội bộ sau 3 lần thử | true | Gửi lại sau, với `message_id` mới |

Lỗi hạ tầng (401, 403, 404, 409 của Broker hoặc Identity) không phải lỗi contract; xem `human-doc/integration-guide.md`.

## 6. Quy tắc phiên bản và tương thích

- `contract_version` theo SemVer. Bản 0.x là nháp: tăng minor có thể không tương thích.
- Agent v0 chấp nhận request cùng `major.minor` (`0.1.x`); khác thì trả `unsupported_contract_version`.
- Bên nhận bỏ qua trường không biết; thêm trường tùy chọn là thay đổi tương thích (tăng patch trong 0.x).
- Đổi tên, xóa trường, đổi kiểu hoặc đổi ý nghĩa giá trị enum: tăng minor (0.x) hoặc major (từ 1.0), thông báo cả nhóm trước khi merge.
- Từ v1.0.0: tuân thủ SemVer đầy đủ.

Khi sửa model: chạy `python scripts/dev/export_contract_schema.py`, cập nhật ví dụ và mục này; test `tests/contract/` báo lỗi nếu schema lệch model hoặc ví dụ không hợp lệ.

## 7. Handler mô phỏng (mock)

Khi chưa có rule engine và kho dữ liệu, Agent chạy `MockBaggageHandler`:

- Mọi request hợp lệ nhận `decision.status: manual_review_required`, `mock: true`, `warnings: ["mock_response"]`.
- Mock không đưa ra quy định hàng không nào.
- Request sai trả lỗi theo mục 5.

Ví dụ trong `examples/` minh họa **cấu trúc**; nội dung điều kiện và nguồn là giả, ghi rõ "minh họa".

## 8. Điểm cần nhóm chốt (TBD)

| Nội dung | Người chốt | Ghi chú |
| --- | --- | --- |
| Danh mục khóa `attributes` (ví dụ `capacity_wh`, `voltage_v`, `volume_ml`, `abv_percent`, `blade_length_cm`) | Nhân | Hiện cho phép khóa tự do |
| Danh mục `code` của `conditions` và `violations` | Nhân | Hiện là chuỗi tự do |
| Định dạng `source_id`, `locator` và metadata nguồn | Huy | Đồng bộ với source catalog |
| Kết quả chi tiết cho `detect_items` và `get_policy_sources` | Huy, Mạnh | v0 dùng lại `items` và `sources` |
| Dùng `type: final` cho lượt kết luận cuối | Cả nhóm | v0 luôn dùng `response` |
| HTTP API cho web app dùng lại payload này (route, version prefix) | Huệ, Mạnh | Dự kiến cùng request/response payload |
| Đầu vào ảnh | Huệ, Huy | Chưa có trong v0 |
