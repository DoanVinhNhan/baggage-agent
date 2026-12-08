# Hướng dẫn thực hiện - Hue

## Tài liệu cần đọc

1. `../project-overview.md`
2. `../agent-specification.md`
3. `../system-architecture.md`
4. `../testing-and-acceptance.md`
5. `../baggage-agent-plan.pdf`

## Nguyên tắc trải nghiệm

- Progressive disclosure: hỏi ít nhất có thể ở mỗi lượt.
- Không dùng danh mục bắt buộc làm điểm bắt đầu; người dùng nhập tự do trước.
- Gợi ý danh mục nhưng cần người dùng xác nhận khi mơ hồ.
- Không khẳng định ảnh nhận dạng đúng tuyệt đối.
- Luôn cho biết kết luận áp dụng cho xách tay hay ký gửi.
- Điều kiện và hành động phải dễ quét hơn phần giải thích dài.
- Nguồn phải có tên và trạng thái đủ để người dùng nhận biết.

## UI states tối thiểu

- Empty và onboarding.
- Draft input.
- Detecting hoặc normalizing.
- Need confirmation.
- Need more information.
- Processing.
- Allowed.
- Conditional.
- Prohibited.
- Airline approval required.
- Manual review.
- Integration unavailable và retry.

## Làm việc không cần backend

Dùng adapter mock để trả các state trên. Giữ model của UI độc lập với response transport để sau này có thể nhận kết quả từ REST hoặc message Broker mà không viết lại toàn bộ component.

## Kiểm thử

Kiểm tra desktop và mobile, điều hướng bàn phím, nhãn form, lỗi nhập liệu, ảnh không đọc được, timeout, gửi lặp và khôi phục hội thoại.

