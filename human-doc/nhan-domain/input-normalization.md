# Chuẩn hóa câu nhập về hành lý

[InputNormalizer](../../src/flight_baggage_agent/domain/services/input_normalizer.py) nhận một lượt `AgentInput` và trả về `NormalizedInput` theo [mô hình nghiệp vụ](domain-models.md). Ứng dụng có thể khởi tạo bộ chuẩn hóa một lần cho mỗi phiên bản danh mục. Từng lượt xử lý chỉ dùng dữ liệu trong bộ nhớ.

## Chạy thử

Trong môi trường Python đã cài dự án, chạy ví dụ sau từ thư mục gốc.

```python
from pathlib import Path
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.domain.services import InputNormalizer
from flight_baggage_agent.knowledge.ontology import OntologyMatcher

catalog = OntologyMatcher.from_json(Path("data/processed/ontology/ontology_v0.json"))
normalizer = InputNormalizer(catalog)
turn = AgentInput(
    conversation_id="example",
    raw_text="Vali xách tay có pin dự phòng 20.000 mAh, nước hoa 75 ml và kéo lưỡi 8 cm",
)
result = normalizer.normalize(turn)
print(result.intent)
for item in result.items:
    print(item.item_id, item.raw_name, [c.category_id for c in item.classifications])
for gap in normalizer.missing_information(result):
    print(gap.item_id, gap.baggage_id, gap.attribute_name)
```

Ý định của lượt này là `check_cabin_baggage`. Kiện `bag-1` chứa ba vật. Khối lượng và kích thước của kiện vẫn chưa biết.

| Vật | Dữ kiện đọc được | Dữ kiện còn thiếu có thể liên quan |
| --- | --- | --- |
| `item-1` · Pin dự phòng | Điện lượng 20.000 mAh | Năng lượng Wh, điện áp V |
| `item-2` · Nước hoa | Dung tích chai 75 ml | Số chai |
| `item-3` · Kéo | Lưỡi dài 8 cm | Lưỡi đã được bọc hay chưa |

## Cách dùng kết quả

`original_input` giữ nguyên văn bản và bối cảnh người dùng đã cung cấp. Các số đo giữ cả giá trị đã đổi đơn vị lẫn cụm gốc ở `raw_value`. Tên, số lượng và thông số được gắn theo từng lần xuất hiện, kể cả khi hai vật cùng loại. ID vật và kiện được đánh theo thứ tự trong một lượt. Lớp quản lý hội thoại cần đối chiếu lại ID khi người dùng sửa danh sách ở lượt sau.

`intent` phân biệt một vật với cả hành lý và phân biệt xách tay với ký gửi. Ứng dụng có thể truyền `intent_hint` nếu đã biết phạm vi từ giao diện. Khi câu hỏi mâu thuẫn với gợi ý hoặc nhắc cả hai loại hành lý, ý định chung để trống. Vị trí của từng vật vẫn được giữ nếu câu nêu rõ.

`classifications` có thể chứa nhiều nhóm. Chẳng hạn, nước mắm liên quan đến chất lỏng và thực phẩm. Mỗi nhãn có nguồn, phương pháp nhận diện và điểm tin cậy theo quy ước. Điểm này chưa được hiệu chỉnh thành xác suất. Tên lạ giữ nguyên ở `raw_name` với danh sách nhóm rỗng. Tên nghi viết sai có thể nhận nhãn tạm và cờ `needs_confirmation`.

`unresolved_mentions` giữ cụm chưa xác định hoặc số đo mâu thuẫn. Với “kéo 8 cm”, hệ thống giữ “8 cm” để làm rõ chiều dài lưỡi hay chiều dài toàn bộ. Với “pin dự phòng 20.000 mAh”, năng lượng Wh vẫn chưa biết.

`missing_information(result)` liệt kê các dữ kiện chưa biết có thể liên quan dựa trên danh mục và các thuộc tính đã có trong mô hình. Mỗi dữ kiện trỏ về vật hoặc kiện tương ứng nếu có. Việc chọn câu hỏi cho hành khách phụ thuộc vào quy định cần đối chiếu. Tránh hỏi toàn bộ danh sách.

## Phạm vi và giới hạn

Bộ chuẩn hóa đọc tên chuẩn, bí danh, nhóm con và thuộc tính từ `matcher.spec` qua một giao diện trong lớp domain. Cách này giữ riêng từng lần xuất hiện của cùng một loại vật. Các tên bổ sung chỉ gắn với ID có trong danh mục được truyền vào. Lớp domain không đọc tệp, gọi mô hình ngôn ngữ, tìm tài liệu hay kết luận hành khách được mang vật nào.

Văn bản được tách bằng từ khóa, dấu phân cách và các mẫu tiếng Việt. Câu lược bỏ tên vật, thiếu dấu phân cách hoặc có nhiều cách hiểu có thể cần xác nhận. Phần nhận diện hành trình chỉ hỗ trợ một số địa danh, Vietnam Airlines, Vietjet Air, số hiệu VN/VJ và ngày theo dạng ngày/tháng/năm. Hành trình và thông tin hành khách đã được ứng dụng cung cấp được ưu tiên nguyên trạng. Việc nhắc tên một hãng chưa đủ để xác định hãng khai thác.

## Kiểm thử

```bash
uv run --extra dev python -m pytest -q tests/unit/domain/test_input_normalizer.py
```

[Bộ 32 câu](../../data/eval/domain/input-normalization-v1.json) giữ nguyên mã và câu hỏi từ bộ đánh giá truy xuất. Mỗi ca so sánh ý định, danh sách vật, nhóm và nhóm con, cùng các trường được nêu trong `expect`. Hai câu `cabin-item-002` và `cabin-item-006` có nhãn xách tay trong bộ truy xuất nhưng lời hỏi chưa nói rõ loại hành lý. Khi chỉ đưa câu chữ vào, kết quả mong đợi là ý định chưa xác định. Nhãn có sẵn chỉ được sử dụng khi ứng dụng chủ động truyền gợi ý.

[Các test bổ sung](../../tests/unit/domain/test_input_normalizer.py) kiểm tra câu không dấu, số đo trùng và mâu thuẫn, nhiều kiện, từ chưa phân loại, danh mục thay thế và dữ kiện còn thiếu. Khi mở rộng danh mục, cập nhật bảng `classifications` trong bộ mẫu và thêm tình huống phân biệt cách hiểu cũ với cách hiểu mới.
