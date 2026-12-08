# API process

Process HTTP của Agent. Hiện cung cấp health endpoint cho Registry Companion; các route nghiệp vụ sẽ bổ sung sau.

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
{"status": "ok", "agent_id": "team_2_baggage", "version": "1.0", "checks": {}}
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
- `REGISTRY_URL`, `IDENTITY_URL`, `BROKER_URL` bắt buộc dùng `https`; URL HTTP bị từ chối khi khởi động.
- `AGENT_SECRET_FILE`, `AGENT_CREDENTIAL_FILE` chỉ là đường dẫn tới file khóa đặt ngoài repo; settings không đọc nội dung file.
- `.env` đã nằm trong `.gitignore`; không commit file này.

## Kết nối Registry Companion

1. Chạy API như trên và kiểm tra `/health` trả 200.
2. Chạy `registry-companion-start.cmd` trong Companion Kit (đặt ngoài repo).
3. Chọn file `agent-team_2_baggage.json` và nhập Health URL `http://127.0.0.1:8010/health`.

Chi tiết Agent Card xem `ops/registry/agent-card.md`.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pytest
```
