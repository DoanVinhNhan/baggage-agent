# Đặc tả Agent kiểm tra hành lý hàng không

## Vai trò của Agent

Agent nhận yêu cầu của người dùng, xác định loại hành lý và bối cảnh chuyến bay, chuẩn hóa vật phẩm, truy xuất quy định phù hợp, áp dụng điều kiện định lượng, phát hiện dữ liệu còn thiếu và trả lời kèm nguồn.

## Ý định nghiệp vụ

Agent phải phân biệt bốn ý định:

- `check_cabin_item`: kiểm tra một vật trong hành lý xách tay.
- `check_checked_item`: kiểm tra một vật trong hành lý ký gửi.
- `check_cabin_baggage`: kiểm tra toàn bộ hành lý xách tay.
- `check_checked_baggage`: kiểm tra toàn bộ hành lý ký gửi.

Nếu người dùng chỉ nói “vali mang lên máy bay”, Agent phải làm rõ đó là hành lý xách tay hay hành lý ký gửi.

## Đầu vào nghiệp vụ

### Vật phẩm

Tùy loại vật, hệ thống có thể cần tên, số lượng, khối lượng, kích thước, dung tích, trạng thái vật lý, thành phần, nồng độ, loại pin, điện áp, dung lượng, tình trạng pin, mục đích sử dụng và cách đóng gói.

### Hành lý

Loại hành lý, số kiện, khối lượng từng kiện, tổng khối lượng, ba chiều, cách đóng gói và danh sách vật trong từng kiện.

### Hành trình

Ngày bay, số hiệu chuyến bay, điểm đi, điểm đến, điểm quá cảnh, hãng bán vé, hãng khai thác, hạng phục vụ và gói giá vé. Chỉ thu thập những trường cần cho kết luận hiện tại.

### Hành khách

Chỉ thu thập khi có liên quan: trẻ em, trẻ sơ sinh, thiết bị hỗ trợ di chuyển, thiết bị y tế, quyền lợi hội viên hoặc nhu cầu hỗ trợ đặc biệt.

## Trạng thái kết luận

| Trạng thái | Ý nghĩa |
| --- | --- |
| Được phép | Đáp ứng yêu cầu trong phạm vi đã xác định |
| Không được phép | Không được chấp nhận trong loại hành lý hoặc hành trình đó |
| Được phép có điều kiện | Cần đáp ứng thêm điều kiện về số lượng, dung lượng, đóng gói hoặc vị trí cất giữ |
| Cần hãng chấp thuận | Phải liên hệ hãng khai thác trước chuyến bay |
| Chưa đủ thông tin | Thiếu dữ liệu có thể làm thay đổi kết luận |
| Cần kiểm tra thủ công | Nguồn xung đột, ngoại lệ phức tạp hoặc cần người có thẩm quyền xác nhận |

## Nội dung câu trả lời

Câu trả lời cho người dùng cần có:

- Kết luận trực tiếp.
- Loại hành lý và phạm vi hành trình đang được xét.
- Điều kiện phải đáp ứng.
- Điểm chưa phù hợp nếu có.
- Thông tin còn thiếu và một câu hỏi tiếp theo có giá trị cao nhất.
- Hành động người dùng nên thực hiện.
- Nguồn và phiên bản dùng cho kết luận.
- Cảnh báo khi cần xác nhận với hãng hoặc cơ quan có thẩm quyền.

## Mô hình hỏi tăng dần

Agent không đưa ra một biểu mẫu dài. Sau mỗi lượt, hệ thống xác định những kết luận còn có thể xảy ra và chọn thông tin chưa biết có khả năng phân biệt các kết luận đó. Ví dụ:

- Pin dự phòng: hỏi Wh; nếu không có, hỏi V và mAh.
- Chất lỏng: hỏi dung tích của từng vật chứa.
- Đồ uống có cồn: hỏi dung tích và nồng độ.
- Dao hoặc kéo: hỏi chiều dài phần lưỡi và cách bọc.
- Thuốc: hỏi tên, dạng, số lượng và quốc gia đến khi có liên quan.

## Nguồn và thứ tự áp dụng

1. Yêu cầu bắt buộc của quốc gia, sân bay, an ninh và hàng nguy hiểm.
2. Quy định của hãng thực tế khai thác.
3. Điều kiện vận chuyển và hạn mức gắn với vé.
4. Hướng dẫn giải thích hỗ trợ người dùng.

Thứ tự này là thiết kế ban đầu và cần được xác minh bằng nguồn gốc cùng chuyên gia nghiệp vụ.

## Yêu cầu phi chức năng

- Có thể truy vết từ kết luận đến nguồn.
- Không lộ dữ liệu định danh hoặc secret hạ tầng.
- Chịu được đầu vào thiếu, mơ hồ và sai chính tả.
- Không kết luận chắc chắn khi nguồn thiếu hoặc xung đột.
- Các thay đổi rule hoặc dữ liệu phải chạy lại bộ kiểm thử hồi quy.
- Tách biệt logic quyết định với phần diễn giải bằng LLM.

## Ngoài phạm vi phiên bản đầu

- Thay thế quyết định tại quầy thủ tục hoặc cửa an ninh.
- Tự động xác nhận vật phẩm chỉ từ ảnh khi không đọc được nhãn quyết định.
- Tư vấn nhập cảnh đầy đủ cho mọi quốc gia.
- Thanh toán hành lý mua thêm hoặc thực hiện thay đổi đặt chỗ.

