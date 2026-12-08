# Reading and editing scope - Hue

## Mục đích

Đây là bản đồ context ưu tiên cho Huệ và AI hỗ trợ Huệ. Không phải ACL cứng; có thể làm ngoài phạm vi khi đầu việc thực tế yêu cầu và cần phối hợp với người phụ trách liên quan.

## Nên đọc trước

1. `../project-overview.md`
2. `../agent-specification.md`
3. `../system-architecture.md`
4. `../source-structure.md`
5. `../testing-and-acceptance.md`
6. `assignment.md` và `guide.md` trong thư mục này.

## Thư mục chỉnh sửa thường xuyên

- `human-doc/hue-app/`
- `apps/web/`
- `src/flight_baggage_agent/interfaces/api/routers/`
- `tests/e2e/`

## Khu vực thường phối hợp

- `contracts/`
- `src/flight_baggage_agent/application/`
- `src/flight_baggage_agent/interfaces/api/`
- `tests/fixtures/messages/`
- `human-doc/agent-specification.md`

Khi thay đổi UI state, câu hỏi bổ sung hoặc cách hiển thị kết luận, cần phối hợp với Nhân về nghiệp vụ và Mạnh về contract; dữ liệu nguồn mẫu phối hợp với Huy.

