# Tổng quan dự án

## Từ chọn đồ đến kiểm tra cách mang

Một hành khách sắp đi bộ nhiều ở Hà Nội có thể hỏi nên mang gì, sau đó hỏi liệu chiếc ô vừa được gợi ý có thể để trong ba lô xách tay. Hai câu hỏi cần hai loại thông tin khác nhau.

| Lớp | Trách nhiệm | Dữ liệu sử dụng |
| --- | --- | --- |
| Baggage Assistant | Gợi ý đồ, quà và cách sắp xếp theo chuyến đi. Giữ mạch khi khách đổi ý hoặc hỏi tiếp. | Lịch trình của hành khách, thông tin từ đối tác và kết quả kiểm tra của Baggage Agent |
| Baggage Agent | Kiểm tra vật, kiện, cách đóng gói và hạn mức. Phân biệt điều kiện của từng chặng. | Vé, thông số vật phẩm, phép tính và kho quy định. Có thể chạy độc lập khi không có đối tác |

[Bốn dịch vụ](agent-specification.md) dùng chung ID `team_2_baggage`. Baggage Agent kiểm tra tổng hợp qua `baggage_agent`. Cũng có thể giới hạn lượt kiểm tra ở vật phẩm qua `baggage_check` hoặc hạn mức vé qua `baggage_allowance`. Baggage Assistant xử lý `baggage_packing_advice`. Chẳng hạn, khi nhóm du lịch gửi lịch trình, Assistant có thể hỏi nhóm thời tiết về mưa rồi nhờ Baggage Agent kiểm tra cách mang ô. Quyết định cuối tại sân bay thuộc về hãng và cơ quan có thẩm quyền.

## Bốn chức năng kiểm tra của Baggage Agent

| Chức năng | Kết quả mong muốn |
| --- | --- |
| Kiểm tra một vật trong hành lý xách tay | Được phép, không được phép, có điều kiện, cần hãng chấp thuận hoặc chưa đủ thông tin |
| Kiểm tra một vật trong hành lý ký gửi | Kết luận riêng cho khoang hàng, kèm điều kiện đóng gói và bảo vệ |
| Kiểm tra toàn bộ hành lý xách tay | Đánh giá vật phẩm, số kiện, khối lượng, kích thước và quyền lợi vé |
| Kiểm tra toàn bộ hành lý ký gửi | Đánh giá vật phẩm, số kiện, khối lượng, kích thước, đóng gói và quyền lợi vé |

## Phạm vi phiên bản đầu

- Hành trình nội địa và quốc tế có liên quan đến Việt Nam.
- Quy định pháp luật Việt Nam, hướng dẫn an ninh và vận chuyển hàng nguy hiểm có liên quan.
- Chính sách của Vietnam Airlines và Vietjet Air.
- Dịch vụ liên nhóm nhận văn bản tự do. CLI chuyên môn hỗ trợ thêm ảnh.
- Câu trả lời bằng tiếng Việt, có nguồn và trạng thái thiếu dữ liệu.
- Kết nối hạ tầng dùng chung theo mô hình Broker Pull.

## Phạm vi tích hợp

[Hợp đồng v1](../contracts/v1/README.md) và [Agent Card](../ops/registry/agent-card.md) mô tả dịch vụ nhóm 2 cung cấp. Các công cụ thời tiết, du lịch, ẩm thực và tin tức là dịch vụ nhóm 2 sử dụng. Có thể thử luồng với đối tác mô phỏng trước khi nghiệm thu trên Registry, Identity và Broker thật.

## Nguyên tắc ra quyết định

- Phân biệt rõ vật được vận chuyển trên tàu bay với vật được phép nhập cảnh.
- Phân biệt chính sách của hãng bán vé với hãng thực tế khai thác.
- Không suy diễn thuộc tính vật phẩm không xuất hiện trong đầu vào.
- Chỉ hỏi thêm thông tin có khả năng thay đổi kết luận.
- Khi nguồn xung đột hoặc hết hiệu lực, không đưa ra kết luận chắc chắn.
- Mỗi kết luận cần truy ngược được về nguồn, phiên bản và phạm vi áp dụng.

## Mốc triển khai đề xuất

| Mốc | Kết quả |
| --- | --- |
| M1 - Nền tảng | Chốt đặc tả, capability, contract và cấu trúc dữ liệu |
| M2 - Dữ liệu và nghiệp vụ | Có corpus mẫu, metadata, ontology, rule mẫu và test case |
| M3 - Agent chạy local | Bốn chức năng hoạt động qua API local và có trích dẫn |
| M4 - Tích hợp hạ tầng | Agent ONLINE, lấy JWT, send/receive/ACK qua Broker |
| M5 - Ứng dụng và nghiệm thu | Giao diện sử dụng được, có E2E test và báo cáo đánh giá |

