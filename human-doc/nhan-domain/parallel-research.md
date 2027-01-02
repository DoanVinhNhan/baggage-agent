# Nghiên cứu song song theo vấn đề

Lệnh `flight-baggage-agent` mặc định dùng `parallel`. Một model điều phối hội thoại, đối chiếu tài liệu theo từng nhánh và soạn một phản hồi chung. Dùng `--pipeline single` để đối chứng. Các công cụ trong `scripts/dev/` cần chọn rõ `--pipeline parallel`.

```text
                     Hội thoại
                   /           \
          Cần tra cứu           Làm rõ, khẩn cấp hoặc trả lời trực tiếp
              │                                  │
    Chọn nhánh Ontology                          │
    và câu hỏi tổng quát                         │
              │                                  │
    Lập kế hoạch tra cứu                         │
              │                                  │
    Tra cứu chung một lần                        │
    Lọc chung, giữ mã theo vấn đề                │
              │                                  │
    Liệt kê căn cứ theo nhánh                    │
        ┌─────┴─────┐                            │
    Vấn đề A     Vấn đề B                        │
        └─────┬─────┘                            │
     Đánh giá và trả lời                         │
              └──────────────┬───────────────────┘
                     Một phản hồi
```

## Chạy thử

Đặt `LLM_PROVIDER=openrouter`, `LLM_MODEL=deepseek/deepseek-v4-flash` và `OPENROUTER_API_KEY` trong môi trường hoặc tệp `.env` ở thư mục gốc. Lệnh sau gọi API có tính phí.

```bash
uv run --env-file .env flight-baggage-agent --chat --diagnostic \
  --text 'Mình bay Vietjet từ Hà Nội vào Đà Nẵng, mang bánh mì lên ăn được không?'
```

Bỏ `--chat` khi đã truyền `--text` để chạy một lượt. Với dữ liệu thử, thêm `--trace` để xem câu hỏi theo vấn đề, các đoạn cấp cho từng nhánh, kết quả đánh giá và chi phí. Nhật ký có thể chứa nội dung hội thoại. Với `--strict`, ứng dụng kiểm tra cấu trúc và mã trích dẫn của phản hồi cuối.

Để kiểm tra cấu hình bộ câu hỏi độc lập tại máy, chạy lệnh sau.

```bash
./scripts/dev/bench.sh --pipeline parallel --backend openrouter --retrieval v4 \
  --max-requests 12 --dry-run
```

Bỏ `--dry-run` để gọi API. So sánh với `--pipeline single` bằng cùng model và ngân sách. Ghi nhận số đoạn được cấp vì luồng song song dùng ngưỡng tìm kiếm và cho từng nhánh chọn đoạn. Kiểm tra số lượt thực tế, chi phí, độ trễ, độ bao phủ căn cứ từng vấn đề và chất lượng câu trả lời. Một lượt gọi song song trên mỗi nhánh vẫn tính thành nhiều yêu cầu riêng.

## Cách tổ chức

| Bước | Dữ liệu và quyết định |
| --- | --- |
| Hội thoại | Đọc lịch sử và dữ kiện phiên, chọn hướng xử lý mà không gọi công cụ. Chuyển thẳng tới phản hồi nếu cần hỏi ngay hoặc xử lý khẩn cấp. Khi khách muốn sửa kiện hoặc tính hành lý, mở riêng thao tác tương ứng trước khi tiếp tục. |
| Tổng quát hóa | Chỉ tạo nhánh cho nghiệp vụ khách trực tiếp hỏi. Gắn mỗi nhánh với cụm từ nguyên văn trong lời khách, kể cả ở lượt trước khi khách đang làm rõ. Bỏ nhánh thiếu trích dẫn hợp lệ. Khi không còn nhánh nào, dùng yêu cầu gốc, để trống nút Ontology. |
| Tra cứu (`research`) | Gọi `search_many` một lần trước khi tách nhánh đọc. Mỗi vấn đề có một câu theo nhóm và một câu cụ thể. Tìm thêm câu gốc đã che định danh một lần. Gộp câu trùng trong cùng phạm vi và chặng. |
| Lọc (`filter`) | Gửi mỗi bản tóm tắt một lần kèm số các vấn đề có thể sử dụng. Model quyết định danh sách cuối cùng cho từng vấn đề bằng `{"keep":{"1":["C1","H2"],"2":[]}}`. Backend chỉ tra mã để chuyển đúng nguồn cho từng nhánh theo thứ tự model chọn. |
| Căn cứ (`evidence`) | Mỗi nhánh chỉ nhận các bản tóm tắt được giữ cho vấn đề mình xử lý. Nhánh mở đoạn hoặc đề mục liên quan, liệt kê căn cứ, phạm vi, điều kiện, ngoại lệ và các điểm thiếu hoặc mâu thuẫn. |
| Đánh giá và trả lời (`review_response`) | Model đọc hội thoại, dữ kiện phiên, danh sách căn cứ của các nhánh và đoạn gốc đã lọc trùng. Trong cùng một lần gọi, model kiểm tra từng ý, kết luận và viết trực tiếp cho hành khách. DeepSeek V4 Flash qua OpenRouter dùng reasoning mức cao. Lượt này không nhận khai báo hay lịch sử gọi công cụ. |

