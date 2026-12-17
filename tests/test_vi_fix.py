"""Vietnamese OCR accent fixer: fixes real OCR mistakes, never changes correct text."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from otranslate import vi_fix  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok &= bool(cond)


# OCR output -> what was printed (from real scans of official letters)
FIXES = [
    ("V/v: Điều chỉnh thời gian tiền hành Kỳ họp 12", "V/v: Điều chỉnh thời gian tiến hành Kỳ họp 12"),
    ("Hội đông SMJ.", "Hội đồng SMJ."),
    ("TL. TỎNG GIÁM ĐÓC", "TL. TỔNG GIÁM ĐỐC"),
    ("KT. TRƯỞNG BAN QUẢN LÝ HỢP ĐÔNG", "KT. TRƯỞNG BAN QUẢN LÝ HỢP ĐỒNG"),
    ("DẦU KHÍ VÀ PHÁT TRIỀN DỰ ÁN E&P", "DẦU KHÍ VÀ PHÁT TRIỂN DỰ ÁN E&P"),
    ("CHUẨN BỊ TÀI LIỆU CHO KỲ HỌP 12 HỘI ĐÓNG SMJ", "CHUẨN BỊ TÀI LIỆU CHO KỲ HỌP 12 HỘI ĐỒNG SMJ"),
    ("KẾ HOẠCH TÀI CHÍNH - KINH TẺ - ĐẢU TƯ", "KẾ HOẠCH TÀI CHÍNH - KINH TẾ - ĐẦU TƯ"),
    ("CÁC VĂN ĐÈ VỀ KẾ HOẠCH", "CÁC VẤN ĐỀ VỀ KẾ HOẠCH"),
    ("CHI PHÍ SẲN XUẤT, MUA SẮM VẶT TƯ THIẾT BỊ", "CHI PHÍ SẢN XUẤT, MUA SẮM VẬT TƯ THIẾT BỊ"),
    ("Đồi với các nội dung khác", "Đối với các nội dung khác"),
    ("về Thời gian tiền hành Kỳ họp", "về Thời gian tiến hành Kỳ họp"),       # read with 96% confidence
    ("đề nghị phối họp triển khai", "đề nghị phối hợp triển khai"),
    ("pháp luật vệ dâu khí và các Hợp đồng", "pháp luật về dầu khí và các Hợp đồng"),
    ("thực hiện đây đủ kết luận", "thực hiện đầy đủ kết luận"),
    ("bảo đảm tuyệt đôi an toàn", "bảo đảm tuyệt đối an toàn"),
]

CORRECT = """Trả lời công văn số BM-12-0815 ngày 14/09/2026 của Công ty Bình Minh, Phía tham gia Việt Nam có ý kiến như sau:
Phía tham gia Việt Nam đồng ý với đề xuất về thời gian tiến hành Phiên họp chính thức tại công văn nêu trên, theo đó:
Thời gian làm việc của Đoàn chuyên viên hai Phía: Từ ngày 02/12/2026 đến hết ngày 11/12/2026;
Phía tham gia Việt Nam trân trọng đề nghị Liên doanh Sao Mai phối hợp cập nhật, triển khai các công tác chuẩn bị liên quan.
Phía tham gia Việt Nam trân trọng cảm ơn sự phối hợp và hỗ trợ tích cực của Quý Cơ quan.
Đối với các nội dung khác tại công văn của Phía tham gia Việt Nam vẫn giữ nguyên, không thay đổi.
Kết quả thử vỉa giếng cho thấy lưu lượng khí ổn định, độ rỗng trung bình của đá móng nứt nẻ khoảng 3,5%.
Độ thấm thay đổi theo hệ thống khe nứt. Đề nghị bổ sung các số liệu dưới đây.
Căn cứ Hợp đồng chia sản phẩm dầu khí Lô 09/24 đã được ký kết giữa các bên, Tổng công ty đề nghị Nhà điều hành khẩn trương rà soát sản lượng khai thác dự kiến của mỏ.
Ông Nguyễn Văn Hùng, Trưởng Ban Thăm dò Khai thác, Tổ trưởng
Bà Trần Thị Bích Ngọc, Trưởng phòng Ban Kinh tế Đầu tư, Thành viên
Ông Lê Quang Huy, Phó Tổng giám đốc Tổng công ty, Trưởng đoàn
Ông Phạm Văn Đức, Phó Trưởng đoàn thường trực
Bà Võ Thị Thu Hà, Ông Đỗ Minh, Ông Hoàng Gia Bảo, Ông Bùi Trọng Nghĩa
Áp suất vỉa ban đầu, lưu lượng khí, độ rỗng trung bình, độ bão hòa nước
Tôi có ý kiến về việc này và mong anh xem xét lại trong tuần tới.
Chúng tôi đã gửi báo cáo cho bên mua vào tuần trước và đang chờ phản hồi.
Mỏ Hoa Mai thuộc Lô 09/24 ngoài khơi Việt Nam.
Công ty cần hoàn thành báo cáo trữ lượng trước ngày 15 tháng 12 năm 2026.
Giàn khoan đã khoan đến độ sâu 3.200 m và gặp tầng chứa cát kết.
Kế hoạch khai thác năm 2027 được Hội đồng thành viên phê duyệt.
Chi phí vận hành tăng do giá thuê tàu dịch vụ tăng mạnh.
Ban Quản lý Dự án Dầu khí
Nơi nhận: Như trên; Lưu VT, Ban Tổ chức Nhân sự.
Đề nghị các đơn vị gửi ý kiến bằng văn bản trước ngày 20/12/2026.
Cuộc họp sẽ được tổ chức tại trụ sở chính của Tập đoàn ở Hà Nội.
Đoàn công tác gồm đại diện Bộ Công Thương và Bộ Tài chính.
Mẫu lõi được gửi đi phân tích thạch học và địa hóa tại phòng thí nghiệm.
Áp suất đáy giếng giảm dần, cần xem xét giải pháp gaslift.
Văn bản này thay thế công văn số 2741 ngày 05/08/2026.
Hai bên thống nhất giữ nguyên tỷ lệ phân chia sản phẩm như cũ.
Xin trân trọng cảm ơn và kính chào.
Hà Nội, ngày 30 tháng 11 năm 2026
CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM
Độc lập - Tự do - Hạnh phúc
TỔNG CÔNG TY NĂNG LƯỢNG SAO MAI
KT. TỔNG GIÁM ĐỐC, PHÓ TỔNG GIÁM ĐỐC
TỔ 2 - CÁC VẤN ĐỀ VỀ KẾ HOẠCH TÀI CHÍNH - KINH TẾ - ĐẦU TƯ
TỔ 4 - CÁC VẤN ĐỀ VỀ TỔ CHỨC, NHÂN SỰ, LAO ĐỘNG, TIỀN LƯƠNG VÀ PHÁP LÝ
Anh ấy về nhà muộn vì phải làm thêm giờ ở công trường.
Bản đồ cấu trúc nóc tầng móng được cập nhật theo tài liệu địa chấn 3D mới.
Sản lượng dầu trung bình đạt 12 nghìn thùng mỗi ngày.""".splitlines()

# confidences Tesseract gave the wrong lower-case words in the real scan (others: 96)
UNSURE = {"tiền": 96, "đông": 86, "Đồi": 64, "họp": 80, "giềng": 70}
import csv  # noqa: E402
with open(Path(__file__).resolve().parents[1] / "glossary_starter.csv", encoding="utf-8") as f:
    CORRECT += [r["vi"] for r in csv.DictReader(f) if r.get("vi")]
CORRECT += ["lắp đặt, đấu nối, chạy thử", "dấu chấm và dấu nối", "mỗi ngày", "độ thấm", "do giá tăng", "bản đồ", "cố gắng", "có ý kiến", "về việc", "tiền lương", "hành chính",
            "tiền mặt", "đơn vị", "ý kiến đóng góp", "cấp có thẩm quyền", "các bên liên quan", "thời hạn", "mọi người"]

for wrong, right in FIXES:
    got, _ = vi_fix.fix_text(wrong, [UNSURE.get(w, 96) for w in wrong.split(" ")])
    check(got == right, f"fixes: {wrong!r} -> {got!r}")

changed = []
for line in CORRECT:
    got, ch = vi_fix.fix_text(line)                        # no confidences: plain text
    got2, ch2 = vi_fix.fix_text(line, [96] * len(line.split(" ")))    # read with high confidence
    if got != line or got2 != line:
        ch = ch or ch2
        changed.append((line, ch))
for line, ch in changed:
    print("   changed correct text:", line, ch)
check(not changed, f"correct Vietnamese is never changed ({len(CORRECT)} lines)")
_, ch = vi_fix.fix_text("Hai bên thống nhất mỗi ngày", [96, 96, 96, 96, 50, 96])
check(all(len(c) == 2 for c in ch), "every automatic change is reported (shown in Review)")

# glossary terms teach the fixer new words
vi_fix.add_terms(["giếng khai thác", "Hoa Mai"])
got, _ = vi_fix.fix_text("số giềng khai thác", [96, 70, 96, 96])
check(got == "số giếng khai thác", f"glossary terms are used: {got!r}")

print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
sys.exit(0 if ok else 1)
