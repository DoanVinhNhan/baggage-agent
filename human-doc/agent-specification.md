# Đặc tả tư vấn và kiểm tra hành lý

## Chọn dịch vụ theo kết quả cần nhận

Baggage Agent trả lời câu hỏi về vật phẩm, kiện và quyền lợi vé bằng dữ kiện hành khách cung cấp cùng kho quy định. Baggage Assistant giúp chọn đồ cho chuyến đi. Hai lớp dùng chung một định danh `team_2_baggage`. Các nhóm gọi qua [hợp đồng v1](../contracts/v1/README.md).

| Câu hỏi | Capability | Cách xử lý |
| --- | --- | --- |
| “Thêm máy ảnh có vượt cân không? Pin rời để đâu? Đến nơi có cần khai báo?” | `baggage_agent` | Đối chiếu hạn mức, điều kiện vận chuyển và quy định tại điểm đến trong một lượt. Tách căn cứ và phần chưa rõ cho từng ý. |
| “Pin và máy ảnh để đâu? Có thể ký gửi cả vali không?” | `baggage_check` | Xét từng món và vị trí cất giữ. Nêu điều kiện riêng theo chặng, dẫn nguồn và hỏi đúng thông số còn thiếu. |
| “Vé ghi 7 kg, túi 6,2 kg. Thêm hộp quà 0,5 kg thì sao?” | `baggage_allowance` | Tính 6,7 kg, còn 0,3 kg theo số liệu khách nêu. Kiểm tra riêng số kiện, kích thước và hiệu lực quyền lợi nếu cần. |
| “Đi bộ ở Hà Nội ba ngày, mang gì cho gọn, mua gì về?” | `baggage_packing_advice` | Dùng lịch đã biết. Khi cần, hỏi về thời tiết, hoạt động, đặc sản hoặc thông báo mới. Đề xuất món cụ thể, cách xếp và phương án thay thế. |

Chọn `baggage_agent` nếu câu hỏi kết hợp nhiều nghiệp vụ, cần kiểm tra nhập cảnh hoặc chưa xác định rõ phạm vi. Hai chế độ chuyên biệt của cùng Baggage Agent thu hẹp cả hướng dẫn lẫn kho tra cứu. Ví dụ, giới hạn dung tích của một món vẫn thuộc `baggage_check`, còn giới hạn khối lượng theo hạng vé thuộc `baggage_allowance`. Khi câu hỏi vượt phạm vi đã chọn, trả lời phần thuộc phạm vi, nêu phần còn lại và gợi ý kiểm tra tổng hợp. Bên gọi có thể đổi mã ở lượt tiếp theo và giữ `conversation_id`.

Chọn `baggage_packing_advice` khi mục tiêu là chọn đồ theo lịch trình. Khi cần xác định điều kiện vận chuyển hoặc hạn mức, Baggage Assistant chuyển phần câu hỏi đó cho Baggage Agent kiểm tra. Tin tức, dự báo và gợi ý của nhóm khác chỉ dùng làm bối cảnh. Khi thiếu đối tác, tư vấn trên dữ kiện đã biết, nói rõ phần chưa xác minh và chỉ hỏi thêm nếu có thể thay đổi gợi ý.

## Bốn ý định kiểm tra hành lý

Baggage Agent phân biệt yêu cầu theo loại hành lý và phạm vi kiểm tra.

- `check_cabin_item`: kiểm tra một vật trong hành lý xách tay.
- `check_checked_item`: kiểm tra một vật trong hành lý ký gửi.
- `check_cabin_baggage`: kiểm tra toàn bộ hành lý xách tay.
- `check_checked_baggage`: kiểm tra toàn bộ hành lý ký gửi.

Nhiều ý định có thể cùng xuất hiện trong một lượt. Nếu khách muốn so sánh hai cách mang, trả lời cả hai. Khi vị trí cất giữ làm thay đổi kết luận và chưa được xác định, hỏi thêm.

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

Khi kiểm tra vận chuyển, trả lời theo những mục phù hợp với tình huống.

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

