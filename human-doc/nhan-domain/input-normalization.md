# Đọc câu hành lý bằng LLM

> Tài liệu đối chiếu cho luồng cũ. [Agent một model](single-agent.md) là luồng mặc định của `--answer --text`. Thêm `--legacy` khi cần chạy lại luồng cũ.

[InputNormalizer](../../src/flight_baggage_agent/application/orchestrators/input_normalizer.py) gửi một lượt nhập cho mô hình ngôn ngữ. Mỗi lượt dùng một yêu cầu tạo dữ liệu có cấu trúc. Câu gốc được giữ nguyên, kể cả dấu câu, cách viết đơn vị và các cụm phủ định.

Model chuẩn hóa dùng ba skill để đọc câu. [Model viết truy vấn](retrieval-planning.md) có cấu hình và skill riêng. Ứng dụng kiểm tra kết quả chuẩn hóa trước khi chuyển các dữ kiện cần thiết cho model thứ hai.

## Ba skill nghiệp vụ

Ứng dụng nạp cả ba file khi khởi tạo bộ xử lý. Mỗi file là hướng dẫn bằng tiếng Việt trong chỉ dẫn hệ thống của cùng một model. Khi sửa file, khởi tạo lại bộ xử lý để nhận nội dung mới.

| Skill | Việc cần kiểm tra |
| --- | --- |
| [Phân loại hành lý](../../src/flight_baggage_agent/application/skills/classify-baggage-items/SKILL.md) | Xác định ý định, vật, kiện và nhãn theo danh mục đi kèm. |
| [Chuẩn hóa đơn vị](../../src/flight_baggage_agent/application/skills/normalize-baggage-units/SKILL.md) | Xác định chủ thể của số đo, đổi đơn vị và giữ cụm trích nguyên văn. |
| [Kiểm tra dữ kiện](../../src/flight_baggage_agent/application/skills/verify-baggage-input/SKILL.md) | Phân biệt dữ kiện, giả định, phủ định và thông tin cần làm rõ. |

Ví dụ, với “Vali xách tay 7 kg đựng laptop nặng 2 kg, pin dự phòng đã bỏ ra rồi”, kết quả mong đợi gồm một kiện 7 kg và một laptop 2 kg. Pin đã bỏ ra nên không có trong danh sách kiểm tra.

## Phạm vi dữ liệu

Ứng dụng cung cấp mã nhóm, tên nhóm và nhóm con từ [danh mục hiện có](../../data/processed/ontology/ontology_v0.json). LLM đọc trực tiếp câu người dùng và tự chọn nhãn. Không có bước chạy regex trước model, gọi hàm bên ngoài hay chuyển sang bộ phân tích khác khi model lỗi.

Lệnh gọi gửi câu gốc, ngôn ngữ và gợi ý ý định nếu có. Mã hội thoại cùng hồ sơ hành khách và hành trình do ứng dụng truyền riêng được giữ cục bộ. Câu gốc có thể chứa dữ liệu cá nhân. Chỉ sử dụng câu thử nghiệm phù hợp với dịch vụ đã cấu hình.

Ứng dụng gắn lại dữ liệu gốc và kiểm tra [NormalizedInput](domain-models.md), trích dẫn nguyên văn, mã danh mục và liên kết giữa vật và kiện. Các kiểm tra này không bảo đảm model đã hiểu đúng ngữ nghĩa hay đổi đúng mọi số đo. Khi thiếu khóa, lỗi kết nối hoặc đầu ra sai cấu trúc, lớp gọi nhận `ModelError`. Không dùng kết quả lỗi để truy xuất hay suy ra kết luận vận chuyển.

## Xem trước ngoại tuyến

Từ thư mục gốc, dùng `--dry-run` để xem câu nhập, độ dài chỉ dẫn và số tệp đính kèm. Thêm `--raw` vào cùng lệnh để in toàn bộ phần thân JSON dự kiến gửi. Cả hai lệnh dưới đây đều chạy cục bộ và không cần khóa API.

```bash
uv run --offline python scripts/dev/inspect_input.py --dry-run 'Sữa rửa mặt có được phép đưa lên máy bay không?'
uv run --offline python scripts/dev/inspect_input.py --dry-run --raw 'Sữa rửa mặt có được phép đưa lên máy bay không?'
```

