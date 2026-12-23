# Agent kiểm tra hành lý

Một LLM đọc câu hỏi gốc, tự chọn công cụ, đọc các kết quả rồi viết câu trả lời hoàn chỉnh bằng tiếng Việt. Ứng dụng giữ ngữ cảnh cho đến khi kết thúc lượt. Mỗi câu hỏi có thể cần nhiều lần gọi cùng một model.

## Hỏi một câu

Chạy từ thư mục gốc. Có thể đặt khóa và tên model trong `.env` rồi chạy `uv run --env-file .env python ...`. Giữ khóa bên ngoài Git.

Mặc định, `inspect_retrieval.py` với `--answer` hoặc `--chat` và phương án `agent` của `compare_answers.py` hiển thị bản thử nghiệm. Model có thể trả lời trực tiếp, kể cả khi thiếu nguồn hoặc sai định dạng trích dẫn. Chỉ các mã khớp tài liệu đã truy xuất mới có liên kết trong phần nguồn đối chiếu. Đọc lại bản gốc trước khi dùng kết quả để tư vấn.

Thêm `--strict` để yêu cầu model kết thúc qua `finish` và bật kiểm tra đầu ra. Khi gọi `BaggageAgent` trực tiếp từ mã ứng dụng, chế độ này vẫn bật mặc định.

### OpenRouter

Sau khi đặt `OPENROUTER_API_KEY`, chạy lệnh sau để hỏi một câu.

```bash
export LLM_PROVIDER=openrouter
export LLM_MODEL=deepseek/deepseek-v4-flash

uv run python scripts/dev/inspect_retrieval.py --answer --top-k 3 \
  --text 'Tôi muốn xách tay máy ảnh và hai pin rời, cần kiểm tra những gì?'
```

