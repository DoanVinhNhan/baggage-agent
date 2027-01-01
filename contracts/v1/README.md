# Dịch vụ hành lý qua Broker · 1.0.0

Nhóm gọi tìm `team_2_baggage` trên Registry theo nhu cầu và gửi một `request` qua Broker Pull. Chọn dịch vụ theo câu hỏi chính. Một lượt có thể gồm nhiều món, nhiều chặng hoặc cả xách tay lẫn ký gửi.

| Khi cần | Capability | Ví dụ |
| --- | --- | --- |
| Kiểm tra tổng hợp, kết hợp nhiều nghiệp vụ hoặc cần quy định theo điểm đến | `baggage_agent` | [Còn dư bao nhiêu cân và pin máy ảnh để đâu?](examples/request-agent.json) |
| Kiểm tra vật phẩm, cách mang, điều kiện đóng gói | `baggage_check` | [Pin và máy ảnh nên để ở đâu?](examples/request-check.json) |
| Tính phần còn lại hoặc đối chiếu số kiện, cân nặng và kích thước theo vé | `baggage_allowance` | [Mang thêm hộp quà thì còn bao nhiêu cân?](examples/request-allowance.json) |
| Chọn đồ hoặc quà theo chuyến đi | `baggage_packing_advice` | [Đi bộ ở Hà Nội, nên mang gì nếu trời mưa?](examples/request-packing.json) |

Ba mã đầu gọi cùng Baggage Agent, không tìm đối tác. Dùng `baggage_agent` để giải quyết nhiều yêu cầu trong một lượt. Hai mã chuyên biệt chỉ tra phần kho tương ứng và không tự mở rộng phạm vi. Chỉ `baggage_packing_advice` dùng Baggage Assistant để hỏi các dịch vụ khác khi cần.

## Gửi và hỏi tiếp

[Schema yêu cầu](request.schema.json) và [schema phản hồi](response.schema.json) chỉ áp dụng cho `payload`. [Ví dụ](examples/) chứa cả envelope. Phần vận chuyển dùng [quy ước Broker](../../human-doc/integration-guide.md), với `X-Trace-Id` khi gửi và `trace_id` khi nhận.

- Gửi `contract_version` bằng `1.0.0`, `capability` và `question` bằng văn bản. `context` tùy chọn chứa dữ kiện liên quan do bên hỏi cung cấp, tối đa 4.000 ký tự. Câu hỏi sau khi ghép ngữ cảnh và nhãn mô tả dài tối đa 12.000 ký tự. Không cần tách vật phẩm trước. Không gửi ảnh hoặc thông tin định danh trong payload này.
- Mỗi tin có `message_id` riêng. Giữ `conversation_id` qua các lượt, kể cả khi chuyển dịch vụ. Bên nhận tách phiên theo cặp bên gửi đã xác thực và `conversation_id`. Lượt đầu bỏ `reply_to`. Lượt tiếp trỏ tới phản hồi gần nhất. Phản hồi giữ mã hội thoại, trace và trỏ tới yêu cầu vừa nhận.
- `via` là danh sách Agent đã chuyển yêu cầu, theo thứ tự. Có thể bỏ ở lượt đầu. Hệ thống tính cả bên gửi và nhóm 2, tối đa bốn Agent trên đường gọi. Khi đã đủ bốn, Assistant vẫn tư vấn tại chỗ. Nếu đường gọi lặp, trả `routing_loop`. Mỗi yêu cầu mới có đường gọi riêng.
- Khi cần đối tác, Assistant chuyển câu hỏi con qua `Partners` và dùng phiên riêng cho từng Agent. Giữ trace, loại bên gửi, chính mình và các ID đã có trong đường gọi. Mã dịch vụ và payload gửi đi cần tuân theo hợp đồng của bên nhận.

## Đọc kết quả

| `status` | Bên gọi xử lý thế nào? |
| --- | --- |
| `ok` | Đọc `answer`, kể cả điều kiện và giới hạn phạm vi. Trạng thái này xác nhận xử lý xong. Việc có được mang món đồ hay không nằm ở nội dung kết luận. |
| `needs_information` | Hiển thị thông tin đã có và hỏi `next_question` một lần. Xem [phản hồi](examples/response-clarification.json) và [lượt bổ sung](examples/request-followup.json). |
| `insufficient_information` | Nêu rõ phần còn thiếu căn cứ. Không tự chuyển thành kết luận cho phép hoặc cấm. |
| `error` | Đọc `error.code` và `error.retryable`. [Ví dụ sai mã dịch vụ](examples/response-error.json). |

`sources` chỉ liệt kê căn cứ chuyên môn. Giữ nhãn, vị trí, phiên bản, URL và cờ `advisory` khi trình bày. `contributors` ghi Agent và dịch vụ đã cung cấp thông tin trong lượt, chẳng hạn dự báo. Dữ kiện này không xác nhận quy định hàng không. `mock=true` đánh dấu phản hồi mô phỏng hoặc sử dụng dữ liệu đối tác mô phỏng. [Phép tính theo số liệu người hỏi](examples/response-allowance.json) có thể không cần nguồn ngoài.

Lỗi `invalid_payload`, `unsupported_capability`, `unsupported_contract_version`, `invalid_conversation` và `routing_loop` cần sửa yêu cầu. Với `service_unavailable`, thử lại có giới hạn. Lỗi nghiệp vụ đi trong `response`. Worker quản lý gửi lặp, thời hạn chờ và ACK.

## Chuyển từ bản nháp 0.1.0

| Mã cũ | Cách chuyển |
| --- | --- |
| `baggage_check_cabin_item`, `baggage_check_checked_item` | Dùng `baggage_check`, giữ tên món, thông số và vị trí muốn mang trong câu hỏi. |
| `baggage_check_cabin`, `baggage_check_checked` | Chọn `baggage_agent` khi cần cả hai. Chọn `baggage_allowance` nếu chỉ cần hạn mức. Chọn `baggage_check` khi kiểm tra các món trong kiện. |
| `baggage_detect_items` | Nhận diện là bước nội bộ. Gửi nguyên câu hỏi bằng văn bản. |
| `baggage_policy_sources` | Đọc `sources` kèm kết quả. |

Tư vấn soạn đồ là nghiệp vụ mới. V1 từ chối phiên bản cũ và trường `operation` để tránh hiểu sai dữ kiện. Nhóm tích hợp cần nâng phiên bản trước khi chuyển lưu lượng.
