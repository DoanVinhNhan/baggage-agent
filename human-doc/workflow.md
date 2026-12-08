# Quy trình làm việc chung

## Nguyên tắc

- Mỗi đầu việc có một người chịu trách nhiệm chính và những người phối hợp rõ ràng.
- Thay đổi code, data, contract và tài liệu phải đi cùng nhau trong cùng PR khi có liên quan.
- Không merge dữ liệu hoặc rule chưa có nguồn và metadata tối thiểu.
- Không merge tích hợp hạ tầng nếu secret xuất hiện trong diff, log hoặc fixture.

## Luồng thực hiện một đầu việc

1. Tạo issue mô tả mục tiêu, đầu ra và tiêu chí nghiệm thu.
2. Xác định module, contract, dữ liệu và tài liệu bị ảnh hưởng.
3. Tạo nhánh từ `main`.
4. Thực hiện thay đổi nhỏ, có kiểm thử.
5. Cập nhật tài liệu và ví dụ.
6. Tự review diff và quét secret.
7. Mở PR, chỉ định người review liên quan.
8. Chạy kiểm thử tự động và kiểm thử tích hợp cần thiết.
9. Merge khi tiêu chí nghiệm thu đạt và contract/data không còn mâu thuẫn.

## Definition of Done

Một đầu việc được xem là hoàn thành khi:

- Đầu ra nằm đúng thư mục và có hướng dẫn sử dụng.
- Có kiểm thử hoặc bằng chứng kiểm tra tương ứng.
- Không còn placeholder gây hiểu nhầm.
- Contract và tài liệu đã cập nhật.
- Không chứa secret hoặc dữ liệu cá nhân không cần thiết.
- Người phụ trách luồng liên quan đã review.

## Phối hợp liên luồng

| Thay đổi | Người cần phối hợp |
| --- | --- |
| Thêm loại vật phẩm hoặc thuộc tính | Nghiệp vụ, dữ liệu, hệ thống, ứng dụng |
| Đổi trạng thái quyết định hoặc rule | Nghiệp vụ, hệ thống, kiểm thử |
| Đổi metadata hoặc schema dữ liệu | Dữ liệu, nghiệp vụ, hệ thống |
| Đổi capability hoặc message contract | Hệ thống, ứng dụng, toàn nhóm |
| Đổi trải nghiệm hỏi tăng dần | Ứng dụng, nghiệp vụ, hệ thống |
| Đổi tích hợp Registry/Identity/Broker | Hệ thống, ứng dụng, kiểm thử E2E |

## Nhịp đồng bộ đề xuất

- Đầu tuần: chốt đầu việc và dependency.
- Giữa tuần: kiểm tra contract, data và blocker tích hợp.
- Cuối tuần: demo một luồng chạy được, cập nhật status và test evidence.

## Quản lý tài liệu nguồn

- PDF gốc nằm trong `human-doc/` hoặc `data/raw/` tùy mục đích.
- Metadata và checksum cần được lưu khi đưa tài liệu vào corpus.
- Không sửa trực tiếp bản gốc; tạo bản xử lý ở `data/processed/`.
- Ghi rõ nguồn chính thức, ngày thu thập, hiệu lực, phiên bản và quyền sử dụng.

