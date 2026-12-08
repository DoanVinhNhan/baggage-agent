# Reading and editing scope - Huy

## Mục đích

Đây là bản đồ context ưu tiên cho Huy và AI hỗ trợ Huy. Không phải ACL cứng; có thể làm ngoài phạm vi khi đầu việc thực tế yêu cầu và cần phối hợp với người phụ trách liên quan.

## Nên đọc trước

1. `../project-overview.md`
2. `../agent-specification.md`
3. `../source-catalog.md`
4. `../source-structure.md`
5. `../testing-and-acceptance.md`
6. `assignment.md` và `guide.md` trong thư mục này.

## Thư mục chỉnh sửa thường xuyên

- `human-doc/huy-data/`
- `data/`
- `src/flight_baggage_agent/knowledge/`
- `scripts/data/`
- `tests/unit/knowledge/`
- `tests/integration/retrieval/`

## Khu vực thường phối hợp

- `src/flight_baggage_agent/application/ports/`
- `src/flight_baggage_agent/domain/models/`
- `contracts/`
- `human-doc/agent-specification.md`

Khi thay đổi metadata, ontology hoặc retrieval result, cần thông báo cho Nhân, Mạnh và Huệ vì đầu ra được dùng bởi rule, API và giao diện nguồn.

