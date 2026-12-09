# Quy ước kỹ thuật

## Tên và phiên bản

- Tên file và thư mục: tiếng Anh, chữ thường, dùng dấu gạch ngang.
- Python module hoặc identifier: `snake_case`.
- Version ứng dụng và contract: Semantic Versioning.
- Thay đổi contract không tương thích phải tăng major version.

## Capability đề xuất

Danh sách capability ban đầu để đăng ký ở Registry:

```text
baggage_check_cabin_item
baggage_check_checked_item
baggage_check_cabin
baggage_check_checked
baggage_detect_items
baggage_policy_sources
```

Danh sách cần được chốt trước khi đăng ký Agent Card. Sau khi các nhóm khác phụ thuộc vào capability, không đổi tên tùy ý.

## Loại message nghiệp vụ

Broker chỉ chấp nhận `type` là `request`, `response` hoặc `final`; không có type `error`.

- `request`: yêu cầu xử lý mới.
- `response`: kết quả tương ứng với request, kể cả lỗi nghiệp vụ. Lỗi dùng `payload.status: "error"` kèm `payload.error.code` (xem `contracts/v0/README.md`).
- `final`: chưa dùng trong contract v0.
- ACK là thao tác hạ tầng của Broker, không phải message nghiệp vụ.

## Correlation và trace

Mỗi request cần có:

- `message_id` duy nhất.
- `conversation_id` để nối các lượt hỏi tăng dần.
- `reply_to` trong response hoặc error.
- `trace_id` hoặc `X-Trace-Id` để dò xuyên Agent và Broker.
- Timestamp UTC theo ISO 8601.

## Operation nghiệp vụ

Operation v1 dự kiến:

```text
check_cabin_item
check_checked_item
check_cabin_baggage
check_checked_baggage
detect_items
get_policy_sources
```

Contract v0 (bản nháp `0.1.0`) đã công bố tại `contracts/v0/`, gồm schema, ví dụ hợp lệ, ví dụ lỗi và quy tắc tương thích. Contract v1 được chốt sau khi nhóm review các điểm TBD trong `contracts/v0/README.md`.

## Dữ liệu đầu vào

- Luôn giữ `raw_text` hoặc dữ liệu gốc để kiểm toán.
- Thuộc tính suy ra phải có nguồn, phương pháp và độ tin cậy.
- Không biến giá trị chưa biết thành giá trị mặc định có thể làm thay đổi kết luận.
- Đơn vị phải được chuẩn hóa nhưng vẫn giữ giá trị gốc.
- Mỗi vật phẩm có định danh ổn định trong một conversation.

## Kết quả nghiệp vụ

Kết quả cần thể hiện:

- Trạng thái quyết định.
- Loại hành lý và phạm vi hành trình.
- Điều kiện, vi phạm và dữ liệu còn thiếu.
- Câu hỏi tiếp theo nếu cần.
- Nguồn và phiên bản.
- Confidence và cờ yêu cầu kiểm tra thủ công khi phù hợp.

## HTTP và API

- Health endpoint không yêu cầu JWT nhưng không được lộ secret hoặc thông tin nhạy cảm.
- Endpoint nội bộ phải có timeout và lỗi có cấu trúc.
- Không retry vô hạn.
- Request tạo side effect cần idempotency key hoặc cơ chế tương đương.
- Không redirect request chứa Authorization sang host khác.

## Logging

- Log có cấu trúc, ưu tiên JSON khi triển khai.
- Bắt buộc có `trace_id`, module, action, status và duration.
- Redact secret, token và dữ liệu định danh.
- Không ghi toàn bộ ảnh hoặc payload người dùng vào log mặc định.

## Git

- Nhánh tính năng: `feature/<short-name>`.
- Nhánh sửa lỗi: `fix/<short-name>`.
- Commit nhỏ, mô tả một thay đổi logic.
- PR phải nêu phạm vi, cách kiểm thử, ảnh hưởng contract/data và tài liệu đã cập nhật.

