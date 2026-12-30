# Phân công - Manh

## Mục tiêu

Tạo kiến trúc và nền chạy Agent để các module nghiệp vụ, dữ liệu và ứng dụng có thể tích hợp qua interface ổn định.

## Việc có thể bắt đầu ngay

Các việc sau dùng mock và tài liệu hạ tầng, không cần chờ rule, corpus hoặc giao diện:

1. Chốt build tool trên skeleton `src/flight_baggage_agent/`, `apps/`, `configs/`, `contracts/` và `tests/` đã có.
2. Tạo health endpoint local với readiness rõ ràng.
3. Định nghĩa interface cho token provider, Registry lifecycle, Broker send/receive/ACK và message handler.
4. Viết mock Identity và mock Broker để test token cache, 401, 403, duplicate, retry và ACK.
5. Đối chiếu Agent Card, schema, mock và ví dụ cho bốn capability trong [hợp đồng v1](../../contracts/v1/README.md).
6. Thiết lập structured logging và redaction test.
7. Chuẩn bị cấu hình từ environment, không cần secret staging thật.

## Đầu ra chính

- Architecture decision record và sơ đồ module.
- Skeleton mã nguồn có thể chạy local.
- Contract v1 sau khi nhóm review.
- Health, token client và Broker worker.
- Registry Companion runbook.
- Unit/integration test cho Auth và Broker.
- Hướng dẫn chạy local và staging không chứa secret.

## Tiêu chí nghiệm thu

- Agent chạy local với mock dependencies.
- Token được cache và refresh trước khi hết hạn.
- Không gửi token qua HTTP hoặc redirect không an toàn.
- Worker xử lý idempotent và chỉ ACK sau khi handler hoàn tất.
- Có test 401, 403, retry, duplicate và reconnect.
- Capability, message và API contract có version.
- Log không chứa secret, token hoặc Authorization header.

## Điểm phối hợp

- Chuyển đặc tả rule của Nhân thành interface, không nhúng rule trực tiếp vào LLM prompt.
- Thống nhất retrieval contract với Huy.
- Cung cấp mock API, mock event và error states cho Huệ.

