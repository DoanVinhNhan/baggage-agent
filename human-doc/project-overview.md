# Tổng quan dự án

## Mục tiêu

Dự án xây dựng một Agent hỗ trợ hành khách kiểm tra vật phẩm và hành lý trước chuyến bay. Agent không thay thế quyết định của hãng hàng không, cơ quan an ninh hoặc cơ quan nhà nước; nhiệm vụ của Agent là tổng hợp nguồn, xác định phạm vi áp dụng, hỏi thêm khi thiếu dữ liệu và đưa ra câu trả lời có căn cứ.

## Bốn chức năng cốt lõi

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
- Nhập liệu bằng văn bản tự do; ảnh và dữ liệu vé là hướng mở rộng cần thử nghiệm.
- Câu trả lời bằng tiếng Việt, có nguồn và trạng thái thiếu dữ liệu.
- Kết nối hạ tầng dùng chung theo mô hình Broker Pull.

## Trạng thái dự án

Đã hoàn thành ở mức kế hoạch:

- Xác định bốn nghiệp vụ chính.
- Mô tả schema nội bộ bằng ngôn ngữ tự nhiên.
- Mô tả nhóm đầu vào, kho tài liệu và mô hình hỏi tăng dần.
- Xác định các lớp kiến trúc nghiệp vụ và nhóm endpoint dự kiến.
- Thu thập tài liệu tích hợp Registry, Identity và Broker.

Chưa hoàn thành:

- Mã nguồn Agent, ứng dụng và worker Broker.
- Hợp đồng payload chính thức giữa các Agent.
- Kho tài liệu pháp lý và chính sách hãng có metadata đầy đủ.
- Rule engine, bộ chỉ mục, bộ đánh giá và bộ kiểm thử hồi quy.
- Đăng ký Agent Card, cấp secret, kết nối staging và nghiệm thu liên nhóm.

## Các thành phần chính

1. Lớp ứng dụng nhận văn bản, ảnh hoặc thông tin chuyến bay.
2. Lớp chuẩn hóa vật phẩm và bối cảnh hành trình.
3. Kho tài liệu, metadata, ontology và chỉ mục tìm kiếm.
4. Bộ truy xuất nguồn và áp dụng quy tắc.
5. LLM điều phối hội thoại và diễn giải kết quả.
6. Bộ kiểm tra kết luận, nguồn, hiệu lực và xung đột.
7. API ứng dụng và worker nhận/gửi message qua Broker.
8. Registry Companion hoặc lifecycle manager duy trì trạng thái ONLINE.
9. Identity client quản lý JWT và Broker client thực hiện send, receive, ACK.
10. Logging và trace không chứa secret hoặc dữ liệu định danh không cần thiết.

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

