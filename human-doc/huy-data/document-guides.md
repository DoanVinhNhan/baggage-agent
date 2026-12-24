# Tóm tắt và mục lục tài liệu

Mỗi nguồn trong `data/raw/catalog.json` có một tệp `data/processed/document_guides/<source_id>.json`. Dùng `summary` để chọn tài liệu và `outline` để tìm phần cần đọc. Khi trích dẫn, đối chiếu với đoạn văn bản và trang gốc. Phần tóm tắt có thể lược mất điều kiện và ngoại lệ.

## Đọc một mục

| Trường | Ý nghĩa |
| --- | --- |
| `section_id`, `title` | Mã và tên đề mục trong phiên bản hiện tại |
| `anchor` | Trích đoạn có trong đoạn đầu và trên trang bắt đầu |
| `page_start`, `page_end` | Số trang vật lý từ 1. HTML và văn bản thuần dùng trang quy ước 1 |
| `line_start` | Dòng mở đầu đã đối chiếu trên `page_start`, đếm từ 1 và tính cả dòng trống trong `pages.jsonl`. Chỉ có ở mục lục đã rà soát theo dòng. |
| `chunk_start`, `chunk_end` | Chỉ số đoạn trong cùng tài liệu, tính từ 0 và bao gồm cả hai đầu |
| `first_chunk_id`, `last_chunk_id` | Mã đoạn đầu và cuối trong `data/processed/chunks.jsonl` |

Phạm vi một mục kéo dài đến trước đoạn đầu của mục kế tiếp hoặc hết tài liệu. Với mục lục đã rà soát theo dòng, bộ chia tách văn bản tại từng `line_start` trước khi gộp các đoạn ngắn. Nội dung phía trên dòng này vẫn thuộc mục trước, kể cả trên trang tiếp theo. Mục lục chỉ định vị theo đoạn có thể gộp các tiêu đề chung một đoạn. Phần mở đầu trước mục đầu tiên vẫn có trong dữ liệu trang. Khi đọc thêm các trang lân cận, lọc theo cùng `source_id` và dùng số trang hiện có trong `data/processed/pages.jsonl`. Trang không có nội dung và bìa đã loại có thể tạo khoảng trống trong dãy số.

Ví dụ, tìm “Điều 49” trong [mục lục Thông tư 14](../../data/processed/document_guides/vn-bca-tt-14-2026-avsec.json) để đọc đoạn 133 trên trang PDF 46. Bản PDF lưu trong kho chuyển từ phần đầu Điều 60 sang Điều 95. Không suy luận về các điều bị khuyết từ bản này.

## Ranh giới đã rà soát

Đối chiếu tiêu đề, trang và dòng với bản gốc trước khi dùng `line_start`. Khi một tài liệu đã dùng trường này, tất cả đề mục của nó phải có điểm bắt đầu tăng dần. Đặt `anchor` ở đầu dòng, có thể bao gồm đầu trang lặp lại ngay trên tiêu đề. Giữ câu hỏi cùng câu trả lời và tiêu đề bảng cùng các hàng liên quan.

Khi chạy lại bước chia đoạn, hệ thống dùng các mốc đã rà soát của đúng phiên bản nguồn. Nếu nội dung dòng lệch, quy trình dừng để kiểm tra. Khi bản gốc đổi mã kiểm tra, cần rà soát mốc trên bản mới. Khi thay đổi vị trí, cập nhật cả phạm vi, mã đoạn, mã kiểm tra và chỉ mục trước khi truy vấn. Không dùng mã đoạn của phiên bản cũ để kiểm tra vị trí mới.

## Kiểm tra và tạo lại

Chạy tại thư mục gốc của repo. Hai lệnh sau kiểm tra dữ liệu tại máy, không cần khóa API.

```bash
uv run python scripts/data/verify_catalog.py
uv run python scripts/data/build_document_guides.py
```

Sau khi cập nhật tài liệu và trích xuất lại, dùng lệnh dưới đây để tạo các tệp còn thiếu hoặc không còn khớp. Lệnh có thể phát sinh chi phí OpenRouter và cần `OPENROUTER_API_KEY` trong môi trường. Có thể giới hạn bằng `--source <source_id>`.

```bash
uv run --env-file .env python scripts/data/build_document_guides.py --generate
```

DeepSeek V4 Flash nhận văn bản đã trích xuất của từng nguồn công khai. Chương trình xác định trang và mã đoạn tại máy, kiểm tra trích đoạn sau khi chuẩn hóa khoảng trắng và ký hiệu định dạng, rồi lưu tệp. Mã kiểm tra của bản gốc và các đoạn giúp phát hiện tài liệu đã thay đổi. Kiểm tra tự động xác nhận vị trí, chưa xác nhận tính chính xác nghiệp vụ của từng câu.

Bản đầu tiên sử dụng lại 9 trang OCR đã có. Một số mục lục được bổ sung tiêu đề điều và phụ lục từ bản gốc sau khi sinh bằng mô hình. Khi tạo lại các tài liệu dài, cần rà soát độ chi tiết và phần bị thiếu trước khi sử dụng.