Với OpenRouter, `parallel` mặc định dùng `v4`. Model chọn nút Ontology từ lời khách. Các câu Doc2Query thuộc nút đã chọn chỉ gợi ý cho bước lập kế hoạch. Backend dùng BM25 và BGE-M3 để tìm các câu đã lập cùng câu gốc, không tự mở rộng bằng nút hoặc câu hỏi khác. Với BM25 và Gemini, mặc định là `v2`.

Ba cấp được xét ngưỡng độc lập. Khớp tài liệu hay đề mục không khiến tất cả đoạn bên trong trở thành ứng viên.

| Mã | Thông tin | Cách mở |
| --- | --- | --- |
| D | Tài liệu | `read(refs=["D1"])` trả tóm tắt và mục lục kèm mã H |
| H | Đề mục | `read(refs=["H2"])` trả tóm tắt đề mục và danh sách mã C kèm tóm tắt từng đoạn |
| C | Đoạn | `read(refs=["C3"])` trả nguyên văn, trích dẫn và tóm tắt đoạn liền trước, liền sau nếu có |

D, H và C được đánh số toàn kho theo từng loại khi nạp một phiên bản dữ liệu. Mỗi đoạn có `doc_ref` và `section_ref` kèm tóm tắt tài liệu và đề mục. Mã H trên đoạn trùng với `ref` của đề mục trong `outline`. Có thể mở nhiều mã cùng lúc. `pages_ref` chỉ dùng để trích dẫn. Agent chép trường `citation` trên đoạn gốc, ví dụ `[D12, tr. 4–5]`.

Khi lọc, model xét mỗi bản tóm tắt giúp trả lời phần nào của câu hỏi và nếu bỏ đi sẽ thiếu căn cứ gì. Chỉ trùng từ khóa hoặc cùng chủ đề là chưa đủ để giữ mã.

Sau khi gộp các kết quả trùng, hệ thống đếm mỗi mã C, D, H một lần cho toàn bộ vấn đề. Với tổng số mã dưới 100, từ 100–199, từ 200–299 và từ 300 trở lên, hệ thống lần lượt gợi ý giữ từ 5 đến dưới 10, từ 5 đến dưới 20, từ 10 đến dưới 25 và từ 15 đến dưới 30 mã. Model có thể giữ ít hơn, kể cả 0, hoặc nhiều hơn nếu cần. Hệ thống không tự thêm hay cắt mã theo gợi ý.

## Giới hạn và trường hợp thiếu dữ liệu

Ngân sách mặc định là 12 lượt sinh cho mỗi tin nhắn, có thể đặt từ 6 đến 24. Mỗi phản hồi của nhánh được gọi công cụ tối đa 8 lần và các nhánh dùng chung tối đa 24 lần gọi cho mỗi tin nhắn của hành khách. Cờ `--no-request-limit` bỏ cả ba giới hạn này và có thể làm tăng chi phí API nếu model tiếp tục gọi công cụ.

Hệ thống dành một lượt để đánh giá và trả lời. Tối đa bốn nhánh đối chiếu chạy cùng lúc. Nếu có nhiều vấn đề hơn số nhánh khả dụng, hệ thống gom nhiều vấn đề vào cùng một lần đọc. Mỗi lượt có tối đa tám vấn đề. Một đợt tra cứu có tối đa 17 câu trước khi lọc trùng, gồm câu gốc và tám cặp câu hỏi.

Một đoạn có thể cần xuất hiện ở nhiều nhánh độc lập. Mỗi nhánh nhận văn bản một lần và bước gộp giữ một bản cho mỗi mã nguồn. Nhánh đọc không có công cụ `research`. Bước tổng hợp không mở lại nhánh, kể cả khi bật `--no-request-limit`. Khi thiếu căn cứ, phản hồi nêu rõ phần chưa xác minh. Một tin nhắn mới của khách có thể bắt đầu đợt tra cứu mới.

Trong mỗi nhánh, hệ thống chỉ cho chọn các mã đã cấp. Sau khi mở mục lục hoặc danh sách đoạn, mã D hoặc H tương ứng được loại khỏi danh sách thao tác. Mỗi đoạn chỉ hiện nguyên văn một lần trong cùng ngữ cảnh. Trường `readable` ở mỗi lượt `evidence` trong trace ghi các mã có thể mở theo từng công cụ.

