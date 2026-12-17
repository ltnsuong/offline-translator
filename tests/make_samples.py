"""Creates sample documents (Word, Excel, digital PDF, scanned PDF, image) for testing."""
import sys
from pathlib import Path

from docx import Document
from docx.shared import Pt, RGBColor
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
import pymupdf

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def make_docx(path):
    d = Document()
    d.sections[0].header.paragraphs[0].text = "Daily Drilling Report – Block 09/24"
    d.add_heading("Well Completion Report", level=1)
    p = d.add_paragraph("The well ")
    r = p.add_run("HA-3X")
    r.bold = True
    p.add_run(" reached a total depth of 3,250 m on 12 March 2025.")
    p2 = d.add_paragraph("Gas lift valve was replaced. ")
    r2 = p2.add_run("Pressure test passed.")
    r2.italic = True
    r2.font.color.rgb = RGBColor(0xC0, 0, 0)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Parameter"
    t.cell(0, 1).text = "Value"
    t.cell(1, 0).text = "Reservoir pressure"
    t.cell(1, 1).text = "285 bar"
    d.add_paragraph("Pressure test passed.")
    d.add_paragraph("The well HA-3X reached a total depth of 3,250 m on 12 March 2025.")
    d.save(path)


def make_xlsx(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Well", "Depth, m", "Status"])
    ws.append(["HA-3X", 3250, "Completed"])
    ws.append(["BL-1P", 2980, "Under testing"])
    ws["E1"] = "=SUM(B2:B3)"
    wb.save(path)


def make_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="dj", fontfile=FONT)
    page.insert_font(fontname="djb", fontfile=FONT_B)
    page.insert_text((72, 80), "Geological Report", fontname="djb", fontsize=18)
    page.insert_textbox(pymupdf.Rect(72, 110, 520, 200),
                        "The reservoir consists of fractured granite basement. Porosity ranges from 2% to 8% "
                        "and permeability is mainly controlled by fractures.", fontname="dj", fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 220, 520, 300),
                        "Recommendation: drill the appraisal well BL-2X in Q3 2026.", fontname="dj", fontsize=11)
    page.draw_rect(pymupdf.Rect(60, 60, 535, 320), color=(0, 0, 0.6), width=1)
    doc.save(path)


def make_scan_image(path, lines, size=(1700, 1100)):
    img = Image.new("RGB", size, "white")
    dr = ImageDraw.Draw(img)
    fb = ImageFont.truetype(FONT_B, 48)
    f = ImageFont.truetype(FONT, 36)
    y = 100
    for i, ln in enumerate(lines):
        dr.text((120, y), ln, font=fb if i == 0 else f, fill="black")
        y += 90 if i == 0 else 60
    img.save(path)


def make_scan_pdf(path, img_path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=396)
    page.insert_image(page.rect, filename=img_path)
    doc.save(path)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "samples")
    out.mkdir(exist_ok=True)
    make_docx(out / "report_en.docx")
    make_xlsx(out / "wells_en.xlsx")
    make_pdf(out / "geology_en.pdf")
    make_scan_image(out / "scan_ru.png", [
        "ОТЧЁТ О БУРЕНИИ",
        "Скважина ТН-2Х пробурена до глубины 3250 м.",
        "Давление в пласте составляет 285 бар.",
        "Испытание на герметичность прошло успешно."])
    make_scan_image(out / "scan_vi.png", [
        "BÁO CÁO ĐỊA CHẤT",
        "Giếng khoan HA-3X đã đạt độ sâu 3250 m.",
        "Áp suất vỉa là 285 bar.",
        "Đề nghị khoan giếng thẩm lượng trong quý 3."])
    make_scan_pdf(out / "scan_ru.pdf", str(out / "scan_ru.png"))
    print("samples in", out)


# ------------------------------------------------------------ scanned official letter (layout tests)
SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
SERIF_B = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
SERIF_I = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf"

LETTER_BODY = [
    "Căn cứ Hợp đồng chia sản phẩm dầu khí Lô 09/24 đã được ký kết giữa các bên, Tổng công ty đề nghị "
    "Nhà điều hành khẩn trương rà soát sản lượng khai thác dự kiến của mỏ Hoa Mai và gửi báo cáo "
    "đánh giá lại trữ lượng trước ngày 15 tháng 12 năm 2026.",
    "Kết quả thử vỉa giếng HA-3X cho thấy lưu lượng khí ổn định, độ rỗng trung bình của đá móng nứt nẻ "
    "khoảng 3,5% và độ thấm thay đổi theo hệ thống khe nứt. Đề nghị bổ sung các số liệu dưới đây.",
]
LETTER_TABLE = [["STT", "Chỉ tiêu", "Giá trị"], ["1", "Áp suất vỉa ban đầu", "285 bar"],
                ["2", "Lưu lượng khí", "1,25 triệu m3/ngày"], ["3", "Độ rỗng trung bình", "3,5%"]]


