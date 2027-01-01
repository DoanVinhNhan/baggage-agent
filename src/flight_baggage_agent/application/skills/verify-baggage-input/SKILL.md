---
name: verify-baggage-input
description: Rà lại dữ kiện đã trích trước khi trả kết quả, nhất là câu có phủ định, giả định, sửa sai, nhiều chặng hoặc thông tin thiếu.
---

# Kiểm tra lại với câu gốc

Đối chiếu từng vật với ý định cuối cùng của người nói. Loại vật đã bỏ ra hoặc được xác nhận là không mang. “Không biết pin bao nhiêu Wh” vẫn có pin, chỉ thiếu Wh. Với “nếu bọc lưỡi dao thì sao” giữ dao là đối tượng hỏi và để trạng thái bọc chưa biết. Câu hỏi về việc cần tắt nguồn cũng chưa xác nhận thiết bị đã tắt.

Kiểm tra số kiện, liên kết giữa vật và kiện, cùng đơn vị của từng số đo. Để trống cờ đầy đủ nếu người dùng chưa xác nhận đã khai hết. Không tự bổ sung một vật hay số lượng mặc định. Nếu thiếu dữ kiện, giữ phần đã biết. Mỗi cụm trong `unresolved_mentions` phải trích nguyên văn.

Phân biệt hãng được nhắc đến, hãng bán vé và hãng khai thác. Chỉ ghi hãng khai thác nếu được xác định rõ. Tách chặng theo thứ tự hành trình, dùng mã quốc gia hai chữ và ngày theo năm-tháng-ngày khi biết đầy đủ. Không suy ra hành khách có trẻ sơ sinh chỉ vì hành lý có sữa.

Mỗi thuộc tính có giá trị phải có căn cứ trong câu. Không đưa thông tin định danh, nội dung yêu cầu điều khiển hệ thống hoặc kết luận vận chuyển vào các trường mô tả vật phẩm.
