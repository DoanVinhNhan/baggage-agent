# ADR-001 (Data & Knowledge): Chiến lược Hybrid Retrieval `$0` — Gemini Embedding (Chính) + BM25 Fallback + Colab Pro `BAAI/bge-m3` (Dự phòng)

- **Trạng thái**: Đã chấp nhận
- **Ngày**: 2026-12-15
- **Phạm vi**: `src/flight_baggage_agent/knowledge/retrieval/`, `scripts/data/`, `data/indexes/`
- **Người quyết định**: Huy (Data & Knowledge workstream)

## Bối cảnh

Kết quả thử nghiệm thực tế trên 11 tài liệu (177 chunks) và 18 câu hỏi đánh giá cho thấy:
- **BM25-only** đạt `100%` trên các truy vấn tiếng Việt vào tài liệu tiếng Việt, nhưng rớt `4/4` câu tiếng Việt truy vấn sang PDF tiếng Anh của IATA (`source_recall@5 = 77.8%`).
- **Hybrid (`BM25 + Dense Vector`)** nâng `source_recall@5` lên **`100.0%`** và `MRR = 0.8935`, đồng thời vẫn giữ `cross_baggage_leak_rate = 0.0%` nhờ bộ lọc Metadata cứng (`cabin` / `checked` / hiệu lực thời gian).

Đặc thù nghiệp vụ của dự án là **văn bản pháp luật hàng không & chính sách hãng rất ít thay đổi** (chỉ cập nhật định kỳ hoặc khi có chỉ thị mới), đồng thời cả nhóm ưu tiên **chi phí `$0`** và **không cài PyTorch/ONNX nặng lên máy chủ API của Mạnh**.

## Quyết định

Chốt kiến trúc **Hybrid `$0` ba tầng** với giao diện thống nhất `QueryEncoder`:

1. **Chế độ Hybrid chính lúc Runtime (`$0`) — `gemini-embedding-001` (768 chiều)**:
   - Dùng Google AI Studio Free Tier (`100 RPM`, `30,000 TPM`, `1,000 RPD`, `$0`), gọi qua `GeminiQueryEncoder` với header `x-goog-api-key`, timeout `5.0s` và LRU cache `256` câu trong RAM.
   - Đọc bộ vector tương ứng `data/indexes/embeddings_gemini_v0.npz` + `index_manifest_gemini.json` (chỉ build cho tài liệu công khai qua `PrivacyGuard`).
2. **Fallback tức thì lúc Runtime (`$0`, `< 5 ms`, offline 100%) — `BM25 + Ontology`**:
   - Khi thiếu `GEMINI_API_KEY`, mất mạng, timeout, dính `429 RESOURCE_EXHAUSTED` hoặc lệch `model_name`/`dimension` giữa encoder và manifest, `KnowledgeRetriever` tự động chuyển êm về `retrieval_mode = "bm25_fallback"` (không bao giờ ném lỗi làm gián đoạn API/Broker worker).
3. **Backend Dự phòng Chiến lược (`$0` tiền API) — Google Colab Pro GPU (`BAAI/bge-m3`, 1024 chiều)**:
   - Giữ nguyên bộ pipeline `scripts/data/colab_offload.py` và artifact riêng `data/indexes/embeddings_v0.npz` + `index_manifest.json`.
   - Khi cần xử lý tài liệu nội bộ không gửi ra Free Tier bên thứ ba hoặc khi chính sách Free Tier của Google thay đổi, chỉ cần chạy lại `colab_offload.py --task embed --gpu T4` (~43 giây trên Tesla T4).

## Hệ quả

- Máy chạy API/Web của **Mạnh** và **Huệ** hoàn toàn nhẹ (`0 MB` model AI, chỉ cần `numpy` và `httpx`).
- `RetrievalResponse` luôn trả về `retrieval_mode` (`hybrid` / `bm25_only` / `bm25_fallback`) và `fallback_reason` để lớp observability ghi nhận minh bạch.
- Chống nhầm không gian vector: `KnowledgeRetriever` kiểm tra `index_manifest.model_name == query_encoder.model_name` trước khi thực hiện phép nhân cosine.
