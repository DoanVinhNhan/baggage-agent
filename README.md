# Flight Baggage Agent

**Baggage Agent** đối chiếu thông tin hành khách cung cấp với kho quy định để kiểm tra từng vật phẩm, cách đóng gói và hạn mức hành lý theo vé. Thành phần này có thể hoạt động độc lập.

**Baggage Assistant** tư vấn chuẩn bị hành lý theo lịch trình. Ví dụ, khi khách hỏi nên mang gì cho ba ngày đi bộ ở Hà Nội, Assistant có thể hỏi đối tác về thời tiết và hoạt động dự kiến. Nếu khách hỏi tiếp liệu có thể để ô trong ba lô xách tay, Assistant nhờ Baggage Agent kiểm tra quy định vận chuyển.

## Dịch vụ cho nhóm khác

Một ID `team_2_baggage` trên Registry, bốn capability qua Broker Pull. Xem [Agent Card](ops/registry/agent-card.md) và [hợp đồng v1](contracts/v1/README.md).

| Cần biết | Mã dịch vụ | Nơi xử lý |
| --- | --- | --- |
| Cần kiểm tra cả vật phẩm, hạn mức hoặc quy định tại điểm đến? | `baggage_agent` | Baggage Agent · tổng hợp |
| Mang được món nào, để đâu và cần đóng gói thế nào? | `baggage_check` | Baggage Agent |
| Vé cho mang bao nhiêu, hiện còn dư hoặc vượt bao nhiêu? | `baggage_allowance` | Baggage Agent |
| Nên mang gì, mua gì về và sắp xếp ra sao? | `baggage_packing_advice` | Baggage Assistant |

Ba mã đầu cùng gọi Baggage Agent. Ví dụ, nếu khách hỏi vừa mang máy ảnh thế nào vừa còn dư bao nhiêu cân, gửi một câu qua `baggage_agent`. Khi ứng dụng đã biết chính xác việc cần làm, chọn một trong hai mã chuyên biệt để chỉ nạp hướng dẫn và tra tài liệu liên quan. Chỉ Baggage Assistant có thể hỏi dịch vụ đối tác.

## Chạy tại máy

