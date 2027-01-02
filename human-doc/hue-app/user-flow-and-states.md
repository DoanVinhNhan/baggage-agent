# Luồng màn hình và UI State Model - Hue

Tài liệu mô tả luồng trải nghiệm cho 4 chức năng cốt lõi và các trạng thái giao diện của `apps/web` dựa trên `agent-specification.md`, `assignment.md` và `guide.md`.

## 1. Bốn chức năng cốt lõi trên cùng một giao diện hội thoại

Thay vì ép người dùng chọn biểu mẫu phức tạp ngay từ đầu, giao diện bắt đầu bằng **ô nhập tự do + nút đính kèm ảnh** và tùy chọn nhanh loại hành lý (`Chưa rõ` / `Xách tay` / `Ký gửi`):

1. **Kiểm tra 1 vật trong hành lý xách tay** (`check_cabin_item`)
2. **Kiểm tra 1 vật trong hành lý ký gửi** (`check_checked_item`)
3. **Kiểm tra toàn bộ hành lý xách tay** (`check_cabin_baggage`)
4. **Kiểm tra toàn bộ hành lý ký gửi** (`check_checked_baggage`)

## 2. Sơ đồ luồng màn hình tổng thể

```mermaid
flowchart TD
    A["Empty / Onboarding<br/>(Câu gợi ý + Ô nhập tự do + Đính kèm ảnh)"] --> B["Draft Input<br/>(Người dùng nhập chữ hoặc chọn ảnh)"]
    B --> C["Processing / Detecting<br/>(Khóa nút gửi, giữ idempotency_key)"]
    C -->|Lỗi mạng / Timeout| D["Integration Unavailable<br/>(Giữ nguyên input + Nút Thử lại)"]
    D -->|Bấm Thử lại| C
    C -->|Ảnh hoặc tách nhiều vật| E["Need Confirmation<br/>(Danh sách vật dự đoán để tích/sửa)"]
    E -->|Xác nhận danh sách| C
    C -->|Thiếu dữ liệu quyết định| F["Need More Information<br/>(Hiển thị next_question như lượt chat)"]
    F -->|Người dùng trả lời tiếp| C
    C -->|Đủ dữ liệu| G{"Kết luận cuối"}
    G -->|allowed| H["Allowed (Được phép)"]
    G -->|conditional| I["Conditional (Có điều kiện)"]
    G -->|prohibited| J["Prohibited (Không được phép)"]
    G -->|airline_approval_required| K["Airline Approval Required"]
    G -->|manual_review| L["Manual Review (Cảnh báo nguồn)"]
```

## 3. Ánh xạ 12 UI States tối thiểu

| STT | UI State                            | Điều kiện kích hoạt                         | Hành vi giao diện                                                                                                                                                                     |
| --- | ----------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | `Empty / Onboarding`              | Mới mở phiên, chưa có tin nhắn             | Hiện 4 ví dụ gợi ý (1 vật xách tay, 1 vật ký gửi, toàn bộ xách tay, toàn bộ ký gửi) để bấm thử nhanh.                                                              |
| 2   | `Draft Input`                     | Đang gõ text hoặc đã chọn ảnh chưa gửi  | Nút gửi bật khi có text hoặc ảnh; phím `Enter` gửi (nếu không giữ `Shift`).                                                                                              |
| 3   | `Detecting / Normalizing`         | Đang gửi ảnh hoặc câu dài nhiều vật      | Hiện trạng thái đang nhận dạng vật phẩm, khóa nút gửi chống gửi lặp.                                                                                                      |
| 4   | `Need Confirmation`               | Response có `status === "needs_confirmation"` | Hiện bảng/thẻ danh sách vật dự đoán kèm cảnh báo không khẳng định 100%, cho phép tích chọn, sửa tên/số lượng/dung tích trước khi bấm "Xác nhận kiểm tra". |
| 5   | `Need More Information`           | `status === "insufficient_info"`               | Hiện `next_question` và `next_question_reason` như một lượt hội thoại bình thường (không dùng banner lỗi màu đỏ).                                                  |
| 6   | `Processing`                      | Đang chờ API/MockAdapter phản hồi            | Hiện skeleton/spinner nhẹ kèm `trace_id` đang xử lý nếu cần debug.                                                                                                            |
| 7   | `Allowed`                         | `status === "allowed"`                         | Card kết luận màu xanh, nhãn nổi bật `Hành lý xách tay` / `Hành lý ký gửi`, kèm nguồn tham khảo.                                                                    |
| 8   | `Conditional`                     | `status === "conditional"`                     | Card kết luận màu vàng/hổ phách, tách riêng danh sách `Điều kiện` và `Hành động đề xuất` dạng bullet ngắn.                                                     |
| 9   | `Prohibited`                      | `status === "prohibited"`                      | Card kết luận màu đỏ, nêu rõ điểm vi phạm (`violations`) và gợi ý phương án thay thế (`recommended_actions`).                                                      |
| 10  | `Airline Approval Required`       | `status === "airline_approval_required"`       | Card màu cam/tím, nhấn mạnh cần liên hệ hãng khai thác trước chuyến bay.                                                                                                    |
| 11  | `Manual Review`                   | `status === "manual_review"`                   | Card cảnh báo xung đột/hết hiệu lực nguồn (`conflict_warning`), giữ nguyên các nguồn mâu thuẫn để người dùng đối chiếu.                                         |
| 12  | `Integration Unavailable & Retry` | Mất mạng, timeout, HTTP 5xx                    | Hiện thông báo lỗi thân thiện, giữ nguyên dữ liệu người dùng vừa nhập và cung cấp nút `Thử lại (Retry)` dùng lại `idempotency_key`.                           |
