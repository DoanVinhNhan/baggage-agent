# Phân công - Huy

## Mục tiêu

Xây nền dữ liệu có phiên bản và có thể truy vết để Agent tìm đúng quy định, đúng phạm vi và đúng thời gian hiệu lực.

## Việc có thể bắt đầu ngay

Các việc sau không cần chờ danh mục nghiệp vụ hoàn chỉnh hoặc code Agent:

1. Thiết kế metadata schema cho tài liệu dựa trên `source-catalog.md` và bản kế hoạch hiện có.
2. Tạo inventory cho năm PDF trong `human-doc/`, gồm tên, loại, cơ quan/nhóm ban hành, ngày, phiên bản, checksum và quyền sử dụng.
3. Xây pipeline mẫu: raw PDF -> text theo trang -> chunk -> metadata -> dữ liệu processed.
4. Đề xuất cấu trúc ontology phiên bản đầu và cơ chế alias tiếng Việt có dấu/không dấu.
5. Tạo bộ đánh giá retrieval nhỏ từ các câu hỏi trong bản đặc tả, chưa cần rule engine.
6. Xây kiểm tra tự động cho metadata thiếu, tài liệu trùng và chunk mất liên kết nguồn.

## Đầu ra chính

- Data catalog và metadata schema.
- Quy ước thư mục raw, processed, indexes và eval.
- Pipeline ingestion có thể chạy lặp lại.
- Ontology và từ điển alias phiên bản đầu.
- Bộ query-ground-truth để đánh giá retrieval.
- Báo cáo chất lượng dữ liệu và danh sách nguồn còn thiếu.

## Tiêu chí nghiệm thu

- Mỗi chunk truy ngược được về file, trang, nguồn, phiên bản và hiệu lực.
- Không sửa trực tiếp dữ liệu raw.
- Chạy pipeline lại tạo kết quả xác định hoặc giải thích được khác biệt.
- Metadata phân biệt pháp luật, hãng, sân bay, quốc gia và tài liệu kỹ thuật.
- Bộ đánh giá có cả xách tay, ký gửi, hãng, hành trình và nguồn xung đột.

## Điểm phối hợp

- Nhận danh mục vật phẩm và thuộc tính từ Nhân khi có; pipeline không phụ thuộc vào việc đó để khởi động.
- Thống nhất interface retrieval với Mạnh.
- Cung cấp dữ liệu mẫu và trạng thái nguồn cho Huệ hiển thị.

