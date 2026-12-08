# Reading and editing scope - Manh

## Mục đích

Đây là bản đồ context ưu tiên cho Mạnh và AI hỗ trợ Mạnh. Không phải ACL cứng; có thể làm ngoài phạm vi khi đầu việc thực tế yêu cầu và cần phối hợp với người phụ trách liên quan.

## Nên đọc trước

1. `../system-architecture.md`
2. `../source-structure.md`
3. `../integration-guide.md`
4. `../technical-conventions.md`
5. `../testing-and-acceptance.md`
6. Bốn PDF Registry, Identity và Broker trong `human-doc/`.
7. `assignment.md` và `guide.md` trong thư mục này.

## Thư mục chỉnh sửa thường xuyên

- `human-doc/manh-system/`
- `src/flight_baggage_agent/application/`
- `src/flight_baggage_agent/infrastructure/`
- `src/flight_baggage_agent/interfaces/broker/`
- `apps/api/`
- `apps/worker/`
- `contracts/`
- `configs/`
- `scripts/dev/`
- `scripts/ops/`
- `ops/`
- `tests/integration/auth/`
- `tests/integration/broker/`
- `tests/integration/registry/`
- `tests/contract/`

## Khu vực thường phối hợp

- `src/flight_baggage_agent/domain/`
- `src/flight_baggage_agent/knowledge/`
- `src/flight_baggage_agent/interfaces/api/`
- `tests/e2e/`

Khi thay đổi port, contract, error code, capability hoặc message envelope, cần thông báo cho cả nhóm trước khi merge.