Bước lọc chung tính một lượt sinh cho tất cả vấn đề. Hệ thống bỏ qua bước lọc khi danh sách rỗng. Việc đối chiếu trích đoạn trong lời khách chỉ áp dụng khi xác định vấn đề. Bước chọn nguồn không yêu cầu chép lại bản tóm tắt. Nếu lọc lỗi hoặc không còn mã D, H hay C hợp lệ, hệ thống bỏ qua lượt đọc của nhánh đó. Bước trả lời vẫn nhận các đoạn gốc còn hiệu lực từ lượt trước và kết quả từ các nhánh khác.

Khi đọc và tổng hợp, mỗi đoạn gốc có dấu mở `<\beginchunk{S12}>` và dấu đóng `</endchunk{S12}>` bao quanh cả thông tin nguồn và nội dung. Mã trong hai dấu khớp với mã trích dẫn của đoạn. Trường `text` giữ nguyên văn.

## Khôi phục khi model trả sai định dạng

| Bước | Cách tiếp tục |
| --- | --- |
| Chọn hướng | Tra cứu theo hội thoại và tin nhắn mới nhất. Bỏ qua câu trả lời sớm và lệnh công cụ ngoài dự kiến. |
| Chọn Ontology | Nếu không đọc được danh sách vấn đề, dùng một nhánh theo câu của khách và giữ lịch sử. |
| Lập kế hoạch | Giữ các cặp hợp lệ theo số vấn đề. Tạo cặp còn thiếu từ nhãn Ontology và câu hỏi của chính nhánh đó. Với bản ghi cũ chỉ có thứ tự, chỉ ghép khi số phần tử khớp. |
| Lọc đoạn | Nếu không tìm thấy mã trong danh sách của nhánh, ghi mã đó vào chẩn đoán. Nếu phản hồi sai định dạng, báo trong chẩn đoán và tiếp tục với nguồn sẵn có. |
| Đánh giá và trả lời | Khi sai định dạng và còn ngân sách, yêu cầu soạn lại một lần với cùng căn cứ. Chế độ `--strict` kiểm tra mã trích dẫn, số câu hỏi làm rõ và phép tính. Phản hồi không đạt được gửi lại cho model kèm lý do để soạn lại, dùng chung một lần soạn lại đó. Nếu model tự tính mà chưa gọi công cụ, hệ thống chạy bước tính trước khi soạn lại. |

Xem các dòng **Khôi phục** trong chẩn đoán để biết bước nào đã dùng dữ liệu dự phòng. Phiên chỉ cập nhật sau khi nhận được phản hồi cuối hợp lệ theo chế độ đang chạy. Khi phát lại bản ghi thiếu phản hồi cuối, chỉ đánh giá được khả năng đi tiếp qua bước lỗi. Đánh giá hoàn thành hội thoại thực tế cần câu trả lời do model sinh ở lượt cuối.

Mã điều phối nằm ở [parallel_research.py](../../src/flight_baggage_agent/application/orchestrators/parallel_research.py). Kiểm thử ngoại tuyến nằm ở [test_parallel_research.py](../../tests/unit/application/test_parallel_research.py) và [test_bench.py](../../tests/integration/retrieval/test_bench.py).

## Đọc chẩn đoán

Thêm `--diagnostic` khi chạy `inspect_retrieval.py` để in diễn tiến ra stderr. Phản hồi hành khách vẫn nằm ở stdout. Báo cáo ghi lời khách làm căn cứ cho từng nhánh, đường dẫn Ontology, gợi ý Doc2Query, bộ lọc, truy vấn, số ứng viên duy nhất, các mã được giữ theo từng vấn đề và mã không tra được, đoạn đã mở, nhận định từng nhánh và phản hồi cuối. Cùng một đoạn gốc chỉ in nguyên văn một lần trong báo cáo.

Mỗi nhánh chuyển nguyên văn nhận định cho model trả lời, kể cả khi mã trích dẫn sai hoặc chưa đọc đoạn gốc. Trường `finding` trong trace và phần “Căn cứ và điều kiện” trong chẩn đoán giữ nguyên nội dung và xuống dòng của model. Nhật ký vẫn che khóa API và thông tin định danh. Khi nhánh dừng mà chưa có nhận định, báo cáo ghi riêng “Thông báo hệ thống”.

Với `bench.sh --diagnostic`, mở `diagnostic.txt` trong thư mục từng lần chạy, cạnh `result.json`. Tệp này gồm cả câu trả lời cuối. Chế độ này mặc định tắt. Dùng dữ liệu thử vì báo cáo có nội dung hội thoại và trích đoạn từ nguồn.
