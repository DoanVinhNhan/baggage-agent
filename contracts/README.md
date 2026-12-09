# Contracts

Capability, message, API, error và version contract của Agent `team_2_baggage`.

| Phiên bản | Trạng thái | Nội dung |
| --- | --- | --- |
| [`v0/`](v0/README.md) | Bản nháp `0.1.0`, chờ nhóm review | Payload message qua Broker: operation, decision status, correlation, error |

Quy tắc chung:

- Không để module phụ thuộc vào schema chưa có version.
- Model Python trong `src/flight_baggage_agent/interfaces/contracts/` là nguồn sự thật; JSON Schema trong thư mục version được sinh bằng `scripts/dev/export_contract_schema.py`.
- Thay đổi contract phải cập nhật schema, ví dụ, tài liệu và test `tests/contract/` trong cùng PR, và thông báo cả nhóm trước khi merge.
