# Kiến trúc hệ thống

## Sơ đồ logic

```text
Ứng dụng / API / Broker worker
            |
            v
Model chuẩn hóa đọc câu gốc và xác định vật phẩm
            |
            v
Kiểm tra cấu trúc, mã nhóm và liên kết vật với kiện
            |
            +------> Hỏi tăng dần
            |
            v
Model viết truy vấn dùng riêng skill plan-baggage-queries
            |
            v
Kiểm tra câu tìm kiếm và gắn bộ lọc theo chặng
            |
            v
Truy xuất tài liệu + Rule engine
            |
            v
Model trả lời dùng riêng skill answer-baggage-question
            |
            v
Verifier kiểm tra nguồn, hiệu lực và xung đột
            |
            v
Kết quả + nguồn + trace
```

## Các module đề xuất

### Application layer

Nhận văn bản, ảnh, thông tin chuyến bay; quản lý hội thoại; hiển thị danh sách vật, câu hỏi bổ sung, kết luận và nguồn.

### Agent orchestrator

Nhận dạng ý định, quản lý trạng thái phiên, gọi các công cụ nghiệp vụ và quyết định khi nào cần hỏi thêm.

### Đọc câu nhập bằng LLM

Model thứ nhất dùng ba [skill đọc câu](nhan-domain/input-normalization.md) để xác định mục đích, hành trình, vật phẩm, số đo và dữ kiện cần làm rõ. Ứng dụng kiểm tra kết quả và dừng để hỏi lại khi chưa rõ vật hoặc cách mang.

### Soạn truy vấn bằng model riêng

Model thứ hai chỉ dùng [skill soạn truy vấn](nhan-domain/retrieval-planning.md). Model nhận các dữ kiện đã kiểm tra và viết câu tìm tiếng Việt cùng tiếng Anh cho từng vấn đề. Ứng dụng kiểm tra các câu tìm, gắn bộ lọc theo chặng và chuyển từng câu đến bộ truy xuất. Hai model dùng chung khóa Gemini và có thể cấu hình độc lập qua `GEMINI_INPUT_MODEL` và `GEMINI_QUERY_MODEL`.

### Phân tích tài liệu và trả lời

[Model thứ ba](nhan-domain/answer-generation.md) có cấu hình riêng qua `GEMINI_ANSWER_MODEL`. Ứng dụng gắn từng ý với đoạn nguồn, vật, kiện và chặng, kiểm tra trích dẫn rồi tạo kết quả nghiệp vụ. Bản thử nghiệm chạy bằng `--answer` dùng các kiểm tra phạm vi, hiệu lực và mức xác minh nguồn. Bộ thực thi quy tắc định lượng trong kiến trúc mục tiêu chưa hoàn tất.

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