Đổi `LLM_MODEL` theo mã model trên OpenRouter. Nếu bỏ trống, Agent dùng [DeepSeek V4 Flash](https://openrouter.ai/deepseek/deepseek-v4-flash). Model cần hỗ trợ [gọi công cụ](https://openrouter.ai/docs/guides/features/tool-calling). Trong chế độ thử, Agent dùng `tool_choice=auto` và chuyển sang `none` ở lượt cuối để nhận văn bản. Chế độ `--strict` dùng `required`. Adapter tắt chế độ suy luận của DeepSeek V4 để tương thích với [yêu cầu gọi công cụ bắt buộc](https://api-docs.deepseek.com/api/create-chat-completion). Ứng dụng không tự gửi lại yêu cầu lỗi hoặc đổi model.

Thêm `--trace` với dữ liệu thử để xem số lượt gọi, token và `cost_usd` của từng câu hỏi. Đây là tổng [chi phí OpenRouter báo](https://openrouter.ai/docs/cookbook/administration/usage-accounting) qua các lượt sinh của câu đó. Nếu thiếu chi phí ở bất kỳ lượt nào, giá trị là `null`. Chi phí dịch vụ tìm web và embedding bên ngoài được tính riêng.

### Gemini

Đặt `LLM_PROVIDER=gemini` hoặc bỏ biến này để quay về Gemini. Cần `GEMINI_API_KEY` và model hỗ trợ [gọi hàm của Gemini](https://ai.google.dev/gemini-api/docs/function-calling). Ứng dụng ưu tiên `GEMINI_AGENT_MODEL`, sau đó là `GEMINI_ANSWER_MODEL` và cuối cùng là model mặc định của bộ trả lời.

### Tra cứu tài liệu

`--backend bm25` tìm tại máy và là mặc định khi dùng OpenRouter. `--backend gemini` kết hợp BM25 với embedding Gemini và là mặc định khi dùng Agent qua Gemini. Khi chọn cách tra cứu này, cần `GEMINI_API_KEY` kể cả khi model trả lời chạy trên OpenRouter. Mỗi truy vấn chưa có trong bộ nhớ đệm có thể cần một lượt embedding riêng. `--top-k` tính riêng cho từng truy vấn.

## Giữ hành lý giữa các câu hỏi

```bash
uv run python scripts/dev/inspect_retrieval.py --chat --backend bm25 \
  --flight tests/fixtures/retrieval/sample_trip.json
```

Ví dụ dùng hạn mức giả định trong tệp hành trình thử.

> Tôi có hai kiện ký gửi A nặng 25 kg và B nặng 15 kg. Hãy lưu lại rồi tính cần chuyển ít nhất bao nhiêu kg.

> Tôi vừa chuyển 2 kg từ A sang B. Cập nhật và tính lại giúp tôi.

Phiên giữ danh sách kiện và năm lượt hội thoại gần nhất trong bộ nhớ. Dùng `/reset` để xóa lịch sử và hành lý, giữ hành trình ban đầu. Dùng `/exit` để thoát. Nếu không có `--flight`, Agent chỉ có thông tin người dùng kể trong hội thoại. Tệp dùng cấu trúc `Trip` của dự án. Hiện chưa có kết nối đến hệ thống đặt vé. Tệp mẫu dùng `purchased_allowance` cho số kiện và hạn mức ký gửi. Hãng bán vé và hãng khai thác được lưu riêng.

## Các công cụ và giới hạn

| Công cụ | Dữ liệu và hành vi |
| --- | --- |
| `search_knowledge` | Tra cụm từ do Agent chọn theo từng loại hành lý. Ràng buộc theo hãng khai thác, chặng, ngày và quốc gia nếu đã biết. Gắn mã S cho đoạn được phép chia sẻ. |
| `read_document` | Đọc các đoạn liền trước và sau trong cùng tài liệu. Giữ phạm vi của truy vấn gốc. |
| `get_flight_context` | Đọc hành trình từ hồ sơ ứng dụng cung cấp. |
| `get_baggage`, `update_baggage` | Đọc, thêm, sửa hoặc xóa theo tên kiện duy nhất trong phiên. Đổi đồ bên trong mà chưa có số cân mới sẽ xóa số cân cũ. |
| `calculate_baggage` | So số kiện, tổng và từng kiện, tổng ba chiều hoặc các chiều từ lớn đến nhỏ khi có đủ thông tin. Tính mức chuyển tối thiểu theo khối lượng nếu có thể chia đồ. Không giả định vật cụ thể nào chuyển được. |
| `search_web` | Chỉ bật bằng `--web` cùng `BRAVE_SEARCH_API_KEY`. Gửi từ khóa đến [Brave Search](https://api-dashboard.search.brave.com/documentation/services/web-search), chỉ giữ trích đoạn trên các tên miền chính thức trong danh sách cho phép. Tối đa một lần mỗi câu, có thể phát sinh chi phí riêng. |
| `finish` | Chỉ có khi bật `--strict`. Gửi lời văn hoàn chỉnh hoặc một câu hỏi làm rõ. Ứng dụng kiểm tra mã dẫn nguồn của lượt hiện tại và gắn thông tin tài liệu. |

Năm [hướng dẫn nghiệp vụ](../../src/flight_baggage_agent/application/skills/guides/) được nạp theo lựa chọn của model cùng kết quả tra cứu hoặc tính toán. Mỗi hướng dẫn chỉ xuất hiện một lần trong lượt. Chỉ dẫn chung nằm ở [agent.md](../../src/flight_baggage_agent/application/skills/agent.md).

Một yêu cầu được phép dùng tối đa bốn lượt sinh theo mặc định. Với `inspect_retrieval.py`, có thể thay đổi bằng `--max-requests` với số nguyên dương. Chế độ `--strict` cho phép tối đa 8 lượt. Ở chế độ thử, model có thể trả lời sớm. Nếu đến lượt cuối, Agent yêu cầu trả lời bằng văn bản từ dữ liệu hiện có. Đặt `--max-requests 1` ở chế độ thử sẽ bỏ qua tra cứu công cụ. Bộ điều phối giới hạn tám truy vấn trong kho, 16 thao tác kể cả kết thúc, 40 đoạn và 60.000 ký tự trích đoạn. Nhiều công cụ có thể dùng chung một lượt sinh. Ứng dụng thực thi chúng theo thứ tự nhận được. Nếu hết ngân sách hoặc API báo lỗi, các thay đổi tạm của câu đó không được ghi vào phiên.

## Đọc kết quả và chẩn đoán

Dùng `--trace` để xem chỉ dẫn, mô tả công cụ, câu hỏi, tham số, kết quả từng bước và thống kê yêu cầu ở luồng lỗi chuẩn. Không lưu mặc định. Dữ liệu có thể chứa nội dung câu hỏi, hành lý và trích đoạn. Chỉ dùng dữ liệu thử. Tránh dùng thông tin định danh, vé thật, mã đặt chỗ và tệp trace trong Git. Một số dạng định danh được che tự động nhưng bộ lọc không nhận biết mọi dữ liệu cá nhân.

Chỉ các tài liệu được phép chia sẻ và phù hợp bộ lọc mới vào ngữ cảnh. Khi bật `--strict`, mã dẫn nguồn phải trỏ đến đoạn đã trả về trong lượt hiện tại. Kết quả web và tài liệu chờ xác minh chỉ mang tính tham khảo. Người kiểm thử vẫn cần đọc điều khoản để xác nhận lời giải thích phù hợp, nhất là khi có ngoại lệ hoặc xung đột. Kiểm tra danh sách vật dựa trên dữ liệu đã chuyển vào phép tính và tên vật model báo đã xét. Hệ thống chưa chứng minh được rằng model đã nhận diện đủ mọi vật trong câu tự do.

## Đối chiếu bốn phương án

Lệnh xem trước hiển thị mười câu hỏi và tiêu chí nhận xét mà không gọi API.

```bash
uv run python scripts/dev/compare_answers.py
```

Với Gemini, lệnh sau sử dụng quota và chạy bốn phương án cho tình huống `weight`. Có thể thêm nhiều cờ `--case` và giới hạn phương án bằng `--mode`. Dùng cùng backend và cùng số kết quả cho hai luồng có kho nội bộ.

```bash
uv run python scripts/dev/compare_answers.py --live --case weight --backend bm25
```

| Phương án | Cách chạy |
| --- | --- |
| `plain` | Gemini chỉ nhận câu hỏi. |
| `google` | Gemini có công cụ [Google Search](https://ai.google.dev/gemini-api/docs/google-search). Đối chiếu liên kết được trả về. Đây là phép thử qua API, có thể khác giao diện Google Search. |
| `legacy` | Luồng ba model có cấu hình riêng, cũng có thể chạy bằng `inspect_retrieval.py --answer --legacy --text ...`. |
| `agent` | Một model và các công cụ nội bộ. |

Với `LLM_PROVIDER=openrouter`, lệnh so sánh chỉ chạy chế độ `agent`. Dùng cùng câu hỏi và backend rồi thay `LLM_MODEL` để so sánh các model. Lệnh sau gọi API thật.

```bash
uv run python scripts/dev/compare_answers.py --live --mode agent --case weight --backend bm25
```

Báo cáo in câu trả lời, model, số lượt sinh, lượt embedding, token do dịch vụ báo và thời gian thực thi sau khâu nạp chỉ mục. Không quy đổi token thành tiền. Khi so sánh kiến trúc, đặt cùng model cho các biến môi trường nếu model hỗ trợ tất cả chế độ. Đọc nguồn gốc rồi chấm tay từng tiêu chí từ 0 đến 2 tương ứng với sai hoặc thiếu, đáp ứng một phần và đáp ứng đầy đủ. Lưu riêng lỗi nghiêm trọng như kết luận trái nguồn. Các tiêu chí tham chiếu chỉ hiện cho người chấm.

Các bước cần model trong luồng cũ vẫn dùng Gemini. Các lệnh `inspect_input.py`, `--replay`, `--input-reply`, dữ liệu đã chuẩn hóa và lệnh chỉ xem kế hoạch truy xuất vẫn phục vụ phân tích từng bước của luồng cũ.

## Chạy 30 câu độc lập

Từ thư mục gốc, chạy `./scripts/dev/bench.sh --dry-run` để kiểm tra cấu hình và chỉ mục tại máy. Script đọc `.env` nếu có. Mỗi dòng trong [bộ 30 câu](../../data/eval/domain/independent-baggage-questions-30.txt) mở một phiên mới. Lệnh dưới đây gọi API thật và sử dụng hạn mức của model đã chọn.

```bash
./scripts/dev/bench.sh
```

Mặc định, Agent chạy ở chế độ thử nghiệm, tìm tối đa ba đoạn cho mỗi truy vấn BM25 và gọi model tối đa bốn lần mỗi câu. Dùng `--limit 1` để chỉ chạy câu đầu. Mỗi lần chạy mới tạo một thư mục riêng trong `tmp/bench/`. Đừng đặt dữ liệu hành khách thật vào bộ câu hỏi vì thư mục kết quả lưu nguyên văn tệp đầu vào.

Muốn so sánh, chọn `--backend both`. Cùng một model trả lời từng câu hai lần, một lần với BM25 và một lần với BM25 kết hợp embedding Gemini. Tổng cộng có 60 phiên. Chọn `--backend gemini` để chỉ chạy phương án kết hợp. Cả hai lựa chọn đều cần thêm `GEMINI_API_KEY` nếu dùng OpenRouter. Model tự chọn truy vấn ở từng phiên, nên hai lần có thể dùng từ khóa khác nhau. Kiểm tra cả truy vấn và mục `bm25_fallback` trước khi so sánh kết quả.

| Tệp | Cách đọc |
| --- | --- |
| `report.md` | Đọc từng câu, câu trả lời, truy vấn và nguồn. Nếu bộ lọc thay đổi câu gửi cho model, báo cáo hiển thị cả hai bản. |
| `manifest.json` và `questions.txt` | Xác định cấu hình, phiên bản mã nguồn, dấu kiểm tra dữ liệu và bộ câu hỏi gốc. |
| `results.jsonl` | Mỗi dòng là kết quả mới nhất của một câu trên một phương án tra cứu. Đối chiếu mã nguồn trong câu trả lời với các đoạn đã hiện cho model qua `shown`. |
| `summary.json` và `attempts.csv` | Xem tổng và từng lần thử, kể cả lần lỗi. Chi phí chỉ cộng số liệu tạo câu trả lời mà dịch vụ đã báo. Xem `cost_complete` và `token_usage_complete` để nhận biết số liệu thiếu. |
| `01/bm25/try-001/trace.jsonl` | Đọc theo thời gian từ chỉ dẫn, công cụ, nội dung gửi từng lượt đến truy vấn, điểm xếp hạng, đoạn thực sự trả cho model, số liệu sử dụng và lỗi. Tệp `result.json` cùng thư mục giữ kết quả của lần thử đó. |

Khi chạy dở, dùng `./scripts/dev/bench.sh --resume đường-dẫn-thư-mục-lần-chạy` theo lệnh in ở cuối. Script bỏ qua câu đã trả lời, thử lại câu lỗi và giữ các lần thử trước. Nếu dịch vụ tạo câu trả lời báo lỗi 401, 402, 403, 404 hoặc 429, script dừng để người chạy kiểm tra cấu hình hoặc hạn mức. Số câu đã trả lời chỉ đo mức hoàn thành. Bộ câu hỏi chưa kèm đáp án chuẩn để chấm độ chính xác.
