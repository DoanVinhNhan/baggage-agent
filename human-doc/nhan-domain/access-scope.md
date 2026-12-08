# Reading and editing scope - Nhan

## Mục đích

Đây là bản đồ context ưu tiên cho Nhân và AI hỗ trợ Nhân. Không phải ACL cứng; có thể làm ngoài phạm vi khi đầu việc thực tế yêu cầu và cần phối hợp với người phụ trách liên quan.

## Nên đọc trước

1. `../project-overview.md`
2. `../agent-specification.md`
3. `../baggage-agent-plan.pdf`
4. `../source-catalog.md`
5. `../testing-and-acceptance.md`
6. `assignment.md` và `guide.md` trong thư mục này.

## Thư mục chỉnh sửa thường xuyên

- `human-doc/nhan-domain/`
- `data/eval/domain/`
- `tests/fixtures/domain/`

## Khu vực thường phối hợp

- `human-doc/agent-specification.md`
- `src/flight_baggage_agent/domain/decisions/`
- `src/flight_baggage_agent/domain/rules/`
- `contracts/`

Khi thay đổi decision status, rule format hoặc thuộc tính vật phẩm, cần phối hợp với Huy, Mạnh và Huệ vì thay đổi có thể ảnh hưởng data, code và UI.

