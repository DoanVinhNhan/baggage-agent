# Nghiên cứu song song theo vấn đề

Chọn `--pipeline parallel` để một model điều phối toàn bộ hội thoại, tách việc đối chiếu tài liệu thành các nhánh độc lập và soạn một phản hồi chung. `--pipeline single` vẫn là mặc định.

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
    Đọc và đối chiếu song song                   │
        ┌─────┴─────┐                            │
    Vấn đề A     Vấn đề B    ◀──┐                │
        └─────┬─────┘           │                │
       Gộp và đánh giá ─────────┘                │
              └──────────────┬───────────────────┘
                     Một phản hồi
```

## Chạy thử

Đặt `LLM_PROVIDER=openrouter`, `LLM_MODEL=deepseek/deepseek-v4-flash` và `OPENROUTER_API_KEY` trong môi trường hoặc tệp `.env` ở thư mục gốc. Lệnh sau gọi API có tính phí.

```bash
uv run --env-file .env python scripts/dev/inspect_retrieval.py \
  --chat --pipeline parallel --backend openrouter --retrieval v4 \
  --top-k 3 --max-requests 12 \
  --text 'Mình bay Vietjet từ Hà Nội vào Đà Nẵng, mang bánh mì lên ăn được không?'
```

Dùng `--answer` thay `--chat` để chạy một lượt. Với dữ liệu thử, thêm `--trace` để xem câu hỏi theo vấn đề, các đoạn cấp cho từng nhánh, kết quả đánh giá và chi phí. Nhật ký có thể chứa nội dung hội thoại. Với `--strict`, ứng dụng kiểm tra cấu trúc và mã trích dẫn của phản hồi cuối.

Để kiểm tra cấu hình bộ câu hỏi độc lập tại máy, chạy lệnh sau.

```bash
./scripts/dev/bench.sh --pipeline parallel --backend openrouter --retrieval v4 \
  --top-k 3 --max-requests 12 --dry-run
```

Bỏ `--dry-run` để gọi API. So sánh với `--pipeline single` bằng cùng model, cấu hình truy xuất, số đoạn và ngân sách. Kiểm tra số lượt thực tế, chi phí, độ trễ, độ bao phủ căn cứ từng vấn đề và chất lượng câu trả lời. Một lượt gọi song song trên mỗi nhánh vẫn tính thành nhiều yêu cầu riêng.

## Cách tổ chức

| Bước | Dữ liệu và quyết định |
| --- | --- |
| Hội thoại | Đọc lịch sử và dữ kiện phiên. Nếu cần hỏi ngay hoặc xử lý khẩn cấp, chuyển thẳng tới phản hồi. Chỉ bước này được cập nhật các kiện. |
| Tổng quát hóa | Đọc cây tên tiếng Việt đầy đủ một lần trong lượt nghiên cứu. Chọn các nút cho từng vật phẩm và hành động, khôi phục đường dẫn từ gốc và đặt câu hỏi ở cấp nhóm. |
| Tra cứu | Lập bộ lọc và câu hỏi cụ thể cho từng vấn đề. Tra câu khách nhập đã che định danh một lần cùng lượt tìm đầu tiên. Mỗi vấn đề có danh sách kết quả riêng. |
| Đối chiếu | Mỗi nhánh dùng lịch sử riêng, được tra cứu bổ sung, đọc tóm tắt, mục lục, nguyên văn và tính hạn mức. Việc cấp mã nguồn và thi hành công cụ diễn ra tuần tự. |
| Đánh giá | Kiểm tra các nhận định với đoạn gốc, giữ lại nhánh đã giải quyết. Khi còn ngân sách có thể mở lại một lần những vấn đề thiếu căn cứ từ kết quả đã gộp. |
| Phản hồi | Đọc hội thoại, dữ kiện phiên, đánh giá và đoạn gốc đã lọc trùng. Không truyền khai báo công cụ, lịch sử gọi hoặc hướng dẫn tra cứu. DeepSeek V4 Flash tắt reasoning ở bước này. |

Với OpenRouter, cấu hình mặc định của luồng song song là `v4`. Tài liệu và Ontology dùng BM25 kết hợp BGE-M3. Doc2Query dùng vector BGE-M3. Với BM25 và Gemini, luồng này mặc định dùng `v2` với Ontology tìm theo từ. Tóm tắt, tên nút và câu hỏi gợi ý chỉ giúp tìm tài liệu. Chỉ đoạn gốc có mã nguồn để trích dẫn.

## Giới hạn và trường hợp thiếu dữ liệu

Ngân sách mặc định là 12 lượt sinh cho mỗi tin nhắn, có thể đặt từ 6 đến 24. Hai lượt được dành cho đánh giá và phản hồi sau khi tách nhánh. Tối đa bốn nhánh đối chiếu chạy cùng lúc. Nếu có nhiều vấn đề hơn số nhánh khả dụng, hệ thống gom nhiều vấn đề vào cùng một lần đọc. Mỗi lượt có tối đa tám vấn đề và tám truy vấn mới ngoài câu gốc. Lượt embedding và xếp hạng tính riêng.

Một đoạn có thể cần xuất hiện ở nhiều nhánh độc lập. Mỗi nhánh nhận văn bản một lần và bước gộp giữ một bản cho mỗi mã nguồn. Khi một nhánh gặp lỗi model, bước đánh giá vẫn nhận đoạn gốc và trạng thái chưa đối chiếu. Lỗi định dạng ở các bước điều phối bắt buộc làm dừng lượt hiện tại. Phiên chỉ cập nhật sau khi hoàn tất phản hồi.

Mã điều phối nằm ở [parallel_research.py](../../src/flight_baggage_agent/application/orchestrators/parallel_research.py). Kiểm thử ngoại tuyến nằm ở [test_parallel_research.py](../../tests/unit/application/test_parallel_research.py) và [test_bench.py](../../tests/integration/retrieval/test_bench.py).

## Đọc chẩn đoán

Thêm `--diagnostic` khi chạy `inspect_retrieval.py` để in diễn tiến ra stderr. Phản hồi hành khách vẫn nằm ở stdout. Báo cáo bắt đầu ở mỗi yêu cầu, gồm thời gian từ lúc nhận câu hỏi, hướng xử lý, đường dẫn Ontology, câu Doc2Query gợi ý, bộ lọc, truy vấn thực thi, đoạn cấp cho từng nhánh, nhận định và đánh giá chung. Cùng một đoạn gốc chỉ in nguyên văn một lần trong báo cáo. Khi một bước không thành công, xem tên bước cuối cùng và thông báo lỗi.

Với `bench.sh --diagnostic`, mở `diagnostic.txt` trong thư mục từng lần chạy, cạnh `result.json`. Tệp này gồm cả câu trả lời cuối. Chế độ này mặc định tắt. Dùng dữ liệu thử vì báo cáo có nội dung hội thoại và trích đoạn từ nguồn.
