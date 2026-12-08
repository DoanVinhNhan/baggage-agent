# Source code

Importable backend code nằm trong `flight_baggage_agent/` theo Python `src` layout. Cấu trúc chi tiết, dependency direction và trách nhiệm từng module được mô tả tại `human-doc/source-structure.md`.

- `domain/`: mô hình và quy tắc nghiệp vụ thuần.
- `application/`: use case, orchestration và port.
- `knowledge/`: ingestion, metadata, ontology, retrieval và evaluation.
- `interfaces/`: HTTP, Broker message và CLI boundary.
- `infrastructure/`: Auth, Registry, Broker, persistence, settings và observability.
- `shared/`: kiểu hoặc utility thực sự dùng chung.

Các thư mục lá đang dùng `.gitkeep` để giữ cấu trúc trước khi có code.

