# Agent kiểm tra hành lý

Một LLM đọc câu hỏi gốc, tự chọn công cụ, đọc các kết quả rồi viết câu trả lời hoàn chỉnh bằng tiếng Việt. Khi dùng cùng một phiên, Agent có thể đọc lại các đoạn gốc từ những lượt trước. Mỗi câu hỏi có thể cần nhiều lần gọi cùng một model.

Tài liệu này mô tả luồng `--pipeline single`, mặc định của các công cụ trong `scripts/dev/`. Lệnh chính `flight-baggage-agent` mặc định dùng `parallel`. Xem [nghiên cứu song song](parallel-research.md) để đối chiếu từng vấn đề bằng cùng một model.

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

Đổi `LLM_MODEL` theo mã model trên OpenRouter. Nếu bỏ trống, Agent dùng [DeepSeek V4 Flash](https://openrouter.ai/deepseek/deepseek-v4-flash). Model cần hỗ trợ [gọi công cụ](https://openrouter.ai/docs/guides/features/tool-calling). Trong chế độ thử, DeepSeek V4 Flash dùng reasoning mức `high` khi còn quyền gọi công cụ (`tool_choice=auto`). Nếu model trả lời sớm, lượt đó vẫn dùng mức `high`. Khi đến lượt tổng hợp bắt buộc, Agent tắt reasoning cho model này và yêu cầu trả lời bằng văn bản. Chế độ `--strict` dùng `required`. Adapter tắt chế độ suy luận của DeepSeek V4 để tương thích với [yêu cầu gọi công cụ bắt buộc](https://api-docs.deepseek.com/api/create-chat-completion). Ứng dụng không tự gửi lại yêu cầu lỗi hoặc đổi model.

Thêm `--trace` với dữ liệu thử để xem số lượt gọi, token và `cost_usd` của từng câu hỏi. Đây là tổng [chi phí OpenRouter báo](https://openrouter.ai/docs/cookbook/administration/usage-accounting) qua các lượt sinh của câu đó. Nếu thiếu chi phí ở bất kỳ lượt nào, giá trị là `null`. Chi phí dịch vụ tìm web và embedding bên ngoài được tính riêng.

### Gemini

Đặt `LLM_PROVIDER=gemini` hoặc bỏ biến này để quay về Gemini. Cần `GEMINI_API_KEY` và model hỗ trợ [gọi hàm của Gemini](https://ai.google.dev/gemini-api/docs/function-calling). Ứng dụng ưu tiên `GEMINI_AGENT_MODEL`, sau đó là `GEMINI_ANSWER_MODEL` và cuối cùng là model mặc định của bộ trả lời.

### Tra cứu tài liệu

`--backend bm25` tìm tại máy và là mặc định khi dùng OpenRouter. `--backend gemini` kết hợp BM25 với embedding Gemini và là mặc định khi dùng Agent qua Gemini. Khi chọn cách tra cứu này, cần `GEMINI_API_KEY` kể cả khi model trả lời chạy trên OpenRouter. Mỗi truy vấn chưa có trong bộ nhớ đệm có thể cần một lượt embedding riêng. Ở chế độ `baseline`, `--top-k` tính riêng cho từng truy vấn.

Mỗi truy vấn phải là một câu hoàn chỉnh, đủ nghĩa khi đọc riêng. Nêu rõ đối tượng, hành động và điều kiện cần kiểm chứng. Có thể dùng từ đồng nghĩa hoặc tên loại vật phẩm trong các câu khác nhau. Các câu trùng nhau với cùng bộ lọc chỉ tính một lần trong ngân sách tám truy vấn mỗi câu hỏi.

### Câu gốc, Ontology và Doc2Query

Với `single`, CLI và lượt benchmark mới mặc định dùng `v4` cho backend OpenRouter, `v2` cho BM25 hoặc Gemini. Khi chạy tiếp bằng `--resume`, benchmark giữ cấu hình đã lưu. Dùng `--retrieval baseline` để đối chứng với cách chỉ tìm theo câu Agent gửi.

| `--retrieval` | Thành phần bổ sung so với dòng trước |
| --- | --- |
| `baseline` | Tìm theo câu Agent gửi |
| `v1` | Thêm lời hành khách sau khi che dữ liệu định danh, một lần khi Agent bắt đầu tìm trong lượt hỏi |
| `v2` | Tìm và mở rộng theo cây vật phẩm, cây nghiệp vụ |
| `v3` | Dùng BGE-M3 đối chiếu với các câu đại diện của từng nút |
| `v4` | Thêm gợi ý Doc2Query từ các nút nghiệp vụ đã chọn |

Từ `v1`, mỗi lần tìm trả tối đa `--top-k` đoạn sau khi gộp và lọc theo phạm vi. Ba nhóm gồm câu gốc, câu Agent và câu mở rộng. Mỗi nhóm chỉ đóng góp thứ hạng tốt nhất cho mỗi đoạn. Các câu tự động thêm không chiếm ngân sách tám truy vấn của Agent.

Khi hệ thống mở rộng truy vấn tại chỉ mục, câu đại diện của vật phẩm giúp xếp hạng các nút. Để dùng câu đó làm truy vấn mở rộng, hệ thống kiểm tra cả dấu hiệu nghiệp vụ đã nhận diện trong đầu vào. Cách nói gián tiếp có thể chưa khớp tên hoặc từ đồng nghĩa. Tìm kiếm trực tiếp vẫn chạy độc lập. Chỉ đoạn gốc được cấp mã trích dẫn.

Khi mở rộng truy vấn tự động, `--nodes-per-axis 3` giới hạn riêng từng cây. Mỗi đường dẫn từ gốc đến nút được chọn tính một lần. `--expansions 3` giới hạn truy vấn mở rộng và `--hints 3` giới hạn câu gợi ý. Dùng `--trace` để xem nguồn gốc của từng truy vấn. Có thể tắt riêng bằng `--no-original`, `--no-ontology`, `--no-doc2query` hoặc `--no-suggestions`.

Chạy `uv run python scripts/data/build_semantic_indexes.py` để kiểm tra cây tại máy. Khi dữ liệu thay đổi, dùng `uv run --env-file .env python scripts/data/build_semantic_indexes.py --embed` để cập nhật vector BGE-M3 qua OpenRouter. Dịch vụ có tính phí.

### Tra cứu theo câu hỏi

Khi bật Ontology, model thấy cây vật phẩm và nghiệp vụ của capability đang dùng. [Skill tra cứu](../../src/flight_baggage_agent/application/skills/guides/ontology-research.md) hướng dẫn model phân nhóm theo công dụng và đặc tính khách đã nêu. Nếu cây thiếu tên riêng, model có thể chọn một nhóm cha. Nếu cả nhóm cũng chưa có, model gửi `nodes` rỗng và mô tả nhóm trong `group`. Mô tả này chỉ dùng cho lượt hỏi hiện tại. Nếu chỉ cần tính toán hoặc hỏi lại, model có thể bỏ qua tra cứu.

Trước khi viết truy vấn, model trích phần lời khách nêu điều cần xác minh. Mỗi câu hỏi phải đọc được độc lập và giữ đúng yêu cầu đó. Nếu khách chỉ bổ sung số đo, model dùng lại yêu cầu đang làm rõ từ lượt trước. Hướng dẫn này tiếp tục áp dụng khi tra thêm sau khi ẩn cây.

Ví dụ, khách hỏi “Tôi muốn mang cây đàn nyckelharpa dài 80 cm lên khoang. Tôi có cần mua thêm ghế cho đàn không?”. Model có thể chọn *Nhạc cụ dây* và *Vận chuyển trên ghế riêng*. Cả hai câu trong lần gọi `research` đều cần làm rõ việc mua ghế có bắt buộc hay không.

| Câu hỏi | Ví dụ |
| --- | --- |
| Tổng quát | Khi nào hành khách cần mua thêm ghế để mang nhạc cụ dây lên khoang? |
| Cụ thể | Tôi có cần mua thêm ghế để mang đàn nyckelharpa dài 80 cm lên khoang không? |

Khi có nhiều vấn đề, model gửi từng cặp cùng nhánh tương ứng trong một phản hồi. Ngay sau khi chọn nhánh thành công, hệ thống gỡ cây và các trường chọn nút khỏi các lần gọi model còn lại của lượt hỏi. Mỗi kết quả giữ đường dẫn đã chọn, nhóm tự mô tả nếu có và gợi ý của nút nghiệp vụ đã chọn nếu bật. Khi tổng hợp ở lượt cuối, hệ thống chỉ giữ đường dẫn và nhóm bên cạnh dữ kiện và đoạn tài liệu. Tin nhắn tiếp theo của hành khách bắt đầu một lượt chọn mới.

Cây làm tăng số token đầu vào ở bước chọn nhóm. Việc chọn và lập truy vấn diễn ra trong cùng lần gọi model. Với backend có embedding, lần tìm đầu có thể cần ba lượt mã hóa riêng cho câu gốc và hai câu của model. Nếu có kết quả phù hợp phạm vi cho câu cụ thể, hệ thống dành một vị trí cho đoạn đứng đầu của câu đó. Dùng `--diagnostic` để xem đường dẫn, nhóm suy ra và cặp câu hỏi. Chỉ đoạn gốc trong kho mới có thể làm căn cứ cho kết quả tra cứu này.

Hệ thống chuẩn hóa cách ghi như CO₂ và CO2, giữ số đo và tách tên hãng trùng bộ lọc ra khỏi câu khi có thể. BGE-M3 nhận câu hỏi đã xử lý. BM25 dùng thêm tên gọi trong danh mục khi khớp đủ tin cậy. Cả hai chỉ tìm trong phạm vi đã lọc.

Các câu hỏi trong một lần gọi dùng chung bộ lọc. Nếu không tìm thấy dấu hiệu ngày trong lời hành khách, `research` bỏ qua ngày do model tự điền và vẫn dùng ngày có trong hồ sơ chuyến bay nếu có. Khi nơi xuất phát và nơi nhập cảnh có quy định riêng, cần tra cứu riêng từng phạm vi. Nếu đã có thông tin chặng bay, hệ thống đối chiếu với nước đến cho phạm vi nhập cảnh và nước đi cho quy định vận chuyển.

Để đối chứng với công cụ cũ, dùng `--search-tool search_knowledge`. Mỗi lần model chỉ nhận một công cụ tìm kiếm trong kho. Cấu hình `--retrieval` độc lập với lựa chọn này. Bench lưu lựa chọn trong `manifest.json` và giữ lại khi chạy tiếp.

```bash
uv run --env-file .env python scripts/dev/inspect_retrieval.py \
  --answer --pipeline single --diagnostic --backend openrouter --search-tool research --top-k 3 \
  --text 'Tôi bay Vietjet và muốn mang bánh mì lên ăn, có được không?'
```

### Xếp hạng lại qua OpenRouter

Mặc định tắt. Với Agent dùng `--backend openrouter`, đặt `RERANK_ENABLED=true` trong `.env` để gửi từng câu hỏi đã xử lý cùng tối đa `RERANK_CANDIDATES` đoạn công khai đã qua bộ lọc cho `RERANK_MODEL`. Mặc định là 20 đoạn và `cohere/rerank-5-fast`. Dịch vụ tính phí riêng. Kết quả cuối giữ tối đa `--top-k` đoạn cho mỗi câu hỏi. Nếu dịch vụ lỗi hoặc trả thiếu đoạn, hệ thống giữ thứ tự ban đầu.

Trong kết quả bench, `score` là điểm tìm kiếm gốc và `rerank_score` là điểm xếp hạng lại. Xem `rerank_failures`, `rerank_cost_usd` và `rerank_unknown_cost` để phân biệt chi phí đã ghi nhận với số lượt thiếu thông tin phí. Khi chạy tiếp, giữ nguyên cấu hình xếp hạng.

### Đối chiếu cách trình bày kết quả

Dùng hai tùy chọn độc lập với `inspect_retrieval.py`, `bench.sh` hoặc chế độ `agent` của `compare_answers.py`.

| Tùy chọn | Mặc định | Tác dụng |
| --- | --- | --- |
| `--compact-results` hoặc `--no-compact-results` | Tắt | Rút gọn thông tin kỹ thuật gửi model. Giữ nguyên văn, phạm vi áp dụng, cảnh báo và mã đọc tiếp. |
| `--document-context` hoặc `--no-document-context` | Bật | Kèm tóm tắt của tài liệu và đề mục khi trả đoạn. Mỗi nhóm kết quả chỉ kèm một bản cho mỗi mã. |

Để so sánh hai cách trình bày, giữ nguyên cờ ngữ cảnh và thay đổi cờ rút gọn. Trong trace, `input` giữ đủ dữ liệu để đối chiếu và `model_input` ghi bản gửi model khi đã rút gọn. Bench lưu cả hai lựa chọn trong `manifest.json`.

## Giữ hội thoại, hành lý và tài liệu giữa các câu hỏi

```bash
uv run python scripts/dev/inspect_retrieval.py --chat --backend bm25 \
  --flight tests/fixtures/retrieval/sample_trip.json
```

Ví dụ dùng hạn mức giả định trong tệp hành trình thử.

> Tôi có hai kiện ký gửi A nặng 25 kg và B nặng 15 kg. Hãy lưu lại rồi tính cần chuyển ít nhất bao nhiêu kg.

> Tôi vừa chuyển 2 kg từ A sang B. Cập nhật và tính lại giúp tôi.

Trong chế độ `--chat`, phiên giữ danh sách kiện, năm lượt hội thoại gần nhất và các mã tra cứu tài liệu trong bộ nhớ. Chạy lệnh mới sẽ mở phiên mới. Mỗi lượt được gửi theo đúng vai hành khách và trợ lý. Dùng `/reset` để xóa lịch sử, mã tài liệu và hành lý, giữ hành trình ban đầu. Dùng `/exit` để thoát. Nếu không có `--flight`, Agent chỉ có thông tin người dùng kể trong hội thoại. Tệp dùng cấu trúc `Trip` của dự án. Hiện chưa có kết nối đến hệ thống đặt vé. Tệp mẫu dùng `purchased_allowance` cho số kiện và hạn mức ký gửi. Hãng bán vé và hãng khai thác được lưu riêng.

## Các công cụ và giới hạn

| Công cụ | Dữ liệu và hành vi |
| --- | --- |
| `research` | Với Ontology, gửi hai câu độc lập theo thứ tự tổng quát, cụ thể. Khi cây còn hiển thị, chọn tối đa 8 số nút trong `nodes` và dùng `group` nếu cần mô tả nhóm mới. Khi tắt Ontology từ cấu hình, gửi 1–8 câu trong `questions`. Mỗi câu tối đa 512 ký tự. |
| `search_knowledge` | Nhận danh sách `queries` gồm 1–8 câu hoàn chỉnh, tìm trên cả ba cấp và gộp các đoạn trùng nhau. Lọc theo dữ kiện đã biết và chọn chặng khi có nhiều chặng. |
| `read(refs=["D1"])` | Tóm tắt tài liệu và mục lục kèm mã H của từng đề mục. |
| `read(refs=["H2"])` | Tóm tắt đề mục, mã C và tóm tắt từng đoạn. |
| `read(refs=["C3"])` | Nguyên văn đoạn được chọn, trường `citation` và tóm tắt đoạn ngay trước và sau nếu có. |
| `get_flight_context` | Chỉ hiện khi hồ sơ chuyến bay có hãng, loại hành trình hoặc ít nhất một chặng. |
| `get_baggage` | Đọc các kiện đã lưu. Chỉ hiện khi phiên còn ít nhất một kiện. |
| `update_baggage` | Thêm, sửa hoặc xóa theo tên kiện duy nhất trong phiên. Đổi đồ bên trong mà chưa có số cân mới sẽ xóa số cân cũ. |
| `calculate_baggage` | So số kiện, tổng và từng kiện, tổng ba chiều hoặc các chiều từ lớn đến nhỏ khi có đủ thông tin. Tính mức chuyển tối thiểu theo khối lượng nếu có thể chia đồ. Không giả định vật cụ thể nào chuyển được. |
| `search_web` | Chỉ bật bằng `--web` cùng `BRAVE_SEARCH_API_KEY`. Gửi từ khóa đến [Brave Search](https://api-dashboard.search.brave.com/documentation/services/web-search), chỉ giữ trích đoạn trên các tên miền chính thức trong danh sách cho phép. Tối đa một lần mỗi câu, có thể phát sinh chi phí riêng. |
| `finish` | Chỉ có khi bật `--strict`. Gửi lời văn hoàn chỉnh hoặc một câu hỏi làm rõ. Ứng dụng kiểm tra mã dẫn nguồn đang có trong ngữ cảnh và gắn thông tin tài liệu. |

Mỗi câu hỏi có ngân sách 8 truy vấn mới. Công cụ thực hiện theo thứ tự nhận, dùng lại kết quả cũ khi cả câu và bộ lọc trùng nhau. Nếu ngân sách còn lại không đủ cho cả cặp, hệ thống bỏ qua cặp đó và báo trong `skipped_queries`. Với bốn cặp hoàn toàn khác nhau, Agent dùng hết tám truy vấn. Tra danh mục không tính vào ngân sách này.

Khi khách trả lời câu hỏi làm rõ, ứng dụng mở lại các đoạn gốc trong kho theo mã đã lưu và kiểm tra phiên bản, quyền chia sẻ, phạm vi và hiệu lực. Mỗi đoạn chỉ xuất hiện nguyên văn một lần trong mỗi đầu vào. Nếu công cụ tìm lại đoạn đã có, nó trả mã `C` cũ kèm `already_shown`. Khi mọi đoạn tìm được hoặc đọc lại đều đã có trong ngữ cảnh, công cụ thông báo số đoạn khác nhau và cho biết không có nội dung mới. Agent vẫn có thể tra cứu tiếp. Đọc lại theo mã không dùng lượt tìm kiếm, nhưng nội dung vẫn tính vào số token đầu vào.

Ứng dụng xét năm lượt gần nhất, ưu tiên lượt mới, rồi đến đoạn được trích dẫn hoặc mở trực tiếp trong mỗi lượt. Tối đa 32 đoạn cũ và 45.000 ký tự được đưa vào lượt mới để dành chỗ tra cứu thêm. Việc tự động đưa lại một đoạn vào ngữ cảnh không kéo dài thời gian lưu. Kết quả web không được đưa lại. Khi dữ liệu `Trip` thay đổi, ứng dụng bỏ lựa chọn tài liệu cũ. Nếu hành khách chỉ đổi thông tin trong lời nhắn, Agent phải đối chiếu lại phạm vi áp dụng theo lời nhắn mới.

Công cụ `read` nhận danh sách `refs`. D, H, C được đánh số toàn kho theo từng loại. Khi trích dẫn, chép trường `citation` của đoạn gốc, ví dụ `[D12, tr. 4–5]`. Xem [cách tra cứu và đọc tài liệu](../huy-data/document-guides.md), [nguyên tắc hội thoại](../../src/flight_baggage_agent/application/skills/agent.md) và [nguyên tắc nghiên cứu](../../src/flight_baggage_agent/application/skills/research.md).

Mỗi tin nhắn của hành khách có tối đa 8 lượt gọi model theo mặc định, gồm cả lượt trả lời. Với `inspect_retrieval.py` và `bench.py`, có thể thay đổi bằng `--max-requests` với số nguyên dương. Chế độ `--strict` cho phép tối đa 8 lượt. Ở chế độ thử, model có thể trả lời sớm. Nếu đến lượt cuối, Agent yêu cầu trả lời bằng văn bản từ dữ liệu hiện có. Đặt `--max-requests 1` ở chế độ thử sẽ bỏ qua tra cứu công cụ. Bộ điều phối giới hạn tám truy vấn trong kho, 16 thao tác kể cả kết thúc, 40 đoạn và 60.000 ký tự trích đoạn. Nhiều công cụ có thể dùng chung một lượt sinh. Ứng dụng thực thi chúng theo thứ tự nhận được. Nếu hết ngân sách hoặc API báo lỗi, các thay đổi tạm của câu đó không được ghi vào phiên.

Ở lượt tổng hợp bắt buộc trong chế độ thử, cả OpenRouter và Gemini đều nhận lại nguyên tắc hội thoại và kiểm chứng nguồn, tối đa năm lượt hỏi đáp gần nhất, câu hỏi hiện tại và dữ liệu phiên. Mỗi đoạn gốc đã đọc còn trong ngữ cảnh xuất hiện một lần, kèm mã trích dẫn và cảnh báo nếu có. Agent giữ kết quả tính còn hiệu lực, tóm tắt và mục lục đã đọc, đồng thời bỏ hướng dẫn nghiên cứu, khai báo và lịch sử gọi công cụ.

## Đọc kết quả và chẩn đoán

Trong nhật ký `--trace`, xem `instructions` và `model_input` của lượt tổng hợp để đối chiếu chỉ dẫn, hội thoại và dữ liệu gửi model. Trường `input` vẫn lưu kết quả của bước trước để chẩn đoán khi có nhiều lượt.

Dùng `--trace` để xem chỉ dẫn, mô tả công cụ, câu hỏi, tham số, kết quả từng bước và thống kê yêu cầu ở luồng lỗi chuẩn. Không lưu mặc định. Dữ liệu có thể chứa nội dung câu hỏi, hành lý và trích đoạn. Chỉ dùng dữ liệu thử. Tránh dùng thông tin định danh, vé thật, mã đặt chỗ và tệp trace trong Git. Một số dạng định danh được che tự động nhưng bộ lọc không nhận biết mọi dữ liệu cá nhân.

Chỉ các tài liệu được phép chia sẻ và phù hợp bộ lọc mới vào ngữ cảnh. Khi bật `--strict`, mã dẫn nguồn phải trỏ đến đoạn gốc có trong đầu vào hiện tại, kể cả đoạn được mở lại từ phiên. Kết quả web và tài liệu chờ xác minh chỉ mang tính tham khảo. Người kiểm thử vẫn cần đọc điều khoản để xác nhận lời giải thích phù hợp, nhất là khi có ngoại lệ hoặc xung đột. Kiểm tra danh sách vật dựa trên dữ liệu đã chuyển vào phép tính và tên vật model báo đã xét. Hệ thống chưa chứng minh được rằng model đã nhận diện đủ mọi vật trong câu tự do.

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

Mặc định, Agent chạy ở chế độ thử nghiệm, tìm tối đa ba đoạn cho mỗi truy vấn BM25 và gọi model tối đa 8 lần mỗi câu. Dùng `--limit 1` để chỉ chạy câu đầu. Mỗi lần chạy mới tạo một thư mục riêng trong `tmp/bench/`. Đừng đặt dữ liệu hành khách thật vào bộ câu hỏi vì thư mục kết quả lưu nguyên văn tệp đầu vào.

Muốn so sánh, chọn `--backend both`. Cùng một model trả lời từng câu hai lần, một lần với BM25 và một lần với BM25 kết hợp embedding Gemini. Tổng cộng có 60 phiên. Chọn `--backend gemini` để chỉ chạy phương án kết hợp. Cả hai lựa chọn đều cần thêm `GEMINI_API_KEY` nếu dùng OpenRouter. Model tự chọn truy vấn ở từng phiên, nên hai lần có thể dùng từ khóa khác nhau. Kiểm tra cả truy vấn và mục `bm25_fallback` trước khi so sánh kết quả.

| Tệp | Cách đọc |
| --- | --- |
| `report.md` | Đọc từng câu, câu trả lời, truy vấn và nguồn. Nếu bộ lọc thay đổi câu gửi cho model, báo cáo hiển thị cả hai bản. |
| `manifest.json` và `questions.txt` | Xác định cấu hình, phiên bản mã nguồn, dấu kiểm tra dữ liệu và bộ câu hỏi gốc. |
| `results.jsonl` | Mỗi dòng là kết quả mới nhất của một câu trên một phương án tra cứu. Đối chiếu mã nguồn trong câu trả lời với các đoạn đã hiện cho model qua `shown`. |
| `summary.json` và `attempts.csv` | Xem tổng và từng lần thử, kể cả lần lỗi. Chi phí chỉ cộng số liệu tạo câu trả lời mà dịch vụ đã báo. Xem `cost_complete` và `token_usage_complete` để nhận biết số liệu thiếu. |
| `01/bm25/try-001/trace.jsonl` | Đọc theo thời gian từ chỉ dẫn, công cụ, nội dung gửi từng lượt đến truy vấn, điểm xếp hạng, đoạn thực sự trả cho model, số liệu sử dụng và lỗi. Tệp `result.json` cùng thư mục giữ kết quả của lần thử đó. |

Khi chạy dở, dùng `./scripts/dev/bench.sh --resume đường-dẫn-thư-mục-lần-chạy` theo lệnh in ở cuối. Script bỏ qua câu đã trả lời, thử lại câu lỗi và giữ các lần thử trước. Nếu dịch vụ tạo câu trả lời báo lỗi 401, 402, 403, 404 hoặc 429, script dừng để người chạy kiểm tra cấu hình hoặc hạn mức. Số câu đã trả lời chỉ đo mức hoàn thành. Bộ câu hỏi chưa kèm đáp án chuẩn để chấm độ chính xác.
