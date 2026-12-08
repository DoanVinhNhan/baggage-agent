# Context for AI Agents

## Conversation startup

Khi bắt đầu một cuộc trò chuyện mới, trước khi đi sâu vào công việc, Agent cần xác định đang hỗ trợ ai và đầu việc hiện tại thuộc phạm vi nào.

- Nếu người dùng đã nói rõ tên hoặc vai trò cùng đầu việc, dùng thông tin đó và không hỏi lại.
- Nếu chưa rõ, hỏi một lần: **“Bạn đang làm việc với vai trò nào trong dự án - Nhân, Huy, Mạnh, Huệ hay điều phối chung - và đầu việc hiện tại là gì?”**
- Không lặp lại câu hỏi trong cùng cuộc trò chuyện, trừ khi người dùng đổi vai trò hoặc chuyển sang một phạm vi hoàn toàn khác.
- Việc xác định vai trò chỉ để chọn đúng context, tài liệu và vùng làm việc; không phải cơ chế phân quyền cứng và không ngăn hỗ trợ công việc liên phạm vi.

Sau khi xác định vai trò, đọc tài liệu chung tối thiểu và tài liệu riêng tương ứng trước khi sửa file.

## Project purpose

Repo xây dựng một Agent kiểm tra vật phẩm và hành lý hàng không. Agent phải trả lời dựa trên nguồn có thẩm quyền, phân biệt hành lý xách tay và ký gửi, xử lý thông tin còn thiếu theo mô hình hỏi tăng dần, đồng thời kết nối hạ tầng dùng chung qua Registry, Identity và Broker.

## Common context

Mọi vai trò bắt đầu từ:

1. `README.md`
2. `human-doc/project-overview.md`
3. `human-doc/agent-specification.md`
4. `human-doc/source-structure.md`
5. `human-doc/ownership-guide.md`
6. `human-doc/technical-conventions.md`

Chỉ đọc thêm tài liệu liên quan đến đầu việc để tránh tải context không cần thiết.

## Role routing

### Khi làm việc với Nhân

Mục tiêu hỗ trợ: nghiệp vụ, taxonomy vật phẩm, thuộc tính quyết định, rule, ưu tiên nguồn và tình huống kiểm thử.

Đọc tiếp:

- `human-doc/nhan-domain/README.md`
- `human-doc/nhan-domain/assignment.md`
- `human-doc/nhan-domain/guide.md`
- `human-doc/nhan-domain/access-scope.md`
- `human-doc/baggage-agent-plan.pdf`
- `human-doc/source-catalog.md`
- `human-doc/testing-and-acceptance.md`

Vùng thường làm việc: `human-doc/nhan-domain/`, `data/eval/domain/`, `tests/fixtures/domain/`; khi thay đổi rule hoặc decision model thì phối hợp với các module domain và contract.

### Khi làm việc với Huy

Mục tiêu hỗ trợ: data catalog, metadata, ontology, ingestion, chunking, retrieval, index và evaluation.

Đọc tiếp:

- `human-doc/huy-data/README.md`
- `human-doc/huy-data/assignment.md`
- `human-doc/huy-data/guide.md`
- `human-doc/huy-data/access-scope.md`
- `human-doc/source-catalog.md`
- `human-doc/testing-and-acceptance.md`

Vùng thường làm việc: `data/`, `src/flight_baggage_agent/knowledge/`, `scripts/data/`, `tests/unit/knowledge/` và `tests/integration/retrieval/`.

### Khi làm việc với Mạnh

Mục tiêu hỗ trợ: kiến trúc, application ports, contract, Auth, Registry, Broker, health, worker, persistence, observability và vận hành.

Đọc tiếp:

- `human-doc/manh-system/README.md`
- `human-doc/manh-system/assignment.md`
- `human-doc/manh-system/guide.md`
- `human-doc/manh-system/access-scope.md`
- `human-doc/system-architecture.md`
- `human-doc/integration-guide.md`
- Bốn PDF tích hợp Registry, Identity và Broker trong `human-doc/`.

