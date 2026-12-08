# Phân công - Hue

## Mục tiêu

Tạo trải nghiệm để người dùng bắt đầu với ít thông tin, bổ sung dữ liệu theo hội thoại và hiểu rõ kết luận, điều kiện, nguồn cùng hành động cần làm.

## Việc có thể bắt đầu ngay

Các việc sau dùng mock data từ đặc tả, không cần chờ backend, corpus hoặc rule engine:

1. Vẽ luồng cho bốn chức năng cốt lõi và các trạng thái: đang xử lý, thiếu dữ liệu, có điều kiện, bị cấm, lỗi và cần kiểm tra thủ công.
2. Tạo wireframe nhập văn bản tự do, thêm ảnh, xác nhận danh sách vật và nhập thông tin hành lý.
3. Thiết kế component hiển thị kết luận, điều kiện, nguồn, confidence và câu hỏi tiếp theo.
4. Xây mock response cho các tình huống trong `agent-specification.md`.
5. Tạo prototype hoặc component độc lập với API bằng adapter mock.
6. Viết E2E test scenario và checklist accessibility.
7. Thiết kế cách hiển thị trạng thái message khi dùng Agent qua Broker hoặc API bất đồng bộ.

## Đầu ra chính

- User flow và wireframe.
- UI state model.
- Prototype hoặc ứng dụng khung dùng mock data.
- Client adapter interface cho API/Agent.
- Bộ E2E test cho bốn chức năng.
- Hướng dẫn sử dụng và mô tả lỗi cho người dùng.

## Tiêu chí nghiệm thu

- Người dùng bắt đầu được bằng một câu tự do.
- Không bắt nhập toàn bộ hành trình nếu chưa cần.
- Danh sách vật nhận từ ảnh luôn có bước xác nhận.
- Kết luận, điều kiện, nguồn và hành động được phân cấp rõ.
- Trạng thái chưa đủ thông tin không bị hiển thị như lỗi hệ thống.
- Giao diện có thể chạy với mock trước khi backend hoàn thành.
- E2E test bao phủ cả success, thiếu dữ liệu, error và retry.

## Điểm phối hợp

- Nhận câu hỏi quyết định và cách diễn giải từ Nhân.
- Nhận metadata nguồn và dữ liệu mẫu từ Huy.
- Thống nhất API, contract bất đồng bộ và error code với Mạnh.

