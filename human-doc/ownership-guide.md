# Hướng dẫn ownership và phạm vi phối hợp

## Mục đích

Tài liệu này giúp thành viên và AI biết nên đọc gì trước, khu vực nào thường xuyên chỉnh sửa và khi nào cần phối hợp. Đây không phải phân quyền kỹ thuật cứng và không ngăn thành viên sửa ngoài vùng chính khi đầu việc yêu cầu.

## Nguyên tắc

- Mỗi người có vùng làm việc chính để giảm xung đột merge.
- File chung có thể được mọi người đề xuất thay đổi qua PR.
- Thay đổi ngoài vùng chính nên ghi rõ lý do và mời người phụ trách liên quan review.
- Contract, schema dùng chung và thay đổi xuyên module phải được thông báo cho cả nhóm.
- Khi đang pairing hoặc làm thay người khác, AI điều chỉnh context theo phạm vi thực tế của cuộc trò chuyện.

## Bản đồ ownership

| Thành viên | Vùng chỉnh sửa thường xuyên | Vùng phối hợp |
| --- | --- | --- |
| Nhân | `human-doc/nhan-domain/`, `data/eval/domain/`, `tests/fixtures/domain/` | Domain rules, agent specification và business test |
| Huy | `human-doc/huy-data/`, `data/`, `src/flight_baggage_agent/knowledge/`, `scripts/data/` | Retrieval port, ontology, metadata contract |
| Mạnh | `human-doc/manh-system/`, `src/flight_baggage_agent/application/`, `src/flight_baggage_agent/infrastructure/`, `src/flight_baggage_agent/interfaces/broker/`, `apps/api/`, `apps/worker/`, `contracts/`, `configs/`, `ops/` | Domain ports, API boundary và E2E integration |
| Huệ | `human-doc/hue-app/`, `apps/web/`, `src/flight_baggage_agent/interfaces/api/routers/`, `tests/e2e/` | API contract, UI state model và user-facing errors |

## File chung

Các file sau là tài liệu chung, mọi người có thể sửa khi có lý do rõ ràng và cần review phù hợp:

- `README.md`
- `AGENTS.md`
- `human-doc/project-overview.md`
- `human-doc/agent-specification.md`
- `human-doc/system-architecture.md`
- `human-doc/integration-guide.md`
- `human-doc/technical-conventions.md`
- `human-doc/source-structure.md`
- `contracts/`