## Tìm và đọc tài liệu trong Agent

`search_knowledge` tự tìm trên cả ba cấp. Agent gửi danh sách `queries` và có thể lọc theo dữ kiện đã biết. Khi có nhiều chặng, Agent chọn một mã chặng trong hành trình. Nếu chưa rõ loại hành lý, kết quả vẫn ghi phạm vi riêng của từng đoạn. Tham số `level` chỉ dùng bên trong bộ truy xuất.

| Cấp | Nội dung đưa vào chỉ mục | Kết quả trả cho Agent |
| --- | --- | --- |
| `document` | Tóm tắt, tên tài liệu, cơ quan, phiên bản, mã nước, hãng và sân bay | Một đoạn gốc phù hợp trong mỗi tài liệu tìm được |
| `section` | Tên đề mục, trích đoạn đầu và thông tin nguồn | Một đoạn gốc thuộc từng đề mục tìm được |
| `chunk` | Văn bản đoạn cùng tiêu đề gắn với đoạn | Các đoạn sát truy vấn |
| `auto` | Cả ba cấp | Đoạn có thứ hạng tốt, được ưu tiên thêm khi là đoạn phù hợp nhất của tài liệu hoặc đề mục liên quan |

Các công cụ đọc nhận `ref` từ kết quả tra cứu hoặc từ các đoạn được mở lại trong cùng phiên. Mã `S` gắn với một đoạn của một phiên bản tài liệu và chỉ được trích dẫn khi đoạn đó có trong ngữ cảnh hiện tại. Mã `R` dùng để mở đề mục hoặc các trang lân cận của đoạn đang có. Xem [cách giữ tài liệu giữa các lượt hỏi](../nhan-domain/single-agent.md).

| Công cụ | Nội dung |
| --- | --- |
| `read_summary` | Tóm tắt tài liệu để xác định phạm vi. |
| `read_outline` | Mở gần đoạn đang xem, tối đa 20 đề mục. Mỗi mục có mã để mở nguyên văn. |
| `read_document` | Đọc hai đoạn liền kề, đề mục đã chọn hoặc trang chứa kết quả và một trang mỗi bên. |

Kết quả tìm kiếm có `section_ref` khi xác định được đề mục và `pages_ref` cho các trang lân cận. Mỗi lần đọc trả tối đa 8 đoạn phù hợp. Dùng `next_ref` hoặc `previous_ref` với cùng công cụ khi có thêm nội dung. Các tiêu đề và danh sách liên kết đơn thuần không được dùng làm căn cứ.

### Thử một câu

Dùng `--backend openrouter` để kết hợp BM25 và vector BGE-M3 qua OpenRouter. Khóa `OPENROUTER_API_KEY` dùng cho embedding. `LLM_PROVIDER` và `LLM_MODEL` chọn model điều phối riêng. Chế độ `--trace` hiển thị cả câu hỏi và nội dung đọc được, chỉ dùng với dữ liệu thử.

```bash
uv run --env-file .env python scripts/dev/inspect_retrieval.py \
  --answer --backend openrouter --top-k 3 --max-requests 5 --trace \
  --text 'Tôi bay Vietnam Airlines, mang đàn violin vào khoang khách thì cần đóng gói thế nào?'
```

Dùng `--backend bm25` để tra cứu cả ba cấp tại máy. Tùy chọn `--answer` vẫn gọi model hội thoại. Nếu dịch vụ embedding lỗi khi đang truy vấn, kết quả chuyển sang `bm25_fallback`. Chỉ mục Gemini cũ chỉ có vector cho một phần các đoạn, phần còn lại dùng BM25. Nếu bộ vector chưa bao phủ hết các đoạn và truy vấn chưa chỉ định cấp tìm kiếm, hệ thống tận dụng thêm tóm tắt và đề mục hiện có. Chỉ định rõ `level="chunk"` để đo riêng kết quả trên đoạn văn.

### Tạo lại chỉ mục

Sau khi cập nhật tóm tắt và mục lục, chạy một trong hai lệnh sau. Lệnh có `--embed` cũng tạo BM25. Lệnh này kiểm tra nguồn công khai, dùng lại vector của văn bản không đổi và có thể tiếp tục từ lô đã lưu khi bị ngắt.

```bash
uv run python scripts/data/build_search_indexes.py
uv run --env-file .env python scripts/data/build_search_indexes.py --embed
```

Tệp `data/indexes/index_manifest_openrouter.json` ghi model, số chiều, số lượng từng cấp và mã kiểm tra. Chạy thử cấu hình benchmark bằng `bash scripts/dev/bench.sh --backend openrouter --dry-run`. Khi bỏ `--dry-run`, benchmark sẽ gọi API thật. Nhật ký ghi riêng số lượt embedding, chi phí được báo, cấp tìm kiếm và mã đoạn.
