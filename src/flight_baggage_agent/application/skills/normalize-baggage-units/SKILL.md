---
name: normalize-baggage-units
description: Gắn số đo vào đúng vật hoặc kiện và quy đổi các đơn vị khi câu nhập có số lượng, kích thước, khối lượng, dung tích hoặc thông số pin.
---

# Số đo và đơn vị

Trích nguyên cụm gốc vào `raw_value`. Ghi số đã đổi vào `value` theo đơn vị của trường. Dùng số nguyên cho số lượng và dấu chấm thập phân cho giá trị JSON. Phân biệt dấu tách hàng nghìn trong “20.000 mAh” với dấu thập phân trong “3,7 V”. Nếu có nhiều cách hiểu, giữ đoạn cần hỏi lại.

| Đích | Cách đổi |
| --- | --- |
| kg | Chia số gam cho 1.000 |
| cm | Chia số mm cho 10 hoặc nhân số mét với 100 |
| ml | Nhân số lít với 1.000 |
| mAh | Nhân số Ah với 1.000 |
| Wh | Nhân số kWh với 1.000 |

Giữ riêng mAh, V và Wh. Chỉ ghi Wh khi người dùng nêu rõ. Không suy ra điện áp hay năng lượng từ tên thiết bị.

Trong “vali 7 kg đựng laptop nặng 2 kg”, kiện nặng 7 kg và laptop nặng 2 kg. Giữ riêng tổng khối lượng, khối lượng từng kiện và từng vật. Không chia tổng cho số kiện. Khi chỉ biết tổng ba chiều, để trống từng cạnh.

Phân biệt dung tích ghi trên chai, lượng còn lại và tổng thể tích. “Chai 120 ml còn một nửa” chỉ xác nhận dung tích chai. Với kéo, chỉ điền chiều dài lưỡi khi người dùng nói rõ phần lưỡi. Nếu số đo mâu thuẫn, bỏ giá trị đang tranh chấp và giữ các cụm gốc trong `unresolved_mentions`.
