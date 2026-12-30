# Flight Baggage Agent

Agent hỗ trợ hành khách chuẩn bị hành lý đi máy bay, kiểm tra từng vật phẩm hoặc cả kiện, phân biệt xách tay và ký gửi. Khi cần thêm thông tin, hành khách có thể trả lời tiếp trong cùng phiên.

| Bạn muốn làm gì? | Bắt đầu từ đâu? |
| --- | --- |
| Tư vấn theo chuyến đi, chọn quà, hỏi tiếp về cách mang lên máy bay | [Baggage Assistant](#baggage-assistant) điều phối giữa Agent gốc và các dịch vụ đang khả dụng |
| Kiểm tra vật phẩm, ảnh nhãn sản phẩm, số kiện, khối lượng hoặc quy định | [Baggage Agent gốc](#baggage-agent-gốc) chạy trực tiếp từ CLI |
| Tìm hiểu cách chọn công cụ, nạp skill và giữ ngữ cảnh giữa các lượt | [Kiến trúc Baggage Assistant](human-doc/baggage-assistant-architecture.md) |

**Phạm vi demo** — Model điều phối và Agent gốc gọi API thật. Các nhóm đối tác trong demo được mô phỏng bằng [dữ liệu mẫu](tests/fixtures/messages/assistant-partners.json). Việc trao đổi qua Registry, Identity và Broker thật chưa được nghiệm thu. Kho quy định vẫn cần xác minh nguồn và phạm vi áp dụng.

## Cài đặt

Cần Python 3.11 trở lên và `uv`. Chạy các lệnh từ thư mục gốc của repo.

```bash
uv sync --extra dev
test -f .env || cp .env.example .env
```

Để chạy demo, đặt `LLM_PROVIDER=openrouter` và điền `OPENROUTER_API_KEY` trong `.env` theo [mẫu cấu hình](.env.example). Một câu hỏi có thể phát sinh nhiều lần gọi API tính phí. Có thể [kiểm thử cục bộ](#kiểm-thử-cục-bộ) trước khi cấu hình khóa.

## Baggage Assistant

Mở hội thoại văn bản với DeepSeek V4.1 Flash và các nhóm mô phỏng đang bật.

```bash
LLM_MODEL=deepseek/deepseek-v4.1-flash uv run --env-file .env \
  python -m scripts.demo.assistant --run-model --chat --case many
```

Thử hỏi hai lượt trong cùng phiên.

> Mình sắp bay Vietjet từ Hà Nội về Đà Nẵng, mua gì về làm quà cho bố mẹ cho tiện nhỉ?
>
> Vali với túi của mình đang 6,2 kg rồi. Vé có 7 kg xách tay, thêm hộp bánh nửa ký thì sao?

Model tự chọn công cụ và soạn câu hỏi cho từng Agent. Trong phiên chat, dùng `/none` để tắt các nhóm ngoài, `/one-8` để bật riêng nhóm ẩm thực, `/one-13` để bật riêng nhóm thời tiết hoặc `/many` để bật lại tất cả. Đổi nhóm vẫn giữ hội thoại. Dùng `/reset` để tạo phiên mới và `/exit` để thoát.

Demo dùng BM25 cục bộ, Agent gốc chạy `parallel` và bật `strict`. Xem [cách ghi và đọc báo cáo từng lượt](human-doc/baggage-assistant-architecture.md#quan-sát-một-lượt-demo) để đối chiếu câu hỏi đã gửi, phản hồi từng Agent và câu trả lời cuối.

## Baggage Agent gốc

Mở phiên trực tiếp với Agent chuyên môn bằng `uv run --env-file .env flight-baggage-agent`. Dùng `--text` để hỏi một câu, thêm `--chat` để tiếp tục sau câu đầu.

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

| Dịch vụ của CLI gốc | Biến môi trường | Tra cứu mặc định |
| --- | --- | --- |
| OpenRouter | `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY`, tùy chọn `LLM_MODEL` | BM25 và BGE-M3 cho văn bản |
| Gemini | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, tùy chọn `GEMINI_AGENT_MODEL` | BM25 và embedding Gemini |

- CLI mặc định [nghiên cứu song song](human-doc/nhan-domain/parallel-research.md) theo từng vấn đề sau một lần tra cứu và lọc, tối đa 12 lần gọi model mỗi lượt. `--no-request-limit` bỏ giới hạn này và có thể làm tăng phí.
- `--pipeline single` chọn [luồng đối chứng](human-doc/nhan-domain/single-agent.md). `--strict` bật kiểm tra cấu trúc và trích dẫn cho cả hai luồng. CLI trực tiếp mặc định cho xem bản trả lời thử nghiệm.
- `--backend bm25` chỉ tra cứu tại máy. Model vẫn gọi API. `--diagnostic` ghi diễn biến ra stderr, có thể kèm chi tiết đọc được từ ảnh. Chỉ dùng dữ liệu thử.

## Kiểm thử cục bộ

Các lệnh sau chạy kiểm thử điều phối, xem trước [bộ so sánh câu trả lời](data/eval/domain/answer-comparison-v1.json) và kiểm tra cấu hình benchmark mà không gọi model thật.

```bash
uv run --extra dev python -m pytest -q tests/unit/application/test_baggage_assistant.py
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
