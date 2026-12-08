# Kiểm thử và nghiệm thu

## Các lớp kiểm thử

### Unit test

- Chuẩn hóa đơn vị, dung tích, khối lượng và Wh.
- Tách nhiều vật phẩm trong một câu.
- Đối sánh ontology và giữ tên gốc.
- Ưu tiên rule và phát hiện nguồn xung đột.
- Token cache, refresh threshold và redaction.
- Deduplication theo `message_id`.

### Integration test

- Retrieval trả đúng nguồn theo vật phẩm, hãng, hành trình và hiệu lực.
- Rule engine nhận dữ liệu chuẩn hóa và trả trạng thái đúng.
- API gọi orchestrator và verifier đúng.
- Identity client lấy và làm mới JWT.
- Broker worker send, receive, ACK và retry.
- Registry health và lifecycle phản ánh readiness.

### End-to-end test

- Một vật xách tay có đủ dữ liệu.
- Một vật ký gửi bị cấm.
- Vật có điều kiện và cần hỏi thêm.
- Toàn bộ hành lý xách tay có vật vi phạm và vượt hạn mức.
- Toàn bộ hành lý ký gửi có vấn đề đóng gói.
- Request từ Agent khác qua Broker, response có `reply_to`, sau đó ACK thành công.

## Ca kiểm thử nghiệp vụ tối thiểu

- Pin dự phòng có Wh rõ ràng.
- Pin chỉ có V và mAh.
- Chất lỏng có nhiều vật chứa.
- Bình xịt và bình áp suất.
- Đồ uống có cồn.
- Dao hoặc kéo.
- Thuốc và thiết bị y tế.
- Hành trình có quá cảnh.
- Chuyến bay liên danh khác hãng khai thác.
- Nguồn pháp luật và hãng mâu thuẫn.
- Nguồn hết hiệu lực.

## Ca kiểm thử Auth và Broker

- Token hợp lệ, đúng audience và đủ scope.
- Thiếu token hoặc token hết hạn trả 401.
- Sai audience trả 401.
- Thiếu scope trả 403.
- `from` khác `sub` trả 403.
- `agent_id` receive hoặc ACK khác `sub` trả 403.
- Message bị gửi lặp không tạo kết quả lặp.
- Mất mạng tạm thời có reconnect và retry giới hạn.
- ACK chỉ được gửi sau khi xử lý.
- Không có token hoặc secret trong log.

## Đánh giá dữ liệu và retrieval

- Tỷ lệ tài liệu có metadata đầy đủ.
- Tỷ lệ chunk truy ngược được về nguồn và trang.
- Recall nguồn đúng trên bộ câu hỏi chuẩn.
- Tỷ lệ ontology map đúng tên vật phẩm.
- Tỷ lệ phát hiện văn bản hết hiệu lực hoặc bị thay thế.
- Không trộn quy định xách tay với ký gửi.

## Đánh giá trải nghiệm

- Người dùng có thể bắt đầu bằng một câu tự do.
- Không yêu cầu bốn trường bối cảnh ngay từ đầu.
- Câu hỏi bổ sung ngắn và có lý do rõ ràng.
- Kết luận, điều kiện và hành động được tách rõ.
- Nguồn có thể mở hoặc nhận diện được.
- Khi không chắc chắn, hệ thống không tạo cảm giác kết luận tuyệt đối.

## Điều kiện nghiệm thu M4 - tích hợp hạ tầng

- Agent hiện ONLINE ổn định trên Registry.
- JWT được làm mới tự động mà không ghi ra log.
- Hai Agent test gửi, nhận và ACK qua Broker thành công.
- Test 401, 403, duplicate và reconnect đạt.
- Dò được request-response bằng trace và message ID.
- Không có credential, secret hoặc token trong Git.

