# Hướng dẫn tích hợp Registry, Identity và Broker

## Mục tiêu

Agent sử dụng một `agent_id` xuyên suốt ba hệ thống:

- Registry quản lý Agent Card, capability và trạng thái ONLINE.
- Identity cấp JWT cho Agent dựa trên `agent_id` và `client_secret`.
- Broker chuyển message, kiểm tra danh tính và quyền từ JWT.

Mô hình kết nối là Broker Pull. Agent chủ động gọi ra ngoài, không cần IP public hoặc mở cổng để Broker gọi vào.

## Thứ tự ưu tiên tài liệu

1. Hướng dẫn tích hợp Auth cho nhóm Agent, ngày 2026-12-01.
2. Hướng dẫn tích hợp Auth cho Team Infra, ngày 2026-12-01.
3. Hướng dẫn kết nối Agent Registry v1.7.
4. Hướng dẫn kết nối Broker ngày 2026-11-23.

Tài liệu Broker cũ ghi URL `http://103.81.84.102:8080`. Luồng có JWT phải dùng URL HTTPS do Team Broker xác nhận. Không gửi Bearer token tới URL HTTP.

## Bốn loại khóa và token

| Loại | Mục đích | Quy tắc |
| --- | --- | --- |
| Join Token | Tạo Agent Card mới | Chỉ dùng với Registry và không lưu trong Git |
| Ownership credential | Re-register, heartbeat, sửa hoặc quản lý Agent Card | Không dùng để xin JWT hoặc gọi Broker |
| Identity client secret | Xin JWT tại Identity | Chỉ được trả một lần; giữ trong file ngoài Git hoặc secret manager |
| JWT access token | Gọi Broker | Sống khoảng 300 giây; giữ trong RAM và làm mới sớm khoảng 30 giây |

## Đăng ký Agent Card

Dùng [Agent Card của nhóm 2](../ops/registry/agent-card.md) với ID `team_2_baggage`, domain `baggage` và endpoint quy ước `https://pull.invalid`. Giữ ID khi cập nhật [bốn capability v1](../contracts/v1/README.md). Cập nhật card đang quản lý và kiểm tra từng mã sau khi triển khai.

Sau khi tạo thành công, tải và cất riêng:

- File cấu hình Agent Card.
- Ownership credential.
- Identity client secret.

Không xóa Agent để tạo lại khi mất khóa. Liên hệ Registry để thay ownership hoặc phối hợp Identity thay secret.

## Duy trì trạng thái ONLINE

Agent cần health endpoint local, ví dụ `http://127.0.0.1:8010/health`, trả HTTP 2xx khi sẵn sàng xử lý.

Registry Companion:

- Dùng Agent Card và ownership credential để re-register và heartbeat.
- Kiểm tra health endpoint local.
- Không tự chạy Agent.
- Không tự xin JWT.
- Không nhận hoặc xử lý Broker message.
- Mỗi Agent ID chỉ chạy một lifecycle manager.

Theo hướng dẫn Registry hiện tại, heartbeat khoảng 10 giây và TTL khoảng 30 giây. Trạng thái ONLINE chỉ xác nhận lease còn hiệu lực, không chứng minh nghiệp vụ hoạt động đúng.

## Xin JWT từ Identity

Thông số staging:

```text
POST https://identity.truongson.dev/oauth/token
Auth: HTTP Basic(agent_id, client_secret)
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials
resource=urn:mi4304:staging:broker
scope=broker:send broker:receive broker:ack
```

Quy tắc cache:

- Xin token khi Agent khởi động.
- Giữ token trong RAM.
- Làm mới trước khi hết hạn khoảng 30 giây.
- Khi Broker trả 401 bất thường, làm mới đúng một lần rồi dừng để báo lỗi nếu vẫn thất bại.
- Không gọi `/oauth/token` trước mọi request.

## Tra cứu Agent đích

Tra cứu Agent ONLINE theo capability hoặc domain tại Registry. Không dùng ownership credential cho discovery. Chọn đúng Agent ID của người nhận và gửi qua Broker; không gọi trực tiếp `https://pull.invalid`.

## Chiều gọi dịch vụ

| Nhóm gửi câu hỏi | Đường xử lý | Kết quả cần giữ |
| --- | --- | --- |
| Nhóm khác gọi `baggage_agent`, `baggage_check` hoặc `baggage_allowance` | Baggage Agent tra kho đầy đủ hoặc phần được chọn theo mã. Cả ba đều xử lý trực tiếp, không tìm đối tác. | Câu trả lời, căn cứ, điều kiện hoặc câu hỏi bổ sung |
| Nhóm khác gọi `baggage_packing_advice` | Baggage Assistant có thể hỏi đối tác qua `Partners` và nhờ Baggage Agent kiểm tra điều kiện vận chuyển hoặc hạn mức | Gợi ý theo chuyến đi, đối tác đã cung cấp ngữ cảnh và nguồn chuyên môn tách riêng |
| Nhóm 2 cần dữ kiện bên ngoài | Tìm capability phù hợp của đối tác, xác minh trạng thái, chuyển câu hỏi con | Đúng bên gửi, phiên đối tác, trace, `reply_to` và hạn sử dụng |

