# Hợp đồng dịch vụ hành lý

[Phiên bản 1.0.0](v1/README.md) định nghĩa bốn capability của `team_2_baggage` cho các nhóm gửi câu hỏi qua Broker. [Agent Card](../ops/registry/agent-card.md) dùng cùng bốn mã. Giao diện người dùng vẫn có thể phân tách bốn ý định kiểm tra hành lý.

Mô hình dữ liệu nằm trong [v1.py](../src/flight_baggage_agent/interfaces/contracts/v1.py). Khi thay đổi, cập nhật ví dụ, chạy `python scripts/dev/export_contract_v1.py` và `python -m pytest -q tests/contract` trong môi trường của repo. Tăng major khi có thay đổi không tương thích.

Bản nháp 0.1.0 trước đây dùng sáu mã với trường `operation`. Giữ bản đó để đối chiếu trên nhánh hợp đồng. Xem hướng dẫn chuyển đổi ở cuối tài liệu v1.
