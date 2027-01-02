# API process

Process chính của Agent: health endpoint cho Registry Companion và Broker worker trả lời các nhóm khác. Các route nghiệp vụ cho ứng dụng web sẽ bổ sung sau.

## Chạy local

Yêu cầu Python 3.11+. Chạy từ thư mục gốc repo (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env      # rồi chỉnh giá trị trong .env nếu cần
.\.venv\Scripts\python.exe apps/api/main.py
```

Kiểm tra:

```powershell
Invoke-RestMethod "http://127.0.0.1:8010/health"
```

Kết quả khi sẵn sàng (HTTP 200):

```json
{"status": "ok", "agent_id": "team_2_baggage", "version": "1.1", "checks": {}}
```

## Health endpoint

| Mục | Giá trị |
| --- | --- |
| Route | `GET /health` |
| Xác thực | Không cần JWT |
| 200 | Mọi readiness check đều đạt |
| 503 | Có ít nhất một check thất bại; `status` là `unavailable` |
| Bind mặc định | `127.0.0.1:8010` (`API_HOST`, `API_PORT`) |

- Mỗi adapter (token provider, Broker worker, ...) đăng ký một readiness check qua `HealthService.register` trong `apps/api/main.py`. Chưa có check nào thì Agent được coi là sẵn sàng.
- Body chỉ chứa thông tin công khai của Agent Card và cờ `ok`/`fail` của từng check; lỗi chi tiết không được trả ra để tránh lộ thông tin nhạy cảm.
- Chỉ bind `127.0.0.1`; Companion chạy cùng máy nên không cần mở cổng ra ngoài.

## Cấu hình

Biến môi trường đọc từ `.env` hoặc môi trường hệ thống, danh sách đầy đủ trong `.env.example`.

- `AGENT_ID` bắt buộc, đúng định dạng Registry v1.7.
- `REGISTRY_URL`, `IDENTITY_URL` bắt buộc dùng `https`; URL HTTP bị từ chối khi khởi động. `BROKER_URL` xem mục Broker worker.
- `AGENT_SECRET_FILE`, `AGENT_CREDENTIAL_FILE` chỉ là đường dẫn tới file khóa đặt ngoài repo; settings không đọc nội dung file.
- `.env` đã nằm trong `.gitignore`; không commit file này.

## Identity token provider

Khi `AGENT_SECRET_FILE` trỏ tới file `.identity-secret`, API bật `IdentityTokenProvider` (`src/flight_baggage_agent/infrastructure/auth/`) và đăng ký readiness check `identity`. Để trống thì provider tắt và `/health` không phụ thuộc Identity.

Hành vi theo Hướng dẫn tích hợp Auth cho Các nhóm Agent (2026-12-01):

| Hành vi | Chi tiết |
| --- | --- |
| Xin token | `POST {IDENTITY_URL}/oauth/token`, HTTP Basic(`AGENT_ID`, client secret), form `grant_type`, `resource`, `scope` |
| Cache | Chỉ giữ trong RAM; dùng lại cho mọi request, không gọi Identity trước mỗi request |
| Làm mới | Trước khi hết hạn 30 giây (token 300 giây thì làm mới từ giây 270) |
| Refresh lỗi khi token cũ còn hạn | Dùng tiếp token cũ, thử lại sau 5 giây |
| Lỗi mạng, timeout, 429, 5xx | Retry tối đa 3 lần, backoff 0,5 và 1 giây |
| `401 invalid_client` | Không retry; kiểm tra `AGENT_ID` và file secret |
| `400 invalid_scope` / `invalid_target` | Không retry; kiểm tra `IDENTITY_RESOURCE`, `IDENTITY_SCOPE` |
| Broker trả 401 | `call_with_token` bỏ token, xin token mới và gửi lại đúng một lần |
| Redirect | Không theo redirect để tránh lộ header `Authorization` |

- Identity đứng sau Cloudflare: request dùng User-Agent mặc định của thư viện Python nhận 403 không có body JSON. Provider luôn gửi `HTTP_USER_AGENT`; nếu gặp lỗi "blocked by the WAF", kiểm tra biến này.
- Token, client secret và header `Authorization` không xuất hiện trong log, thông báo lỗi hoặc `repr`.

Kiểm tra máy hiện tại xin được JWT (chỉ in claim, không in token):

```powershell
.\.venv\Scripts\python.exe scripts/dev/check_identity.py
```

## Broker worker

`create_app(worker=...)` chạy worker trong một thread nền theo vòng đời API và thêm readiness check `broker_worker` ([ADR-001](../../human-doc/manh-system/adr/adr-001-broker-worker-in-api-process.md)).

`BROKER_URL` quyết định cách kết nối:

| `BROKER_URL` | Hành vi |
| --- | --- |
| Để trống | Không chạy worker, chỉ có `/health` |
| `http://...` (Broker hiện tại, `http://103.81.84.102:8080`) | Chạy worker, **không gửi JWT**. Message không được mã hóa và Broker không xác thực bên gửi, nên chỉ dùng dữ liệu thử |
| `https://...` | Chạy worker, mọi request kèm JWT. Bắt buộc có `AGENT_SECRET_FILE` |

Khi bật worker:

- Cần `OPENROUTER_API_KEY` hoặc `GEMINI_API_KEY` trong `.env`. Thiếu key thì API dừng ngay lúc khởi động. Mỗi message nhận được có gọi model và có thể mất phí.
- Chỉ chạy **một** API cho mỗi `AGENT_ID`. Hai máy cùng chạy sẽ cùng nhận và trả lời một message.
- Các message đang chờ trong Broker từ trước cũng được nhận và trả lời.

| Hành vi | Chi tiết |
| --- | --- |
| Xử lý yêu cầu | `AssistantHandler` kiểm tra payload theo hợp đồng v1 rồi gọi `answer_request` |
| Phiên | Tách theo cặp (bên gửi, `conversation_id`), giữ trong RAM, hết hạn sau 2 giờ không dùng. Khởi động lại API thì mất phiên |
| Xử lý song song | Tối đa 2 yêu cầu cùng lúc (`REQUEST_THREADS`), các lượt của cùng một hội thoại chạy lần lượt. Yêu cầu chưa tới lượt không được ACK, Broker gửi lại sau khoảng 5 giây |
| Model lỗi | Không lưu lượt đó vào phiên. Worker thử tối đa 3 lần rồi trả `service_unavailable`. Log có dòng `model call failed: ...` ghi lý do, ví dụ lỗi 402 (hết tiền) hoặc 429 (hết hạn mức) |
| Tin `response`, `final` | Chuyển cho câu hỏi đang chờ nếu đúng `reply_to`, bên gửi và hội thoại. Còn lại ACK và bỏ qua |
| Tắt API | Chờ worker tối đa 25 giây. Message đang xử lý dở chưa được ACK nên Broker sẽ gửi lại |

### Hỏi Agent của nhóm khác

`BrokerPartners` tìm Agent đang ONLINE trên Registry, gửi câu hỏi qua Broker và chờ phản hồi tối đa 60 giây. Chỉ `baggage_packing_advice` dùng tới.

Mỗi nhóm có payload riêng và Registry không công bố định dạng đó. Vì vậy chỉ hỏi Agent có khai báo trong `PARTNER_FORMATS` ([partner_formats.py](../../src/flight_baggage_agent/infrastructure/broker/partner_formats.py)). **Bảng này hiện trống**, nên Assistant trả lời mà không hỏi đối tác. Để thêm một nhóm:

1. Xin nhóm đó một ví dụ payload gửi đi, phản hồi thành công và phản hồi lỗi.
2. Thêm `PartnerFormat` theo `agent_id`, gồm các capability dùng được, hàm `encode` và hàm `decode`. `decode` phải báo `ValueError` khi nhận phản hồi lỗi.
3. Viết test bằng chính ví dụ của nhóm đó.

Hỏi thử Agent thật qua Broker giả. Cần `OPENROUTER_API_KEY` hoặc `GEMINI_API_KEY` trong `.env`. Mỗi lần chạy có gọi model và có thể mất phí:

```powershell
.\.venv\Scripts\python.exe scripts/dev/try_broker_agent.py "Pin dự phòng 20000 mAh để hành lý nào?"
```

Hỏi Agent đang chạy qua Broker thật. Script dùng hộp thư riêng `team_2_baggage_devtest` và in phản hồi:

```powershell
.\.venv\Scripts\python.exe scripts/dev/ask_broker.py "Vé cho 7 kg, túi nặng 6,2 kg. Còn mang thêm được bao nhiêu?" --capability baggage_allowance
```

## Kết nối Registry Companion

1. Chạy API như trên và kiểm tra `/health` trả 200.
2. Chạy `registry-companion-start.cmd` trong Companion Kit (đặt ngoài repo).
3. Chọn file `agent-team_2_baggage.json` và nhập Health URL `http://127.0.0.1:8010/health`.

Chi tiết Agent Card xem `ops/registry/agent-card.md`.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Test gọi Identity staging thật bị bỏ qua mặc định; chạy khi đã cấu hình `AGENT_SECRET_FILE`:

```powershell
$env:RUN_STAGING_TESTS = "1"; .\.venv\Scripts\python.exe -m pytest tests/integration/auth
```
