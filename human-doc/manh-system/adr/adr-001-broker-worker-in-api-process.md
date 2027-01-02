# ADR-001: Chạy Broker worker chung process với API

- Trạng thái: Đã chấp nhận
- Ngày: 2026-12-09
- Phạm vi: `apps/api/`, `apps/worker/`, `src/flight_baggage_agent/interfaces/broker/`
- Người quyết định: Mạnh (system workstream)

## Bối cảnh

Agent `team_2_baggage` dùng mô hình Broker Pull và cần hai phần chạy liên tục:

1. API có `GET /health`, được Registry Companion gọi mỗi 10 giây để giữ trạng thái ONLINE.
2. Broker worker gọi `GET /receive`, xử lý message, gửi trả lời và ACK.

Sơ đồ thư mục ban đầu (`human-doc/source-structure.md`) tách hai process: `apps/api/` và `apps/worker/`.

Ràng buộc:

- Companion chỉ kiểm tra **một** Health URL cho mỗi Agent ID. Mỗi Agent ID chỉ chạy một lifecycle manager.
- ONLINE trên Registry khiến Agent khác gửi message tới; nếu worker đã dừng mà Agent vẫn ONLINE thì message bị dồn lại và người gửi không nhận được trả lời.
- Bộ lọc trùng (`ProcessedMessageStore`) hiện nằm trong RAM của process; hai process cùng kéo tin cho một Agent ID sẽ không chia sẻ được trạng thái lọc trùng.

## Quyết định

Chạy Broker worker trong **cùng process** với API:

- Worker chạy trong một thread nền, khởi động và dừng theo vòng đời FastAPI (lifespan): khởi động sau khi lấy được JWT, dừng bằng `threading.Event` khi tắt process.
- `/health` đăng ký thêm readiness check `broker_worker` dựa trên `BrokerWorker.is_ready()`; thread worker chết hoặc gặp `WorkerFatalError` thì check này thất bại.
- Mỗi Agent ID chỉ chạy **một** process Agent (uvicorn một worker process), tương ứng một vòng `GET /receive`.
- `apps/worker/` giữ lại cho công cụ phát triển (chạy worker riêng với Broker giả khi debug); không dùng cho triển khai staging.

## Hệ quả

Tích cực:

- `/health` phản ánh cả API, Identity và Broker worker; ONLINE trên Registry đồng nghĩa Agent đang nhận và xử lý được message.
- Một chỗ cấu hình, một nơi giữ JWT trong RAM, một Companion.
- Bộ lọc trùng trong RAM dùng được vì chỉ có một consumer cho mỗi Agent ID.

Tiêu cực và cách giảm thiểu:

- Lỗi nặng trong worker có thể ảnh hưởng API: worker bắt mọi exception trong vòng lặp, chỉ dừng khi gặp lỗi cấu hình (`WorkerFatalError`), và khi đó `/health` trả 503.
- Không mở rộng ngang bằng nhiều process cho một Agent ID: chấp nhận ở phiên bản đầu vì tải thấp. Khi cần mở rộng, chuyển store lọc trùng sang lưu trữ dùng chung (Redis hoặc database) rồi xem xét lại ADR này.
- Handler chậm làm chậm vòng `receive`: mỗi yêu cầu chạy trong thread riêng, có giới hạn số lượng (`request_threads`), không tách process. Nhờ vậy worker vẫn nhận được phản hồi của đối tác trong lúc một yêu cầu đang chờ.

## Phương án đã cân nhắc

| Phương án | Lý do không chọn |
| --- | --- |
| Hai process API và worker riêng, Companion chỉ kiểm tra API | Worker chết mà Agent vẫn ONLINE; vi phạm ý nghĩa readiness |
| Hai process, worker ghi heartbeat ra file hoặc cổng riêng để API đọc | Thêm cơ chế phối hợp giữa process mà không mang lại lợi ích ở quy mô hiện tại |
| Chỉ chạy worker, không có API | Mất health endpoint cho Companion và các route API cho ứng dụng web |

## Việc triển khai liên quan

- Bước 7 (staging): Broker HTTP adapter, thread worker trong lifespan của `apps/api/main.py`, readiness check `broker_worker`.
- Cập nhật `apps/README.md` và runbook `ops/registry/companion-runbook.md` khi phần triển khai hoàn tất.
