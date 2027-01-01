"""Second-pass review of generated strings. No document or local catalogue is sent."""

import collections
from base import TREE, CACHE, call, batch, save, read, norm, dump

raw = read(CACHE / "generated.json")
values = collections.defaultdict(dict)
for seq, (p, k, vi, en, *aliases) in enumerate(raw):
    if norm(vi) not in values[k]:
        values[k][norm(vi)] = [seq, vi, en]


def filter_one(k):
    r = TREE[k]
    items = list(values[k].values())
    known = {n for n, _, _ in items}
    title = r["group"] + " / " + r["name"]
    role = """Bạn là biên tập viên từ điển song ngữ tìm kiếm về hành lý hàng không. Chỉ rà soát khái niệm, không nêu quy định. Bỏ nội dung ngoài phạm vi. Tuyệt đối không lặp cùng khái niệm, không biến thuộc tính như màu sắc, trọng lượng và mức dung tích thành tên vật phẩm. Giữ đa dạng, chỉ chọn tên rõ nghĩa, có thật, có thể liên quan đến hành lý cá nhân, dịch vụ hành lý, hải quan. Bỏ tên không rõ, hàng công nghiệp, nơi chốn, thương hiệu, đơn vị đo, hướng dẫn, hạn mức, từ bịa hoặc phân loại sai. Tách vật phẩm độc lập và phụ kiện. Không lấy loài sinh học quá chuyên biệt. """
    if k[0] == "A":
        role += """Lập danh sách tình huống liên quan trực tiếp đến câu hỏi kiểm tra hành lý ở sân bay và trong khoang. Bỏ thao tác vụn vặt như nhai, ngồi xuống, mở nắp, các bước quy trình, tên đồ đứng riêng, ý định không gắn với đối tượng. Đặt tên tình huống bằng cụm từ hành động có đủ ngữ cảnh. Ưu tiên ngôn ngữ hành khách. Viết lại 3 đến 7 tình huống đại diện khác nhau, có thể bổ sung nếu thiếu. Ví dụ với việc xếp đồ trên ghế riêng thì chỉ nói đặt chỗ cho nhạc cụ hoặc cố định hành lý trên ghế, không nói đến việc khách ngồi. """
    else:
        role += """Chọn tất cả loại vật phẩm cụ thể hữu ích đã liệt kê trong danh sách, gộp trùng. Đừng liệt kê sản phẩm không thể mang như nhà, thiết bị công nghiệp cỡ lớn, đồ nội thất cồng kềnh hay phương tiện đường bộ cỡ lớn. Không ép đủ số lượng. Xác định chính xác ranh giới của nhánh. """
    role += """Chỉ trả JSON {"rows":[[số thứ tự cũ, tên Việt chuẩn, English name, tên đồng nghĩa VI nếu có], ...]}. Dùng số -1 với tên thay thế khi không có ứng viên cũ thích hợp. Mỗi dòng đại diện cho một khái niệm. Xóa từ đồng nghĩa có nghĩa rộng hơn hoặc chỉ là từ liên quan. Tránh thuật ngữ bóng bẩy. Không bao giờ đưa cách chế tạo hay sử dụng vật phẩm nguy hiểm."""
    prompt = (
        f"Chỉ giữ đúng nhóm «{title}». Cột đầu phải dùng chỉ số gốc đã cho hoặc -1, mỗi dòng một khái niệm.\\n"
        + dump(items)
    )

    def check(o):
        rows = o.get("rows")
        if not isinstance(rows, list):
            return False
        cleaned = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                continue
            if not all(isinstance(z, str) and z.strip() for z in row[1:3]):
                continue
            try:
                n = int(row[0])
            except (TypeError, ValueError):
                n = -1
            cleaned.append(
                [
                    n if n in known else -1,
                    row[1].strip(),
                    row[2].strip(),
                    *(a.strip() for a in row[3:5] if isinstance(a, str) and a.strip()),
                ]
            )
        o["rows"] = cleaned
        return bool(cleaned)

    return call("clean-" + k, role, prompt, 3000, check, 0.0)


if __name__ == "__main__":
    results = batch(filter_one, TREE, 13)
    save(CACHE / "selected.json", {k: v["rows"] for k, v in results.items()})
    print(sum(len(o["rows"]) for o in results.values()))
