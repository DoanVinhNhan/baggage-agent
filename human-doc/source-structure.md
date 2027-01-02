# Cấu trúc mã nguồn đề xuất

## Kết luận thiết kế

Backend Agent nên dùng Python 3.11+ với `src` layout. Phần importable code nằm dưới `src/flight_baggage_agent/`; các tiến trình triển khai độc lập nằm dưới `apps/`; dữ liệu, contract, vận hành và kiểm thử nằm ngoài package.

Lý do:

- `src` layout tránh import nhầm code từ working directory và buộc kiểm thử chạy trên package được cài đúng cách.
- Các API route, worker và adapter được tách theo module để ứng dụng không dồn vào một file.
- Tests tách riêng và phản chiếu các ranh giới domain, application, knowledge và infrastructure.
- Web app không bị khóa vào một framework khi nhóm chưa chốt frontend stack.
- Registry, Identity và Broker nằm trong infrastructure; nghiệp vụ hành lý không phụ thuộc trực tiếp HTTP client.
- Trace và logging được đặt thành module riêng để hỗ trợ message bất đồng bộ.

Đây là baseline kỹ thuật để nhóm bắt đầu song song. Mạnh có thể điều chỉnh build tool hoặc framework sau khi có quyết định kiến trúc, nhưng nên giữ các ranh giới module.

## Directory tree

```text
flight-baggage-agent/
├── apps/
│   ├── api/                       # Process chính: HTTP API và Broker worker (ADR-001)
│   ├── worker/                    # Công cụ chạy worker riêng khi debug
│   └── web/                       # Frontend, độc lập framework ở giai đoạn đầu
│       ├── src/
│       └── tests/
├── src/
│   └── flight_baggage_agent/
│       ├── domain/
│       │   ├── models/            # Item, baggage, trip, source
│       │   ├── decisions/         # Decision status và result
│       │   ├── rules/             # Rule model và evaluation
│       │   └── services/          # Domain services thuần
│       ├── application/
│       │   ├── commands/          # Use case thay đổi trạng thái
│       │   ├── queries/           # Use case truy vấn
│       │   ├── orchestrators/     # Luồng hỏi tăng dần và điều phối tool
│       │   └── ports/             # Interface tới data, LLM và hạ tầng
│       ├── knowledge/
│       │   ├── ingestion/         # Đọc và chuyển tài liệu
│       │   ├── metadata/          # Schema và validation
│       │   ├── ontology/          # Danh mục vật phẩm và alias
│       │   ├── retrieval/         # Index và tìm nguồn
│       │   └── evaluation/        # Đánh giá retrieval/data
│       ├── interfaces/
│       │   ├── api/
│       │   │   └── routers/       # HTTP routes theo nhóm chức năng
│       │   ├── broker/            # Message handler boundary
│       │   └── cli/               # Công cụ local hoặc admin
│       ├── infrastructure/
│       │   ├── auth/              # Identity token client
│       │   ├── broker/            # Broker HTTP adapter
│       │   ├── registry/          # Lifecycle và discovery adapter
│       │   ├── persistence/       # Repository implementation
│       │   ├── observability/     # Log, trace và metrics
│       │   └── settings/          # Environment configuration
│       └── shared/                # Kiểu và utility thật sự dùng chung
├── data/
│   ├── raw/
│   ├── processed/
│   ├── indexes/
│   └── eval/
├── contracts/                     # API, message, capability và error contract
├── configs/                       # Cấu hình không nhạy cảm
├── scripts/
│   ├── data/
│   ├── dev/
│   └── ops/
├── ops/
│   ├── docker/
│   ├── registry/
│   └── observability/
└── tests/
    ├── unit/
    │   ├── domain/
    │   ├── application/
    │   └── knowledge/
    ├── integration/
    │   ├── auth/
    │   ├── broker/
    │   ├── registry/
    │   └── retrieval/
    ├── contract/
    ├── e2e/
    └── fixtures/
        ├── domain/
        └── messages/
```

## Quy tắc dependency

```text
interfaces/apps ------> application ------> domain
knowledge adapters ---> application ports
infrastructure -------> application ports
```

- `domain` không import framework, HTTP client, database hoặc LLM SDK.
- `application` gọi port, không gọi thẳng adapter.
- `infrastructure` triển khai port cho Identity, Broker, Registry, persistence và telemetry.
- `interfaces` chuyển HTTP/message input thành application command/query.
- `knowledge` có thể triển khai retrieval port nhưng không quyết định UI hoặc transport.
- `apps` chỉ lắp ghép dependency và khởi chạy process.

## Ghost folders

Các thư mục lá được tạo bằng `.gitkeep` để Git lưu cây cấu trúc trước khi có code. Khi một thư mục có file thật, có thể xóa `.gitkeep` trong PR tương ứng.

## Tài liệu tham khảo thiết kế

- [Python Packaging User Guide - src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)
- [pytest - Good Integration Practices](https://docs.pytest.org/en/6.2.x/goodpractices.html)
- [FastAPI - Bigger Applications, Multiple Files](https://fastapi.tiangolo.com/tutorial/bigger-applications/)
- [OpenTelemetry Python - Instrumentation](https://opentelemetry.io/docs/languages/python/instrumentation/)

