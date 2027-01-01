# Quy ước kỹ thuật

## Tên và phiên bản

- Tên file và thư mục: tiếng Anh, chữ thường, dùng dấu gạch ngang.
- Python module hoặc identifier: `snake_case`.
- Version ứng dụng và contract: Semantic Versioning.
- Thay đổi contract không tương thích phải tăng major version.

## Dịch vụ trên Registry

[Agent Card](../ops/registry/agent-card.md) của `team_2_baggage` công bố bốn mã theo [contract 1.0.0](../contracts/v1/README.md).

| Mã | Phạm vi |
| --- | --- |
| `baggage_agent` | Kiểm tra tổng hợp theo hành trình, gồm cả vật phẩm, hạn mức và nhập cảnh |
| `baggage_check` | Điều kiện vận chuyển cho từng vật hoặc cả kiện |
| `baggage_allowance` | Quyền lợi theo vé, số kiện, khối lượng và kích thước |
| `baggage_packing_advice` | Chọn đồ, quà và cách sắp xếp theo chuyến đi, có thể hỏi đối tác |

Chọn một `capability` cho mỗi câu hỏi. Loại hành lý, số vật và cách đóng gói là dữ kiện trong câu. Bốn ý định kiểm tra vẫn được dùng bên trong ứng dụng. Nhận diện vật phẩm và liên kết nguồn là các bước dùng chung.

## Tin nhắn và hội thoại

| Nội dung | Quy ước |
| --- | --- |
| Yêu cầu | `type=request` với `contract_version`, `capability` và `question` trong payload |
| Trả lời | `type=response` cho cả kết quả lẫn lỗi. Lỗi dùng `status=error`. V1 chưa gửi `final` |
| Hội thoại | Tách phiên theo bên gửi và `conversation_id`. Giữ cùng phiên khi hỏi tiếp hoặc chuyển dịch vụ |
| Liên kết | Mỗi tin có `message_id` riêng và thời gian UTC. `reply_to` trỏ về tin đang được trả lời |
| Truy vết | Giữ trace của lượt qua `X-Trace-Id` và `trace_id`. Gửi `via` khi chuyển tiếp câu hỏi con |
| ACK | Worker xác nhận xử lý ở tầng Broker sau khi hoàn tất |

## Dữ liệu đầu vào

- Giữ dữ kiện gốc cần thiết trong phiên, che định danh trước khi gửi câu hỏi con.
- Thuộc tính suy ra phải có nguồn, phương pháp và độ tin cậy.
- Không biến giá trị chưa biết thành giá trị mặc định có thể làm thay đổi kết luận.
- Đơn vị phải được chuẩn hóa nhưng vẫn giữ giá trị gốc.
- Mỗi vật phẩm có định danh ổn định trong một conversation.

## Kết quả nghiệp vụ

Khi đánh giá vận chuyển, nội dung chuyên môn cần thể hiện các phần phù hợp với câu hỏi.

- Trạng thái quyết định.
- Loại hành lý và phạm vi hành trình.
- Điều kiện, vi phạm và dữ liệu còn thiếu.
- Câu hỏi tiếp theo nếu cần.
- Nguồn và phiên bản.
- Phần cần kiểm tra thủ công khi nguồn chưa đủ hoặc xung đột.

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

