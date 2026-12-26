# Flight Baggage Agent

Repo dùng chung cho dự án Agent hỗ trợ kiểm tra vật phẩm và hành lý hàng không. Repo lưu mã nguồn, tài liệu kỹ thuật, kho dữ liệu, hợp đồng tích hợp và tài liệu phân công của nhóm.

## Trạng thái hiện tại

Chạy từ thư mục gốc. Đặt `LLM_PROVIDER=openrouter` và `OPENROUTER_API_KEY` trong `.env` theo [.env.example](.env.example). Lệnh sau mở hội thoại với DeepSeek V4 Flash và tra cứu bằng BM25 kết hợp BGE-M3.

```bash
uv run --env-file .env flight-baggage-agent
```

Dùng `--text` để hỏi một câu. Thêm `--chat` để tiếp tục sau câu đầu, `/reset` để bắt đầu lại và `/exit` để thoát.

```bash
uv run --env-file .env flight-baggage-agent --diagnostic \
  --text 'Mình bay Vietjet từ Hà Nội vào Đà Nẵng, mang bánh mì lên ăn được không?'
```

Để hỏi kèm ảnh JPEG, PNG hoặc WebP, thêm `--image` cho từng ảnh. Trong phiên chat, gõ `/image đường-dẫn-ảnh` trước câu hỏi tiếp theo.

```bash
uv run --env-file .env flight-baggage-agent --chat \
  --image "nhãn pin.jpg" --text 'Cục pin này để trong vali ký gửi được không?'
```

Với cấu hình OpenRouter mặc định, agent dùng DeepSeek V4.1 Flash khi có ảnh trong câu hỏi hoặc lịch sử. Có thể chọn model nhận ảnh khác bằng `LLM_VISION_MODEL`. Mỗi lần gọi model đều gửi lại ảnh gốc còn trong ngữ cảnh, nên một câu hỏi có thể phát sinh phí xử lý ảnh nhiều lần. Phiên giữ tối đa 5 lượt trước. `/reset` xóa lịch sử và ảnh chờ gửi. BGE-M3 chỉ nhận văn bản. Diagnostic ghi số ảnh và có thể chứa chi tiết model đọc được từ ảnh.

Lệnh chính mặc định [nghiên cứu song song](human-doc/nhan-domain/parallel-research.md). Agent tra cứu và lọc một lần, đọc tài liệu theo từng vấn đề, rồi đối chiếu các căn cứ với đoạn gốc và trả lời. Mỗi lượt hành khách có tối đa 12 lần gọi model. `--no-request-limit` bỏ giới hạn này và có thể làm tăng phí API. `--diagnostic` ghi diễn biến ra stderr. Chỉ dùng với dữ liệu thử.

Chọn [luồng đối chứng](human-doc/nhan-domain/single-agent.md) bằng `--pipeline single`. Các lệnh trong `scripts/dev/` vẫn dùng `single` nếu không chỉ định luồng. Cả hai luồng hiển thị phản hồi thử nghiệm của model theo mặc định. Thêm `--strict` để kiểm tra cấu trúc và trích dẫn.

| Dịch vụ | Biến môi trường | Tra cứu mặc định của lệnh chính |
| --- | --- | --- |
| OpenRouter | `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY`, tùy chọn `LLM_MODEL` | BM25 và BGE-M3 |
| Gemini | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, tùy chọn `GEMINI_AGENT_MODEL` | BM25 và embedding Gemini |

Dùng `--backend bm25` để tra cứu tại máy. Agent vẫn gọi API của model đã chọn. Xem trước [bộ so sánh câu trả lời](data/eval/domain/answer-comparison-v1.json) bằng `uv run python scripts/dev/compare_answers.py` mà không gọi API.

