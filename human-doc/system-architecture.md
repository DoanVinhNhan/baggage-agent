# Kiến trúc hệ thống

## Hai đường xử lý trong cùng Agent ID

```mermaid
flowchart LR
    Caller["Nhóm gọi"] --> Service["team_2_baggage"]
    Service -->|baggage_agent| Core["Baggage Agent"]
    Service -->|baggage_check| Core
    Service -->|baggage_allowance| Core
    Service -->|baggage_packing_advice| Assistant["Baggage Assistant"]
    Assistant <-->|"Câu hỏi chuyên môn và căn cứ"| Core
    Core <--> Store["Kho quy định, thông tin vé và kiện"]
    Assistant <-->|"Ngữ cảnh chuyến đi"| Peers["Partners · dịch vụ khả dụng"]
```

[Điểm vào nghiệp vụ](../src/flight_baggage_agent/interfaces/broker/baggage_handler.py) kiểm tra payload v1. [Bộ định tuyến](../src/flight_baggage_agent/application/orchestrators/baggage_services.py) chọn lớp xử lý theo mục tiêu. Hai lớp chia sẻ phiên để tiếp tục từ tư vấn sang kiểm tra. Baggage Agent xử lý trực tiếp yêu cầu `baggage_allowance` ngay cả khi dịch vụ du lịch đang hoạt động.

[Assistant](baggage-assistant-architecture.md) dựng lại danh sách công cụ mỗi vòng. Trong luồng tư vấn, nhóm gọi và các bên đã chuyển câu hỏi bị loại theo ID. Một nhà cung cấp khác của cùng dịch vụ vẫn có thể xuất hiện. Ứng dụng phụ trách tách phiên theo bên gửi và hội thoại. Tầng hạ tầng phụ trách giao nhận tin. CLI `flight-baggage-assistant` khởi tạo Assistant độc lập. Chỉ bộ kiểm thử dùng đối tác mô phỏng.

## Ba phạm vi của cùng Baggage Agent

Mỗi lượt, [cấu hình theo capability](../src/flight_baggage_agent/application/queries/agent_profiles.py) chọn hướng dẫn và công cụ cho cùng một model. Cả `single` và `parallel` dùng chung chỉ mục và mã trích dẫn. Việc chọn phạm vi không cần gọi thêm model.

| Mã | Hướng dẫn và công cụ | Kho tra cứu |
| --- | --- | --- |
| `baggage_agent` | Đủ năm hướng dẫn nghiệp vụ, có thể tính hạn mức. Tìm web chỉ khi bật riêng trong `single`. | Toàn bộ nguồn hành khách đủ điều kiện, gồm cả nhập cảnh và kiểm dịch. |
| `baggage_check` | `item-safety`, `dangerous-goods`. Ẩn phép tính hạn mức vé và tìm web. | Điều kiện mang, sử dụng, đóng gói, an toàn và giới hạn của từng loại vật. |
| `baggage_allowance` | `baggage-assessment`, `baggage-repacking`. Có phép tính với kiện đã lưu hoặc kiện giả định. Ẩn tìm web. | Số kiện, cân nặng, kích thước, quyền lợi theo vé và phí. |

[Bộ lọc](../src/flight_baggage_agent/knowledge/retrieval/baggage_scopes.py) giới hạn cây chủ đề, gợi ý và tập đoạn trước khi xếp hạng. Khi đọc mục lục, mở đoạn liền kề hoặc khôi phục nguồn từ phiên, chỉ các đoạn thuộc phạm vi hiện tại mới được mở. Tóm tắt bao gồm đoạn bị ẩn cũng bị ẩn.

Khi bổ sung nguồn, cập nhật [danh sách nguồn theo phạm vi](../src/flight_baggage_agent/knowledge/retrieval/baggage-scopes.json). Hai danh sách đầu chứa mã tài liệu được phép dùng trọn vẹn. Với tài liệu có nhiều chủ đề, khai báo trong `mixed` các khoảng `chunk_index` tính từ 0, gồm cả hai đầu. Một đoạn có thể phục vụ cả hai nghiệp vụ. Nếu `chunks_sha256` thay đổi, cần rà lại khoảng đoạn và cập nhật giá trị băm. Trong thời gian đó tài liệu này chỉ có thể xuất hiện ở chế độ tổng hợp. Kiểm tra bằng [bộ thử phạm vi](../tests/integration/retrieval/test_baggage_capabilities.py).

## Luồng kiểm tra hành lý của Baggage Agent

Khi bật Ontology, `single` và `parallel` dùng cùng cây vật phẩm và nghiệp vụ đã lọc theo capability. Trong `single`, [skill tra cứu](../src/flight_baggage_agent/application/skills/guides/ontology-research.md) hướng dẫn model tự chọn nhóm theo nghĩa và lập hai câu hỏi trong cùng một lần gọi `research` cho mỗi vấn đề. Nếu thiếu tên vật, model có thể chọn nhóm cha hoặc mô tả nhóm mới. Sau khi xử lý các lựa chọn trong cùng một phản hồi, hệ thống gỡ cây và các trường chọn nút khỏi yêu cầu kế tiếp gửi tới Gemini hoặc OpenRouter. Mỗi kết quả tra cứu giữ đường dẫn hoặc nhóm suy ra tương ứng. Khi hành khách gửi tin nhắn mới, hệ thống chọn lại từ cây của capability hiện tại.

