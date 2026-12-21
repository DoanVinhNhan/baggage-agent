# Phân công - Nhan

## Mục tiêu

Triển khai các mô hình dữ liệu, quy tắc quyết định và kiểm thử nghiệp vụ trong lớp domain. Xem [mô hình nghiệp vụ](domain-models.md) để sử dụng các kiểu dữ liệu nội bộ và mẫu kiểm thử.

## Việc có thể bắt đầu ngay

Các việc sau dùng trực tiếp tài liệu hiện có và không cần chờ code, data pipeline hoặc giao diện:

1. Lập danh mục vật phẩm ban đầu theo nhóm: pin, chất lỏng, bình xịt, đồ uống có cồn, vật sắc nhọn, thuốc, thiết bị y tế, thực phẩm, dụng cụ thể thao và hành lý đặc biệt.
2. Với từng nhóm, liệt kê thuộc tính có thể làm thay đổi kết luận; chưa có nguồn thì ghi `source_required`, không tự đặt ngưỡng.
3. Viết ít nhất 30 tình huống nghiệp vụ gồm trường hợp phổ biến, thiếu dữ liệu, có điều kiện, bị cấm và nguồn xung đột.
4. Định nghĩa bảng trạng thái quyết định và câu hỏi bổ sung tương ứng.
5. Rà soát bốn chức năng cốt lõi để phát hiện điểm mơ hồ hoặc trường hợp biên.

## Đầu ra chính

- Danh mục vật phẩm và thuộc tính quyết định phiên bản đầu.
- Mẫu rule nghiệp vụ độc lập với ngôn ngữ lập trình.
- Ma trận nguồn và thứ tự ưu tiên.
- Bộ tình huống nghiệp vụ có expected outcome.
- Danh sách vấn đề cần xác minh bằng văn bản gốc hoặc chuyên gia.

## Tiêu chí nghiệm thu

- Mỗi tình huống nêu rõ loại hành lý, dữ liệu đầu vào, dữ liệu còn thiếu và kết luận mong đợi.
- Không trộn quy định xách tay và ký gửi.
- Mọi ngưỡng hoặc điều kiện cụ thể có nguồn hoặc được đánh dấu chờ nguồn.
- Có tình huống nội địa, quốc tế, quá cảnh và chuyến bay liên danh.
- Huy có thể đối chiếu truy vấn với bộ truy xuất, Mạnh có thể ánh xạ kết quả sang hợp đồng tích hợp và Huệ có thể dùng dữ liệu mẫu để kiểm tra giao diện.

## Điểm phối hợp

- Thống nhất ontology và metadata với Huy.
- Thống nhất biểu diễn rule và decision status với Mạnh.
- Thống nhất câu hỏi bổ sung và cách trình bày kết quả với Huệ.