Xem [cách chạy 30 câu độc lập và đọc kết quả](human-doc/nhan-domain/single-agent.md#chạy-30-câu-độc-lập). Lệnh `./scripts/dev/bench.sh --dry-run` kiểm tra cấu hình tại máy. Bỏ `--dry-run` để gọi API thật.

| Hạng mục | Trạng thái |
| --- | --- |
| Phạm vi nghiệp vụ và bốn chức năng cốt lõi | Đã có bản kế hoạch ban đầu |
| Schema nội bộ, đầu vào và kiến trúc nghiệp vụ | Đã mô tả ở mức kế hoạch |
| Tài liệu Registry, Identity và Broker | Đã tập hợp vào `human-doc/` |
| Phân công bốn thành viên | Đã tạo tài liệu chung và hướng dẫn riêng |
| Mã nguồn Agent và ứng dụng | Có luồng thử nghiệm từ câu hỏi đến câu trả lời kèm nguồn trên dòng lệnh |
| Kho dữ liệu và chỉ mục tra cứu | Đã có chỉ mục BM25, BGE-M3 và Gemini. Nguồn nghiệp vụ còn chờ xác minh |
| Kết nối staging với Registry, Identity và Broker | Chưa triển khai và chưa nghiệm thu |

## Chức năng mục tiêu

Agent cần hỗ trợ bốn nghiệp vụ:

1. Kiểm tra một vật trong hành lý xách tay.
2. Kiểm tra một vật trong hành lý ký gửi.
3. Kiểm tra toàn bộ hành lý xách tay.
4. Kiểm tra toàn bộ hành lý ký gửi.

Kết quả phải nêu được kết luận, điều kiện áp dụng, thông tin còn thiếu, hành động đề xuất và nguồn dùng để đưa ra kết luận.

## Cấu trúc repo

```text
.
├── AGENTS.md
├── .agents/
├── apps/
│   ├── api/
│   ├── worker/
│   └── web/
├── human-doc/
│   ├── nhan-domain/
│   ├── huy-data/
│   ├── manh-system/
│   └── hue-app/
├── src/
│   └── flight_baggage_agent/
│       ├── domain/
│       ├── application/
│       ├── knowledge/
│       ├── interfaces/
│       └── infrastructure/
├── data/
│   ├── raw/
│   ├── processed/
│   ├── indexes/
│   └── eval/
├── contracts/
├── configs/
├── scripts/
├── ops/
└── tests/
```

`human-doc/` chứa tài liệu chung trực tiếp ở thư mục gốc và tài liệu giao việc riêng trong bốn thư mục thành viên. Tên file và thư mục dùng tiếng Anh; nội dung tài liệu viết bằng tiếng Việt.

## Thứ tự đọc đề xuất

1. `human-doc/project-overview.md`
2. `human-doc/agent-specification.md`
3. `human-doc/system-architecture.md`
4. `human-doc/source-structure.md`
5. `human-doc/ownership-guide.md`
6. `human-doc/integration-guide.md`
7. `human-doc/technical-conventions.md`
8. `human-doc/workflow.md`
9. `human-doc/testing-and-acceptance.md`
10. Tài liệu trong thư mục giao việc của từng thành viên, đặc biệt là `access-scope.md`.

## Quy tắc bảo mật

- Không commit Join Token, ownership credential, Identity client secret, JWT hoặc header `Authorization`.
- Không đưa secret vào log, ảnh chụp, issue hoặc tài liệu bàn giao.
- Chỉ dùng `.env.example` làm mẫu. Giá trị thật phải nằm ngoài Git.
- Luồng Broker có xác thực phải dùng HTTPS. URL HTTP trong tài liệu Broker cũ chỉ có giá trị tham khảo cho bản chưa bật Auth.

## Bắt đầu đóng góp

Mỗi thành viên đọc `human-doc/assignment-announcement.md`, sau đó đọc tài liệu trong thư mục được giao. Trước khi viết mã, nhóm cần thống nhất Agent ID, capability, hợp đồng message và URL HTTPS của Broker staging.
