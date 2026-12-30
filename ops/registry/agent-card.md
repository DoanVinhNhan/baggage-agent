# Agent Card · team_2_baggage

Các nhóm tìm dịch vụ theo nhu cầu trên Registry, sau đó gửi câu hỏi bằng văn bản theo [hợp đồng v1](../../contracts/v1/README.md) qua Broker Pull.

| Trường trên Dashboard | Giá trị |
| --- | --- |
| Agent ID | `team_2_baggage` |
| Tên Agent | `Baggage Assistant` |
| Domain | `baggage` |
| Version | `1.1` |
| Capabilities | `baggage_agent, baggage_check, baggage_allowance, baggage_packing_advice` |
| Endpoint | `https://pull.invalid` |
| Health URL của Companion | `http://127.0.0.1:8010/health` |

Giữ nguyên ID cho Registry, Identity và Broker. Chỉ nhập bốn mã phân cách bằng dấu phẩy vào ô Capabilities. `https://pull.invalid` là giá trị quy ước cho Broker Pull. Chỉ dùng Health URL trong Companion. Tra cứu thử với `GET /v1/agents?capability=baggage_agent`.

## Nội dung ô Mô tả

```text
Tư vấn chuẩn bị hành lý theo chuyến đi và kiểm tra quy định hàng không, tập trung vào hành trình liên quan tới Việt Nam, Vietnam Airlines và Vietjet Air.
- baggage_agent kiểm tra tổng hợp vật phẩm, hạn mức vé và quy định theo hành trình trong cùng câu hỏi.
- baggage_check chỉ kiểm tra từng vật hoặc cả kiện, so sánh xách tay và ký gửi, nêu điều kiện và căn cứ.
- baggage_allowance chỉ đối chiếu số kiện, cân nặng, kích thước theo vé và chặng, tính phần còn dư hoặc vượt.
- baggage_packing_advice gợi ý đồ cần mang và quà mua về. Khi cần, Assistant hỏi dịch vụ thời tiết, du lịch, ẩm thực hoặc tin tức và nhờ Agent hành lý kiểm tra cách vận chuyển.
```

Ba mã đầu dùng chung Baggage Agent. Hai mã chuyên biệt giới hạn hướng dẫn, công cụ và tài liệu theo nhiệm vụ. Dịch vụ tư vấn sử dụng Baggage Assistant. Mỗi dịch vụ hỗ trợ hỏi tiếp trong cùng phiên. Xem [phạm vi nghiệp vụ](../../human-doc/agent-specification.md) và [quy ước tích hợp](../../human-doc/integration-guide.md).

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