Vùng thường làm việc: `src/flight_baggage_agent/application/`, `src/flight_baggage_agent/infrastructure/`, `src/flight_baggage_agent/interfaces/broker/`, `apps/api/`, `apps/worker/`, `contracts/`, `configs/`, `scripts/ops/` và `ops/`.

### Khi làm việc với Huệ

Mục tiêu hỗ trợ: web app, user flow, nhập văn bản/ảnh, hội thoại hỏi tăng dần, hiển thị kết luận và nguồn, accessibility cùng E2E tests.

Đọc tiếp:

- `human-doc/hue-app/README.md`
- `human-doc/hue-app/assignment.md`
- `human-doc/hue-app/guide.md`
- `human-doc/hue-app/access-scope.md`
- `human-doc/system-architecture.md`
- `human-doc/testing-and-acceptance.md`

Vùng thường làm việc: `apps/web/`, `src/flight_baggage_agent/interfaces/api/routers/`, `tests/e2e/` và mock/fixture liên quan.

### Khi làm việc với điều phối chung hoặc phạm vi liên vai trò

Đọc `human-doc/workflow.md`, `human-doc/ownership-guide.md` và các tài liệu riêng của những vai trò bị ảnh hưởng. Nêu rõ dependency, người cần review và file chung cần cập nhật. Không coi ownership là rào cản; dùng nó để giảm xung đột và giữ đúng context.

## Source of truth

- Tài liệu pháp luật, quy định hãng và tài liệu kỹ thuật gốc có ưu tiên cao hơn nội dung diễn giải.
- Với Auth và Broker, ưu tiên tài liệu ngày 2026-12-01 và Registry v1.7. Tài liệu Broker ngày 2026-11-23 có URL HTTP cũ; không dùng URL đó cho luồng có JWT.
- Không tự tạo quy định hàng không, giới hạn hành lý hoặc ngoại lệ nếu chưa có nguồn.
- Khi nguồn mâu thuẫn, giữ cả hai bằng chứng, đánh dấu xung đột và yêu cầu xác minh.

## Engineering constraints

- Giữ một `agent_id` nhất quán giữa Registry, Identity và Broker.
- Không commit secret, credential, token, cấu hình cá nhân hoặc dữ liệu định danh của hành khách.
- JWT chỉ được giữ trong bộ nhớ và làm mới trước khi hết hạn; không ghi JWT thô vào log.
- Mọi message phải có định danh duy nhất và thông tin trace; xử lý phải chịu được gửi lặp.
- Chỉ ACK sau khi xử lý hoàn tất. Nếu xử lý thất bại, giữ ngữ nghĩa retry của Broker.
- API và payload phải được version hóa trước khi các module phụ thuộc vào chúng.
- Tôn trọng dependency direction trong `human-doc/source-structure.md`.

## Documentation rules

- Tên file và thư mục dùng tiếng Anh, chữ thường và dấu gạch ngang khi phù hợp.
- Nội dung tài liệu viết bằng tiếng Việt, trừ tên kỹ thuật, endpoint và mã nguồn.
- Cập nhật tài liệu cùng PR khi thay đổi contract, capability, cấu trúc dữ liệu hoặc hành vi nghiệp vụ.
- Không ghi nhận xét cá nhân về thành viên; chỉ ghi phạm vi công việc, đầu ra và tiêu chí nghiệm thu.

## Validation expectations

- Thay đổi nghiệp vụ phải có tình huống kiểm thử và nguồn đối chiếu.
- Thay đổi dữ liệu phải có metadata, phiên bản và kiểm tra chất lượng.
- Thay đổi tích hợp phải kiểm tra success path, 401, 403, retry, duplicate và ACK.
- Thay đổi giao diện phải kiểm tra bốn chức năng cốt lõi, trạng thái thiếu dữ liệu và hiển thị nguồn.

