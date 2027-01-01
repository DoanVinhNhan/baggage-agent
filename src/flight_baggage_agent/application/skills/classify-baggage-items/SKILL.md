---
name: classify-baggage-items
description: Xác định ý định, từng vật, từng kiện và nhãn trong danh mục khi đọc câu hỏi hành lý.
---

# Xác định hành lý và vật phẩm

Đọc cả câu trước khi lập danh sách. Phân biệt kiểm tra một vật với kiểm tra toàn bộ hành lý. “Laptop trong vali ký gửi” có thể chỉ hỏi về laptop. Khi hỏi về chính vali, hạn mức, số kiện hoặc danh sách bên trong, dùng ý định kiểm tra cả hành lý.

Chỉ chọn xách tay hoặc ký gửi khi có căn cứ trong câu hoặc gợi ý của ứng dụng. “Máy tính xách tay” là tên thiết bị. Nếu người dùng so sánh hai cách mang, nói chung chung “đưa lên máy bay” hoặc mâu thuẫn với gợi ý, để `intent` là null và giữ đoạn cần làm rõ. Giữ vị trí riêng của từng vật khi biết.

Dùng `raw_name` trích nguyên văn và `normalized_name` là tên ngắn tiếng Việt. Đối chiếu ý nghĩa của vật với danh mục đi kèm. Chọn mã nhóm và nhóm con có trong cùng một dòng, kèm `confidence` từ 0 đến 1. Bỏ nhóm con khi thiếu căn cứ. Một vật có thể thuộc nhiều nhóm, ví dụ nước mắm vừa là chất lỏng vừa là thực phẩm. Nếu nghi lỗi chính tả, đặt `needs_confirmation` và giữ tên gốc trong `unresolved_mentions`. Với vật chưa xác định, để danh sách nhóm trống, tên chuẩn là null và giữ tên gốc trong phần cần làm rõ.

Đánh số vật và kiện theo thứ tự xuất hiện, bắt đầu từ `item-1` và `bag-1`. Tách hai vật cùng loại khi khác số đo. Gắn mã vật vào đúng một kiện khi có căn cứ. Không biến mô tả kiện, số hiệu chuyến bay hoặc câu khai tổng số kiện thành vật phẩm. Không đếm hai lần khi người dùng khai hai kiện rồi mô tả từng kiện.