Trong `parallel`, model chọn nút trước khi chia nhánh và lập truy vấn riêng. Cả hai luồng dùng đường dẫn và câu gợi ý để tìm tài liệu. Kết luận phải có căn cứ từ nguồn phù hợp.

```text
Câu hỏi gốc và hồ sơ phiên
           │
           ▼
    Model chuyên môn ◄──── Kết quả công cụ đã lọc
           │                        ▲
           ├─ Tra cứu, đọc thêm ─────┤
           ├─ Xem vé và hành lý ─────┤
           ├─ Tính hạn mức ──────────┘
           │
           ▼
    Kiểm tra mã trích dẫn
           │
           ▼
    Trả lời và lưu thay đổi trong phiên
```

[Hướng dẫn chạy và đánh giá](nhan-domain/single-agent.md) mô tả lệnh, cấu hình, giới hạn lượt gọi và cách so sánh với luồng ba model.

## Các module đề xuất

### Application layer

Nhận văn bản, ảnh, thông tin chuyến bay; quản lý hội thoại; hiển thị danh sách vật, câu hỏi bổ sung, kết luận và nguồn.

### Agent orchestrator

Nhận dạng ý định, quản lý trạng thái phiên, gọi các công cụ nghiệp vụ và quyết định khi nào cần hỏi thêm.

### Hội thoại và công cụ

Một model đọc yêu cầu gốc cùng lịch sử gần nhất và chọn công cụ theo nhu cầu. Chỉ dẫn theo chủ đề được nạp khi Agent yêu cầu. Trong một lượt, các phản hồi công cụ được chuyển về cùng model. Câu trả lời hoàn chỉnh do model viết. Theo mặc định, lớp `BaggageAgent` kiểm tra mã trích dẫn, gắn liên kết gốc và chỉ cập nhật phiên sau khi nhận kết quả hợp lệ. Các lệnh thử trong `scripts/dev` cho phép xem bản nháp trực tiếp. Dùng `--strict` để kiểm tra như trong ứng dụng.

### Trip resolver

Phân giải ngày bay, sân bay, quốc gia, điểm quá cảnh, hãng bán vé và hãng thực tế khai thác.

### Knowledge service

Quản lý tài liệu gốc, metadata, phiên bản, phân đoạn, chỉ mục và truy xuất theo vật phẩm, hành trình, hãng, loại hành lý và thời gian hiệu lực.

### Rule engine

Xử lý ngưỡng định lượng, điều kiện, ngoại lệ, ưu tiên nguồn và xung đột. Rule engine không phụ thuộc vào cách LLM diễn đạt câu trả lời.

### Decision verifier

Kiểm tra kết luận có nguồn, nguồn còn hiệu lực, phạm vi phù hợp và không bỏ qua dữ liệu quyết định.

### Integration layer

Bao gồm Registry lifecycle, Identity token client, Broker worker, health endpoint, retry, deduplication, ACK và trace.

### Observability

Ghi `trace_id`, `message_id`, thao tác, thời gian, trạng thái và mã lỗi. Không ghi token, secret, credential hoặc dữ liệu cá nhân không cần thiết.

## Topology chạy Agent

Mô hình mục tiêu là Broker Pull:

- Agent cung cấp health endpoint local.
- Registry Companion dùng health endpoint để duy trì ONLINE.
- Agent dùng client secret để lấy JWT từ Identity.
- Broker worker long-poll message bằng `GET /receive`.
- Sau khi xử lý, Agent gửi response nếu cần rồi ACK message gốc.
- Endpoint Agent Card dùng `https://pull.invalid`; đây không phải URL nghiệp vụ.

## Ranh giới module

- `src/flight_baggage_agent/domain/`: mô hình, quyết định, rule và domain service thuần.
- `src/flight_baggage_agent/application/`: use case, orchestration và port.
- `src/flight_baggage_agent/knowledge/`: ingestion, metadata, ontology, retrieval và evaluation.
- `src/flight_baggage_agent/interfaces/`: HTTP, Broker message và CLI boundary.
- `src/flight_baggage_agent/infrastructure/`: Registry, Identity, Broker, persistence, settings và observability.
- `apps/`: API process, Broker worker và web app.
- `data/`: tài liệu, metadata, ontology, chỉ mục và bộ đánh giá.
- `contracts/`: capability, message, API và version contract.
- `tests/`: unit, integration, contract, E2E, security và regression.

Chi tiết directory tree và dependency direction nằm tại `source-structure.md`.

## Quyết định kiến trúc cần chốt

- Ngôn ngữ và framework chính.
- Cách lưu metadata, rule và chỉ mục.
- Ranh giới giữa rule engine và LLM.
- Contract payload v1 giữa các Agent.
- Cách xử lý ảnh và OCR trong phiên bản đầu.
- Cơ chế quản lý hội thoại và idempotency.
- Cách đóng gói và chạy local/staging.