| Bạn muốn làm gì? | Bắt đầu từ đâu? |
| --- | --- |
| Tư vấn theo chuyến đi, chọn quà, hỏi tiếp về cách mang lên máy bay | [Baggage Assistant](#baggage-assistant) |
| Kiểm tra vật phẩm, ảnh nhãn sản phẩm, số kiện, khối lượng hoặc quy định | [Baggage Agent](#baggage-agent) |
| Tìm hiểu cách chọn công cụ, nạp skill và giữ ngữ cảnh giữa các lượt | [Kiến trúc Baggage Assistant](human-doc/baggage-assistant-architecture.md) |

CLI chạy với model đã cấu hình và kho quy định hiện có. Khi chưa kết nối đối tác qua `Partners`, Assistant vẫn có thể tư vấn dựa trên thông tin hành khách cung cấp và kết quả kiểm tra của Baggage Agent. Việc kết nối các nhóm qua Registry, Identity và Broker còn chờ tích hợp và nghiệm thu. Kho quy định cần tiếp tục xác minh nguồn và phạm vi áp dụng.

## Cài đặt

Cần Python 3.11 trở lên và `uv`. Chạy các lệnh từ thư mục gốc của repo.

```bash
uv sync --extra dev
test -f .env || cp .env.example .env
```

Để dùng OpenRouter, đặt `LLM_PROVIDER=openrouter` và điền `OPENROUTER_API_KEY` trong `.env` theo [mẫu cấu hình](.env.example). Một câu hỏi có thể phát sinh nhiều lần gọi API tính phí. Có thể [kiểm thử cục bộ](#kiểm-thử-cục-bộ) trước khi cấu hình khóa.

## Baggage Assistant

Chạy tư vấn theo chuyến đi bằng `flight-baggage-assistant`. Bỏ `--text` để bắt đầu bằng một phiên trống.

```bash
uv run --env-file .env flight-baggage-assistant --chat \
  --text 'Mình đi bộ ở Hà Nội ba ngày, dự báo có mưa. Nên soạn đồ thế nào cho gọn?'
```

Có thể hỏi tiếp “Nếu mang ô gấp trong ba lô xách tay thì sao?”. Assistant giữ mạch hội thoại và có thể nhờ Baggage Agent kiểm tra. Dùng `/image đường-dẫn-ảnh` để đính kèm ảnh ở lượt sau, `/reset` để mở phiên mới và `/exit` để thoát.

Theo mặc định, Assistant gọi Baggage Agent với chế độ `parallel`, bật `strict` và tra cứu bằng BM25 tại máy. Model vẫn gọi API. Công cụ đối tác và skill tương ứng chỉ hiện khi có nhà cung cấp phù hợp. CLI độc lập chưa kết nối Broker và không nạp đối tác mẫu. Xem [kiểm thử đối tác mô phỏng](human-doc/baggage-assistant-architecture.md#kiểm-thử-với-đối-tác-mô-phỏng) để thử các tình huống thay đổi trạng thái.

## Baggage Agent

Mặc định dùng `baggage_agent`. Thêm `--capability baggage_check` hoặc `--capability baggage_allowance` để chọn phạm vi chuyên biệt cho cả phiên.

Mở phiên kiểm tra hành lý bằng `uv run --env-file .env flight-baggage-agent`. Dùng `--text` để hỏi một câu, thêm `--chat` để tiếp tục sau câu đầu.

```bash
uv run --env-file .env flight-baggage-agent --diagnostic \
  --text 'Mình bay Vietjet từ Hà Nội vào Đà Nẵng, mang bánh mì lên ăn được không?'
```

Đính kèm từng ảnh JPEG, PNG hoặc WebP bằng `--image`. Trong phiên chat, gõ `/image đường-dẫn-ảnh` trước câu hỏi tiếp theo.

```bash
uv run --env-file .env flight-baggage-agent --chat \
  --image "nhãn pin.jpg" --text 'Cục pin này để trong vali ký gửi được không?'
```

Với cấu hình OpenRouter mặc định, CLI dùng DeepSeek V4 Flash cho văn bản và DeepSeek V4.1 Flash khi có ảnh trong câu hỏi hoặc lịch sử. Có thể đổi model nhận ảnh bằng `LLM_VISION_MODEL`. Mỗi lần gọi model có thể gửi lại ảnh còn trong ngữ cảnh và phát sinh phí. Phiên giữ tối đa 5 lượt trước. `/reset` xóa lịch sử và ảnh chờ gửi. `/exit` kết thúc phiên.

| Nhà cung cấp model | Biến môi trường | Tra cứu mặc định |
| --- | --- | --- |
| OpenRouter | `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY`, tùy chọn `LLM_MODEL` | BM25 và BGE-M3 cho văn bản |
| Gemini | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, tùy chọn `GEMINI_AGENT_MODEL` | BM25 và embedding Gemini |

- CLI mặc định [nghiên cứu song song](human-doc/nhan-domain/parallel-research.md) theo từng vấn đề sau một lần tra cứu và lọc, tối đa 12 lần gọi model mỗi lượt. `--no-request-limit` bỏ giới hạn này và có thể làm tăng phí.
- `--pipeline single` giữ [một hội thoại](human-doc/nhan-domain/single-agent.md). Khi bật Ontology, model xem cây trong phạm vi dịch vụ và tự phân nhóm cả vật chưa có tên trong cây. Model chọn nhánh và gửi cặp câu hỏi tổng quát, cụ thể qua `research`. Từ lần gọi model kế tiếp trong lượt hỏi, chỉ các nhánh đã chọn được giữ lại. `--strict` bật kiểm tra cấu trúc và trích dẫn cho cả hai luồng. CLI trực tiếp mặc định cho xem bản trả lời thử nghiệm.
- `--backend bm25` chỉ tra cứu tại máy. Model vẫn gọi API. `--diagnostic` ghi diễn biến ra stderr, có thể kèm chi tiết đọc được từ ảnh. Chỉ dùng dữ liệu thử.

## Kiểm thử cục bộ

Các lệnh sau chạy kiểm thử điều phối, xem trước [bộ so sánh câu trả lời](data/eval/domain/answer-comparison-v1.json) và kiểm tra cấu hình benchmark mà không gọi model thật.

```bash
uv run --extra dev python -m pytest -q tests/unit/application/test_baggage_assistant.py tests/unit/application/test_baggage_services.py tests/contract/test_contract_v1.py
uv run python scripts/dev/compare_answers.py
./scripts/dev/bench.sh --dry-run
```

Dùng `uv run --extra dev python -m pytest -q tests/unit` để chạy toàn bộ unit test. Xem [hướng dẫn benchmark 30 câu](human-doc/nhan-domain/single-agent.md#chạy-30-câu-độc-lập) trước khi bỏ `--dry-run`. Benchmark mặc định dùng `single`.

## Tài liệu và mã nguồn

| Khu vực | Nội dung |
| --- | --- |
| [Kiến trúc điều phối](human-doc/baggage-assistant-architecture.md) | Hai chiều giao tiếp, system prompt, skill, công cụ, trạng thái phiên và giới hạn hiện tại |
| [Tổng quan](human-doc/project-overview.md) · [Đặc tả](human-doc/agent-specification.md) · [Kiến trúc hệ thống](human-doc/system-architecture.md) | Phạm vi nghiệp vụ và thiết kế chung |
| [Mã nguồn](src/flight_baggage_agent/) · [Sơ đồ thư mục](human-doc/source-structure.md) | Nghiệp vụ, ứng dụng, truy xuất dữ liệu, hạ tầng và giao diện |
| [Dữ liệu](data/) · [Kiểm thử](tests/) · [Tiêu chí nghiệm thu](human-doc/testing-and-acceptance.md) | Nguồn, chỉ mục, bộ đánh giá và các ca kiểm thử |
| [Hợp đồng](contracts/) · [Tích hợp](human-doc/integration-guide.md) · [Ứng dụng](apps/) | Giao tiếp liên nhóm, API, worker và web |
| [Phân công](human-doc/ownership-guide.md) · [Quy ước](human-doc/technical-conventions.md) · [Quy trình](human-doc/workflow.md) | Phạm vi phụ trách, cách phối hợp và kiểm tra thay đổi |

Khi bắt đầu đóng góp, đọc [thông báo phân công](human-doc/assignment-announcement.md) và `access-scope.md` trong thư mục của thành viên tại `human-doc/`.

## Bảo mật

- Giữ khóa API, Join Token, ownership credential, Identity client secret, JWT và header `Authorization` ngoài Git, log, ảnh chụp và báo cáo.
- Dùng dữ liệu giả cho demo. Báo cáo có thể chứa nguyên văn câu hỏi và câu trả lời.
- Dùng HTTPS cho Broker có xác thực. URL HTTP trong tài liệu cũ chỉ dành cho bản chưa bật Auth.
