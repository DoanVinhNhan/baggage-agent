# Hướng dẫn thực hiện - Manh

## Tài liệu cần đọc

1. `../system-architecture.md`
2. `../integration-guide.md`
3. `../technical-conventions.md`
4. `../testing-and-acceptance.md`
5. `../agent-team-auth-guide.pdf`
6. `../infra-auth-guide.pdf`
7. `../agent-registry-guide.pdf`
8. `../broker-guide.pdf`

## Thứ tự triển khai độc lập

1. Skeleton và dependency boundaries.
2. Health endpoint và config loader.
3. Token provider interface cùng fake implementation.
4. Broker adapter interface cùng in-memory fake.
5. Message handler loop, dedup và ACK semantics.
6. Kiểm tra [bốn capability v1](../../contracts/v1/README.md) với `MockBaggageHandlerV1` và Broker trong bộ nhớ. Giữ mock v0 cho ca cũ.
7. Thay fake bằng staging adapter khi có Agent ID, secret và HTTPS Broker URL.

## Bất biến tích hợp

- Một Agent ID dùng xuyên ba hệ thống.
- Ownership credential không dùng cho Identity hoặc Broker.
- JWT không lưu xuống đĩa hoặc log.
- `from` và `agent_id` phải khớp danh tính token.
- `message_id` là idempotency key cho xử lý message.
- ACK không thay thế response nghiệp vụ.
- `https://pull.invalid` không phải endpoint gọi nghiệp vụ.

## Điểm cần xác nhận với nhóm hạ tầng

- URL HTTPS chính thức của Broker.
- Swagger hoặc contract cuối của send, receive và ACK.
- Cơ chế cấp Join Token và Agent ID của nhóm.
- Cách lấy Companion Kit và vận hành trên môi trường nhóm.
- Chính sách retry, retention và duplicate của Broker.