Ví dụ, Travel hỏi nhóm 2 về hành lý cho một lịch đi bộ. Assistant có thể hỏi Weather về mưa. Loại Travel, nhóm 2 và các bên đã có trong `via` khỏi danh sách đích. Mỗi đối tác có phiên riêng. Chỉ chuyển phần câu hỏi cần thiết. Hợp đồng v1 mô tả dịch vụ **nhóm 2 cung cấp**. Đối tác có thể công bố schema khác.

Khi tích hợp, worker chuyển `request` đến dịch vụ theo cặp bên gửi và `conversation_id`. Chuyển `response` về lời gọi đang chờ. Không gửi câu hỏi ngược vào chính phiên chờ. Việc định tuyến phản hồi phải tiếp tục trong lúc Assistant chờ đối tác. `BrokerPartners` đã triển khai phần này, nhưng chỉ hỏi những Agent có payload được khai báo trong `PARTNER_FORMATS` ([cách thêm](../apps/api/README.md#hỏi-agent-của-nhóm-khác)). Kiểm tra liên nhóm là bước nghiệm thu riêng.

## Gửi, nhận và ACK

### Send

- Route: `POST /send`.
- Scope: `broker:send`.
- `from` phải trùng `sub` trong JWT.
- Message cần có `message_id`, `timestamp`, `from`, `to`, `type` và `payload`.
- Dùng `X-Trace-Id` cho trace xuyên dịch vụ.
- Thành công dự kiến: HTTP 202.

### Receive

- Route: `GET /receive?agent_id=<id>&wait=20`.
- Scope: `broker:receive`.
- `agent_id` phải trùng `sub` trong JWT.
- Worker phải xử lý long-poll, reconnect và message trùng.

### ACK

- Route: `POST /messages/{message_id}/ack`.
- Scope: `broker:ack`.
- `agent_id` trong body phải trùng `sub` và đúng người nhận.
- Body: `{"agent_id": "<id>", "status": "success"}` hoặc `"failed"`. `success` dừng việc gửi lại; `failed` yêu cầu Broker gửi lại sau khoảng 5 giây.
- Chưa ACK thì Broker gửi lại sau khoảng 5 giây; Broker giao ít nhất một lần nên vẫn phải lọc trùng.
- Chỉ ACK sau khi xử lý thành công hoặc sau khi đã ghi nhận trạng thái lỗi theo contract.

## Response giữa các Agent

Nếu request cần trả lời bất đồng bộ, Agent gửi một message mới về người gửi:

- `type=response`; lỗi nghiệp vụ cũng dùng `type=response` với `payload.status: "error"` vì Broker không chấp nhận type `error` (chỉ `request`, `response`, `final`).
- Có `reply_to` trỏ tới `message_id` của request.
- Giữ `conversation_id` và `trace_id`.
- Không dùng ACK làm response nghiệp vụ; ACK chỉ xác nhận xử lý message.

## Retry và idempotency

Broker có thể gửi lại message khi chưa nhận ACK. Agent phải:

- Lưu dấu `message_id` đã xử lý trong khoảng thời gian phù hợp.
- Không tạo kết quả hoặc side effect lặp.
- Cho phép retry an toàn khi lỗi tạm thời.
- Phân biệt lỗi nghiệp vụ với lỗi hạ tầng.

## Mã lỗi quan trọng

| Mã | Trường hợp |
| --- | --- |
| 400 | Target, scope hoặc payload token không hợp lệ |
| 401 | Thiếu token, token hết hạn, chữ ký sai, sai issuer hoặc audience |
| 403 | Thiếu scope hoặc danh tính trong request không khớp token |
| 404 | Agent đích không tồn tại hoặc chưa sẵn sàng theo contract Broker |
| 409 | Lease hoặc trạng thái đăng ký cần re-register; không tự tạo ID mới |
| 503 | Không tải lại được JWKS sau khi cache hết hạn hoặc dịch vụ phụ thuộc không sẵn sàng |

## Observability

Log được phép gồm:

- `trace_id`, `message_id`, `conversation_id`.
- Agent gửi, Agent nhận.
- Thao tác `send`, `receive`, `ack`.
- Mã HTTP, thời gian xử lý và trạng thái nghiệp vụ.

Không log:

- Authorization header.
- JWT thô.
- Client secret.
- Ownership credential.
- Join Token.
- Ảnh vé hoặc dữ liệu định danh không cần thiết.

## Checklist tích hợp

- [ ] Agent Card đã đăng ký và capability đúng.
- [ ] Health endpoint local phản ánh trạng thái sẵn sàng.
- [ ] Companion duy trì ONLINE ổn định.
- [ ] Agent xin được JWT đúng audience và scope.
- [ ] Discovery tìm được Agent theo capability.
- [ ] Send thành công với 202.
- [ ] Receive chỉ lấy được hộp thư của chính Agent.
- [ ] ACK thành công sau xử lý.
- [ ] Test 401, 403, duplicate, reconnect và retry.
- [ ] Trace xuyên request-response không lộ secret.

