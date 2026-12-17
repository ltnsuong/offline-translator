"""File-format handlers. Each has extract(path, src_lang) -> [{text, meta}] and
rebuild(path, segments, out_path, tgt_lang) -> [output paths]."""
from pathlib import Path

from . import docx_fmt, pdf_fmt, txt_fmt, xlsx_fmt

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
HANDLERS = {".docx": docx_fmt, ".xlsx": xlsx_fmt, ".pdf": pdf_fmt, ".txt": txt_fmt, ".md": txt_fmt}
SUPPORTED = sorted(set(HANDLERS) | IMAGE_EXT)


def kind_of(filename):
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in HANDLERS:
        return ext[1:]
    raise ValueError(f"Unsupported file type {ext}. Supported: {', '.join(SUPPORTED)}")


def image_to_pdf(image_path, pdf_path):
    """Wrap a scan/photo (multi-page TIFF too) into a PDF so it goes through the scan pipeline.
    Each picture is put on a page of real paper size (from the scanner's DPI, or A4 when a phone
    photo has none), turned upright from the phone's rotation tag, so fonts, tables and margins
    are measured correctly."""
    import io
    import pymupdf
    from PIL import Image, ImageOps, ImageSequence
    pdf = pymupdf.open()
    with Image.open(image_path) as im:
        for frame in ImageSequence.Iterator(im):
            f = ImageOps.exif_transpose(frame.copy())
            if f.mode not in ("RGB", "L"):
                f = f.convert("RGB")
            w, h = f.size
            dpi = (frame.info.get("dpi") or (0, 0))[0]
            try:
                dpi = float(dpi)
            except (TypeError, ValueError):
                dpi = 0
            pw = w / dpi * 72 if 100 <= dpi <= 1200 else 0
            if not (300 <= pw <= 1300):               # no usable DPI: assume an A4 sheet
                pw = 595.0 if h >= w else 842.0
            ph = pw * h / w
            buf = io.BytesIO()
            if image_path.lower().endswith((".jpg", ".jpeg")) and f.mode in ("RGB", "L"):
                f.save(buf, "JPEG", quality=95)
            else:
                f.save(buf, "PNG")
            page = pdf.new_page(width=pw, height=ph)
            page.insert_image(page.rect, stream=buf.getvalue())
    pdf.save(pdf_path)
    return pdf_path


def handler_for(path):
    return HANDLERS[Path(path).suffix.lower()]
