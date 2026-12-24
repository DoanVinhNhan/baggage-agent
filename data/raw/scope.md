# Phạm vi tài liệu hành lý

Mốc thu thập ngày 23/12/2026. Danh mục chính giữ 13 tài liệu nghiệp vụ cũ và bổ sung 100 tài liệu ở mức sơ bộ, gồm 33 tài liệu nghiệp vụ trong nước và của hai hãng, 67 tài liệu cho điểm đến và quá cảnh. Chưa có kết luận về hiệu lực của toàn bộ tài liệu. Thời điểm thu thập khác với ngày có hiệu lực.

## Cách tra

- [29 tình huống trong 7 nhóm](topic-coverage.csv) cho biết mã nguồn để tra và dữ kiện cần kiểm tra thêm. Một tài liệu có thể hỗ trợ nhiều nhóm.
- [Phạm vi từng nguồn](source-scope.csv) liên kết mã với URL, tệp và SHA-256. Bốn dòng `existing` trỏ đến tài liệu đã có trong kho. URL đối chiếu có thể là một bản đăng khác. Mã kiểm tra ứng với tệp trong kho.
- [Điểm đến](route-coverage.csv) phân biệt cơ quan nhập cảnh, sân bay, điểm soi chiếu lại và hồ sơ thuốc. Ô trống biểu thị chưa có căn cứ tương ứng. Nhiều mã nguồn trong một ô cách nhau bằng dấu cách.

Chọn hãng khai thác theo chặng cho quy định vận chuyển của Vietnam Airlines (VN) và Vietjet Air (VJ). Mã VN trong trường quốc gia chỉ Việt Nam. Kiểm tra quyền theo vé và điều kiện liên danh riêng. Chỉ xét yêu cầu nhập cảnh khi khách hoặc hành lý thực sự qua cửa khẩu. Phân biệt được vận chuyển, được dùng trong cabin, phải khai báo và được phép nhập.

## Mạng bay và giới hạn

Danh sách gồm 104 sân bay trên [bản đồ đường bay từ Việt Nam](https://www.flightconnections.com/flights-from-vietnam-vn) và 10 điểm bổ sung qua lịch bay, chuyến đã ghi nhận hoặc thông báo thuê chuyến. Mỗi dòng là một sân bay đến, không liệt kê hết cặp sân bay đi và đến. Tính cả tuyến theo mùa và WSI dự kiến. Chỉ tính điểm đến của chặng không dừng, bỏ các điểm chỉ đến được sau khi dừng ở nước khác. Lịch thay đổi và các chuyến thuê bao có thể chưa được liệt kê hết. Kiểm tra lại theo ngày và số chuyến.

Trong 40 thị trường, 38 có ít nhất một tài liệu sơ bộ trong danh mục chính. Một nguồn về thuốc hay thực phẩm chỉ chứng minh phạm vi đó. Iran có hồ sơ thuốc kiểm soát. Nepal có bản quét hải quan chờ đọc. Tại Dubai cần tra bản hướng dẫn mới thay bản lịch sử 2014. Với Doha chưa đủ căn cứ cho hàng miễn thuế mua ở nước khác qua soi chiếu lại. Áp dụng tài liệu EU và EAEU theo các mã vùng đã liệt kê, sau đó kiểm tra ngoại lệ quốc gia.

## Tài liệu tham khảo và rà soát

Danh mục riêng reference_catalog.json chứa 76 tài liệu chưa duyệt. Trong đó có 18 tài liệu quốc tế dùng chung, 32 hồ sơ thuốc INCB theo nơi đến và 26 tài liệu cần đối chiếu khác. Các bản dịch, bản lịch sử, giao diện tra cứu và bản quét chưa đọc không đủ làm căn cứ độc lập. Rà giấy phép trước khi phân phối hoặc gửi ra ngoài. Đối với IATA và ICAO, ghi nhận đúng ấn bản, các sửa đổi tiếp theo và yêu cầu áp dụng tại điểm đi, quá cảnh, điểm đến.

Không nhập tự động danh mục tham khảo. Trước khi chuyển một nguồn vào catalog.json, xác minh văn bản gốc, ngày hiệu lực, quyền sử dụng, phạm vi, các ngoại lệ và bản trùng. Kiểm tra lại tiêu đề cột, chú thích của bảng hoặc trang quét. Cần đối chiếu quan hệ giữa các danh mục vật phẩm nguy hiểm của Việt Nam. Không suy ra quyền gộp hành lý, quyền sử dụng CPAP trên chuyến bay hay điều kiện túi gel từ nội dung chung về vận chuyển.

Thư mục collection/policy chứa bản thu mới cho danh mục chính. Các bản đối chiếu giới hạn quyền sử dụng lưu cục bộ trong `collection/reference/`. Repo chỉ lưu danh mục, URL và mã kiểm tra của nhóm này. Trong 27 bản HTML mới của Vietnam Airlines, thẻ định vị phiên tải đã được loại bỏ trước khi chia sẻ. [Lịch sử mã kiểm tra](checksum-history.csv) lưu cả mã trước và sau khi bỏ thẻ. Bảy tệp HTML có từ trước vẫn giữ nguyên như bản Git. Mã kiểm tra trong danh mục được đối chiếu lại với bản lưu sau khi xác nhận nội dung trích xuất khớp hoàn toàn với dữ liệu trang đã có. Hai trang có nội dung động tại Ma Cao và Israel được lưu dạng văn bản hiển thị. Dùng phạm vi trong catalog khi nhập lại dữ liệu, đặc biệt với giới hạn sân bay và loại hành trình. Danh mục chỉ mô tả dữ liệu nguồn, chưa thể hiện trạng thái lập chỉ mục.

Trong 21 bản HTML, các thẻ chứa mã phiên hoặc khóa dịch vụ của trang nguồn đã được loại bỏ trước khi chia sẻ. Nội dung trích xuất của từng trang khớp với bản đã lập chỉ mục.
