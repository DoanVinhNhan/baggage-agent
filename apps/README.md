# Deployable applications

- `api/`: process phục vụ HTTP API và health endpoint.
- `worker/`: process nhận và xử lý Broker message.
- `web/`: frontend; framework chưa được khóa ở giai đoạn này.

Mỗi app chỉ lắp ghép dependency và gọi code trong package, không chứa domain rule riêng.