def make_letter_image(dpi=300):
    from PIL import Image, ImageDraw, ImageFont
    W, H = int(8.27 * dpi), int(11.69 * dpi)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    pt = lambda p: int(p / 72 * dpi)
    f = {k: ImageFont.truetype(v, pt(12)) for k, v in (("r", SERIF), ("b", SERIF_B), ("i", SERIF_I))}
    big = ImageFont.truetype(SERIF_B, pt(15))
    L, R = int(0.9 * dpi), W - int(0.8 * dpi)
    mid = W // 2

    def centered(text, font, cx, y, fill="black"):
        w = d.textlength(text, font=font)
        d.text((cx - w / 2, y), text, font=font, fill=fill)

    y = int(0.7 * dpi)
    lh = pt(18)
    # two-column letterhead
    lcx, rcx = (L + mid) // 2 - pt(20), (mid + R) // 2 + pt(10)
    centered("TẬP ĐOÀN DẦU KHÍ SAO MAI", f["r"], lcx, y)
    centered("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", f["b"], rcx, y)
    centered("CÔNG TY THĂM DÒ KHAI THÁC BIỂN", f["b"], lcx, y + lh)
    centered("Độc lập - Tự do - Hạnh phúc", f["b"], rcx, y + lh)
    centered("Số: 1576/SM-TDKT", f["r"], lcx, y + 2 * lh + pt(6))
    date = "Hà Nội, ngày 23 tháng 11 năm 2026"
    d.text((R - d.textlength(date, font=f["i"]), y + 2 * lh + pt(6)), date, font=f["i"], fill="black")
    y += 4 * lh + pt(10)
    centered("THÔNG BÁO", big, W // 2, y)
    centered("Về việc phê duyệt kế hoạch khai thác năm 2027", f["b"], W // 2, y + pt(22))
    y += pt(60)
    d.text((L + pt(40), y), "Kính gửi: Liên doanh Sao Mai", font=f["r"], fill="black")
    y += lh + pt(8)
    # justified body paragraphs
    for para in LETTER_BODY:
        words, line = para.split(), []
        lines = []
        for w in words:
            if d.textlength(" ".join(line + [w]), font=f["r"]) > (R - L - pt(30)) and line:
                lines.append(line)
                line = [w]
            else:
                line.append(w)
        lines.append(line)
        for i, ln in enumerate(lines):
            x0 = L + (pt(30) if i == 0 else 0)
            width = R - x0
            if i < len(lines) - 1 and len(ln) > 1:
                gap = (width - sum(d.textlength(w, font=f["r"]) for w in ln)) / (len(ln) - 1)
                x = x0
                for w in ln:
                    d.text((x, y), w, font=f["r"], fill="black")
                    x += d.textlength(w, font=f["r"]) + gap
            else:
                d.text((x0, y), " ".join(ln), font=f["r"], fill="black")
            y += lh
        y += pt(6)
    # ruled table
    y += pt(6)
    colx = [L, L + pt(60), L + pt(300), R]
    rh = pt(24)
    for r, row in enumerate(LETTER_TABLE):
        for c, cell in enumerate(row):
            font = f["b"] if r == 0 else f["r"]
            d.text((colx[c] + pt(6), y + r * rh + pt(5)), cell, font=font, fill="black")
    for r in range(len(LETTER_TABLE) + 1):
        d.line([(colx[0], y + r * rh), (colx[-1], y + r * rh)], fill="black", width=3)
    for x in colx:
        d.line([(x, y), (x, y + len(LETTER_TABLE) * rh)], fill="black", width=3)
    y += len(LETTER_TABLE) * rh + pt(24)
    # signature block (right) with red stamp
    centered("KT. TỔNG GIÁM ĐỐC", f["b"], rcx, y)
    centered("PHÓ TỔNG GIÁM ĐỐC", f["b"], rcx, y + lh)
    sx, sy, rr = rcx - pt(40), y + lh + pt(10), pt(42)
    d.ellipse([sx - rr, sy, sx + rr, sy + 2 * rr], outline=(200, 30, 30), width=pt(3))
    d.ellipse([sx - rr + pt(9), sy + pt(9), sx + rr - pt(9), sy + 2 * rr - pt(9)], outline=(200, 30, 30), width=pt(1))
    centered("TCT TDKT", ImageFont.truetype(SERIF_B, pt(9)), sx, sy + rr - pt(6), fill=(200, 30, 30))
    centered("Nguyễn Văn An", f["b"], rcx, y + lh + pt(110))
    return img


def make_letter_scan(path, quality="good"):
    """The letter as a scanned PDF: 'good' = colour office scan, 'fax' = black & white 150 dpi."""
    import io
    import numpy as np
    from PIL import Image, ImageFilter
    img = make_letter_image(300).rotate(0.3, fillcolor="white", resample=Image.BICUBIC)
    if quality == "fax":
        g = img.convert("L").resize((img.width // 2, img.height // 2), Image.BILINEAR)
        a = np.asarray(g).astype(np.float32) + np.random.default_rng(3).normal(0, 18, (g.height, g.width))
        img = Image.fromarray(np.where(a > 150, 255, 0).astype(np.uint8)).convert("RGB")
    else:
        img = img.filter(ImageFilter.GaussianBlur(0.5))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)
    return path
