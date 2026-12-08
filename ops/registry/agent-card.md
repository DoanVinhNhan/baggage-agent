# Agent Card - team_2_baggage

Thông tin Agent Card dùng để đăng ký trên Registry Dashboard (theo Hướng dẫn kết nối Agent Registry v1.7). File này không chứa secret; Join Token, ownership credential và Identity client secret phải nằm ngoài Git.

## Thông tin đăng ký

| Trường trên Dashboard | Giá trị |
| --- | --- |
| Agent ID | `team_2_baggage` |
| Tên Agent | `Baggage Agent` |
| Domain | `baggage` |
| Version | `1.0` |
| Capabilities | `baggage_check_cabin_item, baggage_check_checked_item, baggage_check_cabin, baggage_check_checked, baggage_detect_items, baggage_policy_sources` |
| Endpoint | `https://pull.invalid` |
| Mô tả | Xem mục "Nội dung ô Mô tả" bên dưới |
| Health URL (nhập ở Companion, không nhập trên card) | `http://127.0.0.1:8010/health` |

- Agent ID `team_2_baggage` dùng chung cho Registry, Identity và Broker; không đổi sau khi đăng ký.
- Capabilities nhập phân cách bằng dấu phẩy, không có dấu ngoặc vuông.
- Endpoint `https://pull.invalid` chỉ là quy ước Broker Pull, không phải URL nghiệp vụ.
- Danh sách capability lấy từ `human-doc/technical-conventions.md`; sau khi các nhóm khác phụ thuộc, không đổi tên tùy ý.

## Ý nghĩa capability

Capability là mã định danh máy đọc: Agent khác tra cứu bằng đúng chuỗi này, ví dụ `GET /v1/agents?capability=baggage_check_cabin_item`. Vì vậy trên Agent Card chỉ nhập mã; phần diễn giải nằm ở bảng dưới và trường Mô tả.

| Capability | Chức năng |
| --- | --- |
| `baggage_check_cabin_item` | Kiểm tra một vật có được mang trong hành lý xách tay không |
| `baggage_check_checked_item` | Kiểm tra một vật có được để trong hành lý ký gửi không |
| `baggage_check_cabin` | Kiểm tra toàn bộ hành lý xách tay: vật phẩm, số kiện, khối lượng, kích thước |
| `baggage_check_checked` | Kiểm tra toàn bộ hành lý ký gửi: vật phẩm, số kiện, khối lượng, kích thước, đóng gói |
| `baggage_detect_items` | Nhận dạng danh sách vật phẩm từ văn bản hoặc ảnh |
| `baggage_policy_sources` | Trả về nguồn quy định và chính sách hãng dùng cho kết luận |

## Nội dung ô Mô tả

Không ghi giải thích trong ô Capabilities: Dashboard coi mỗi dòng là một capability và đổi khoảng trắng, dấu gạch ngang thành dấu gạch dưới. Phần giải thích đặt trong ô Mô tả:

```text
Agent kiểm tra vật phẩm và hành lý hàng không (Việt Nam, Vietnam Airlines, Vietjet Air), trả kết luận kèm nguồn.
- baggage_check_cabin_item: kiểm tra một vật trong hành lý xách tay
- baggage_check_checked_item: kiểm tra một vật trong hành lý ký gửi
- baggage_check_cabin: kiểm tra toàn bộ hành lý xách tay
- baggage_check_checked: kiểm tra toàn bộ hành lý ký gửi
- baggage_detect_items: nhận dạng vật phẩm từ văn bản/ảnh
- baggage_policy_sources: trả nguồn quy định dùng cho kết luận
```

## File nhận được sau khi đăng ký

| File | Mục đích | Lưu ở đâu |
| --- | --- | --- |
| `agent-team_2_baggage.json` | Agent Card và đường dẫn tới file ownership | Ngoài repo, cạnh file `.credential` |
| `agent-team_2_baggage.credential` | Re-register và heartbeat với Registry | Ngoài repo |
| `agent-team_2_baggage.identity-secret` | Xin JWT tại Identity; Companion không dùng | Ngoài repo |

Hai file khóa chỉ được trả một lần. `.gitignore` đã chặn `agent-*.json`, `*.credential` và `*.identity-secret`, nhưng vẫn không đặt các file này trong thư mục repo.

## Lưu ý vận hành

- Chỉ chạy một Companion cho `team_2_baggage`.
- Dừng Companion bằng Ctrl+C; không dùng nút Hủy đăng ký trên Dashboard vì nút này xóa card và ownership.
- Tạo ID gặp 409 / 502 / 503: dừng retry và liên hệ nhóm Registry để đối soát.
