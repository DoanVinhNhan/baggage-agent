# Hướng dẫn thực hiện - Huy

## Tài liệu cần đọc

1. `../project-overview.md`
2. `../agent-specification.md`
3. `../source-catalog.md`
4. `../testing-and-acceptance.md`
5. `../baggage-agent-plan.pdf`

## Metadata tối thiểu

- Source ID.
- Tên tài liệu.
- Cơ quan hoặc tổ chức ban hành.
- Loại tài liệu.
- Phạm vi quốc gia, sân bay, hãng và loại hành lý.
- Ngày thu thập, ngày hiệu lực, ngày hết hiệu lực.
- Phiên bản.
- Ngôn ngữ.
- URL hoặc vị trí file gốc.
- Checksum.
- Quyền sử dụng.
- Trạng thái xác minh.
- Page và section locator cho từng chunk.

## Quy tắc pipeline

- Raw là bất biến.
- Processed phải ghi pipeline version.
- Chunk không được mất tiêu đề, bảng, ghi chú hoặc locator.
- Bản dịch không thay thế bản gốc; phải liên kết hai bản.
- Tài liệu hết hiệu lực vẫn được lưu nhưng không được ưu tiên truy xuất cho ngày bay mới.
- Không đưa secret hoặc dữ liệu hành khách vào corpus.

## Đánh giá retrieval

Mỗi query cần ground truth gồm nguồn đúng, phạm vi và lý do. Đo ít nhất recall nguồn đúng và tỷ lệ chunk có locator hợp lệ. Tách kết quả theo nhóm vật phẩm và loại hành lý để phát hiện nhầm xách tay/ký gửi.

