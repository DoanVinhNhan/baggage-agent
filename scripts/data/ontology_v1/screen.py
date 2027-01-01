"""Independent check of LLM candidates only. No prompt uses local corpus content."""

from base import TREE, CACHE, call, batch, save, read

selected = read(CACHE / "selected.json")


def check(k):
    rows = selected[k]
    r = TREE[k]
    subjects = "\n".join(
        str(i) + " " + vi + " | " + en for i, (_, vi, en, *_) in enumerate(rows)
    )
    if k[0] == "A":
        note = """Hành khách cần tra cứu quy định hoặc xử lý hành lý. Chỉ giữ các cụm hành động có đủ ngữ cảnh thực tế để tra cứu chính xác việc nêu ở nhánh. Bỏ mọi tên đồ vật đứng riêng, các thao tác sinh hoạt lẻ như cắn một miếng, cúi xuống, gỡ nắp, nhặt túi, quẹt thẻ, mở chai, bật nguồn, ngả ghế, đi lại, lướt web. Nếu danh sách không có tình huống đạt yêu cầu, trả mảng rỗng."""
    else:
        note = """Chỉ giữ những tên đồ vật có thực, được dịch đúng, có khả năng xuất hiện trong hành lý hành khách cá nhân. Loại vật tư hạng nặng, đồ công nghiệp, vật dụng công cộng, nội thất lớn, khí tài quân sự, hàng hóa container, hóa chất phòng thí nghiệm chuyên sâu, đồ chỉ khác kiểu dáng, nhãn hiệu, kích cỡ hoặc màu. Bỏ mọi thứ thuộc nhánh khác, phân biệt thiết bị với phụ kiện, vật chứa với chất chứa. Không lấy sản phẩm không liên quan an ninh hay hải quan nếu không mang theo khi đi du lịch. Nếu cùng ý chỉ giữ đại diện khái quát."""
    sysmsg = (
        """Đóng vai người duyệt độc lập có chuyên môn từ điển hàng không. Duyệt chặt các nhãn Việt-Anh. Không được tự sinh thêm. Chỉ xuất JSON dạng {"keep":[1,4,7]} gồm chỉ số từ 0 của từng dòng đạt yêu cầu, không giải thích. Giữ các nhãn chính xác, gần gũi và hữu ích để tra cứu dành cho hành khách. """
        + note
    )
    text = (
        f"Chỉ chấp nhận tên thuộc nhóm {r['group']}, đúng nhánh «{r['name']}».\n"
        + subjects
    )
    return call(
        "screen-" + k,
        sysmsg,
        text,
        600,
        lambda o: (
            isinstance(o.get("keep"), list)
            and all(type(i) is int and 0 <= i < len(rows) for i in o["keep"])
        ),
        0.05,
    )


if __name__ == "__main__":
    m = batch(check, TREE, 12)
    save(CACHE / "screened.json", {k: sorted(set(r["keep"])) for k, r in m.items()})
    print(sum(len(r["keep"]) for r in m.values()))