Ứng dụng đọc nội dung ba file hướng dẫn và danh mục trên máy, rồi ghép vào chỉ dẫn hệ thống dưới dạng văn bản. Mẫu đầu ra nằm trong cấu hình của yêu cầu. Ứng dụng không tải tệp lên Gemini. Bản xem trước đầy đủ có thể chứa nội dung nội bộ và dữ liệu người dùng.

## Chạy thử với Gemini

Đặt `GEMINI_API_KEY` trong môi trường chạy. Bước đọc câu mặc định dùng Gemini 4 Hydrogen (`gemini-4-hydrogen`). Nếu đã đặt `GEMINI_INPUT_MODEL`, ứng dụng ưu tiên giá trị đó. Chạy `unset GEMINI_INPUT_MODEL` để dùng lại mặc định trong terminal hiện tại. Có thể xem tên model bằng `--dry-run`. Cấu hình embedding của bước tìm nguồn độc lập với lựa chọn này.

Chạy `uv run python scripts/dev/inspect_input.py --check` trong cùng terminal đã đặt khóa để kiểm tra kết nối và quyền đọc thông tin model. Lệnh này không gửi câu hỏi và không kiểm tra hạn mức tạo nội dung. Nếu gặp lỗi, chỉ chia sẻ thông báo chẩn đoán, giữ kín khóa API.

Lệnh sau in nguyên `NormalizedInput` dưới dạng JSON, gồm cả câu gốc. Thêm `--raw` trước câu hỏi để xem văn bản do model sinh ra trước khi kiểm tra. Nên dùng câu thử nghiệm vì đầu ra có thể chứa thông tin người dùng.

Khi chỉ chuẩn hóa, mỗi câu dùng một lượt tạo nội dung kể cả khi có `--raw`. Tùy chọn `--with-queries` có thể dùng thêm một lượt cho model viết truy vấn. `--dry-run` không gửi yêu cầu. Ứng dụng dừng ngay khi nhận lỗi, kể cả HTTP 503, và không tự gửi lại. Nếu bước chuẩn hóa lỗi, lệnh ghi thông báo vào luồng báo lỗi và dừng. Khi dùng `--with-queries --raw`, nếu bước viết truy vấn thất bại sau khi chuẩn hóa thành công, lệnh in riêng phản hồi chuẩn hóa đã qua kiểm tra, ghi lỗi vào luồng báo lỗi và trả mã thoát 1. Có thể lưu phần dữ liệu này để [thử riêng model viết truy vấn](retrieval-planning.md#thử-riêng-model-viết-truy-vấn).

```bash
uv run python scripts/dev/inspect_input.py 'Vali xách tay 7 kg đựng laptop nặng 2 kg, pin dự phòng đã bỏ ra rồi.'
```

Để tích hợp vào Python, khởi tạo bộ xử lý một lần và gọi cho từng câu.

```python
from pathlib import Path
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer

normalize = build_normalizer(Path("data/processed/ontology/ontology_v0.json"))
turn = AgentInput(
    conversation_id="demo",
    raw_text="Vali xách tay 7 kg đựng laptop nặng 2 kg, pin dự phòng đã bỏ ra rồi.",
)
result = normalize.normalize(turn)
print(result.intent, [item.raw_name for item in result.items])
```

## Kiểm thử

Bộ kiểm thử ngoại tuyến dùng phản hồi giả lập để kiểm tra dữ liệu gửi đi, số lần gọi, xử lý lỗi và đầu ra. Chạy từ thư mục gốc với nhóm phụ thuộc `dev`.

```bash
uv run --extra dev python -m pytest -q tests/unit/application/test_input_skills.py
```

Lệnh dưới gửi từng câu trong [bộ 32 câu](../../data/eval/domain/input-normalization-v1.json) tới Gemini. Đáp án chỉ dùng sau khi nhận kết quả. Mỗi lần chạy có thể phát sinh phí. Bỏ bộ lọc `-k test_free_text_regression` để chạy thêm các ca phủ định, giả định, nhầm đơn vị và nhiều kiện.

```bash
RUN_BAGGAGE_LLM_EVAL=1 uv run --extra dev python -m pytest -q \
  tests/integration/input/test_llm_normalization.py -k test_free_text_regression
```
