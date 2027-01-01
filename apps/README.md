# Deployable applications

- `api/`: process chính của Agent: HTTP API, health endpoint và Broker worker chạy trong thread nền (ADR-001).
- `worker/`: công cụ phát triển để chạy Broker worker riêng khi debug; không dùng cho triển khai staging.
- `web/`: frontend; framework chưa được khóa ở giai đoạn này.

Mỗi app chỉ lắp ghép dependency và gọi code trong package, không chứa domain rule riêng.

Lý do chạy worker chung process với API: `human-doc/manh-system/adr/adr-001-broker-worker-in-api-process.md`.

