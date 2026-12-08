# Danh mục tài liệu nguồn

## Tài liệu nghiệp vụ

| File | Nội dung | Cách dùng |
| --- | --- | --- |
| `baggage-agent-plan.pdf` | Kế hoạch chức năng, schema, dữ liệu, kho tài liệu và kiến trúc Agent | Tài liệu nền để chốt nghiệp vụ và phân rã module |

## Tài liệu tích hợp

| File | Phiên bản hoặc ngày | Nội dung | Mức ưu tiên |
| --- | --- | --- | --- |
| `agent-team-auth-guide.pdf` | 2026-12-01 | Hướng dẫn nhóm Agent đăng ký, lấy JWT và gọi Broker | Cao nhất cho code Agent |
| `infra-auth-guide.pdf` | 2026-12-01 | Hợp đồng Identity, JWT validation, Broker Auth và observability | Cao cho contract và test bảo mật |
| `agent-registry-guide.pdf` | v1.7 | Agent Card, ownership, Companion, discovery, Identity và Broker | Cao cho lifecycle Registry |
| `broker-guide.pdf` | 2026-11-23 | Broker Pull, agent mẫu, send, receive và ACK | Tham khảo; URL HTTP là cấu hình cũ |

## Quy tắc xử lý khác biệt

- Luồng có Auth dùng JWT, scope và đối chiếu danh tính theo bộ tài liệu ngày 2026-12-01.
- Không gửi JWT qua URL HTTP trong `broker-guide.pdf`.
- URL HTTPS của Broker phải được Team Broker xác nhận trước khi cấu hình staging.
- `https://pull.invalid` chỉ là endpoint quy ước cho Agent Card ở chế độ Pull, không phải endpoint nghiệp vụ.
- Ownership credential và Identity client secret là hai loại khóa khác nhau, không dùng thay nhau.
- Checksum của năm PDF được lưu tại `pdf-checksums.sha256` để phát hiện thay đổi bản nguồn.

## Tài liệu còn phải thu thập

- Pháp luật và quy định hàng không Việt Nam.
- Quy định an ninh và vận chuyển hàng nguy hiểm.
- Chính sách hành lý của Vietnam Airlines và Vietjet Air.
- Quy định quốc gia, sân bay và nhập cảnh cho các hành trình mục tiêu.
- Tài liệu kỹ thuật chính thức của Broker staging và URL HTTPS cuối cùng.
- Swagger hoặc contract chính thức của Registry và Broker nếu được cung cấp.

