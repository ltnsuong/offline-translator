"""PDF and scans: each text block is translated and written back into the same place on the page,
in a font that covers Vietnamese and Cyrillic, shrunk if needed to fit the original box.

- Digital PDFs: text is read directly from the file.
- Scanned PDFs and images: each page is OCR'd with Tesseract; the original words are painted over
  and the translation is placed on top. An editable DOCX is produced as well."""
import os
import re
from html import escape
from pathlib import Path

import logging

import pymupdf

from .. import config, ocr

FONT_CANDIDATES = [
    # macOS
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", None),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None),
    # Linux / tests
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    # Windows
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
]
MIN_TEXT_CHARS = 25   # a page with less real text than this is treated as a scan


def _font():
    for regular, bold in FONT_CANDIDATES:
        if os.path.exists(regular):
            return regular, (bold if bold and os.path.exists(bold) else regular)
    return None, None


def _css_and_archive():
    regular, bold = _font()
    if not regular:
        return "* {font-family: sans-serif;}", None
    arch = pymupdf.Archive()
    arch.add(open(regular, "rb").read(), "reg.ttf")
    arch.add(open(bold, "rb").read(), "bold.ttf")
    css = ("@font-face {font-family: tf; src: url(reg.ttf);} "
           "@font-face {font-family: tf; src: url(bold.ttf); font-weight: bold;} "
           "* {font-family: tf; margin: 0; padding: 0; line-height: 1.15;}")
    return css, arch


def _is_scanned(page):
    text = page.get_text("text").strip()
    return len(re.sub(r"\s", "", text)) < MIN_TEXT_CHARS and bool(page.get_images())


def _color_hex(c):
    return "#%06x" % (c if isinstance(c, int) else 0)


def _digital_blocks(page):
    out = []
    d = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    for b in d["blocks"]:
        if b.get("type") != 0:
            continue
        lines, sizes, colors, bolds = [], [], [], []
        for ln in b["lines"]:
            t = "".join(s["text"] for s in ln["spans"])
            if t.strip():
                lines.append(t.strip())
            for s in ln["spans"]:
                if s["text"].strip():
                    sizes.append(round(s["size"], 1))
                    colors.append(s["color"])
                    bolds.append(bool(s["flags"] & 16) or "bold" in s["font"].lower())
        text = ""
        for ln in lines:
            if text.endswith("-") and ln[:1].islower():
                text = text[:-1] + ln
            else:
                text = (text + " " + ln).strip()
        if not re.search(r"[^\W\d_]", text):
            continue
        size = max(set(sizes), key=sizes.count) if sizes else 10
        out.append({"text": text, "bbox": list(b["bbox"]), "size": size,
                    "color": _color_hex(max(set(colors), key=colors.count) if colors else 0),
                    "bold": sum(bolds) > len(bolds) / 2 if bolds else False})
    return out


def _ocr_engine(ai=None):
    """'vision' (AI vision model in Ollama + layout) or 'tesseract'.
    ai: the document's own choice (True/False); None = follow Settings."""
    from .. import config, ocr_vision
    choice = config.load_settings().get("ocr_engine", "auto")
    want_ai = ai if ai is not None else choice == "vision"
    if want_ai and ocr_vision.available():
        return "vision"
    return "tesseract"            # with the app's own layout analysis and accent correction


def _layout_paths(path):
    p = Path(path)
    return p.parent / "layout.json", p.parent / "scan_assets"


NOTES = {}        # path -> a note for the user about how the document was read


def ocr_workers(n_pages):
    """How many pages to read at once: one per CPU core, keeping one core free, at most 4."""
    forced = os.environ.get("OTRANSLATE_OCR_WORKERS")
    if forced:
        return max(1, min(n_pages, int(forced)))
    cores = os.cpu_count() or 1
    if cores < 2:
        return 1
    return max(1, min(n_pages, max(2, cores - 1), 4))


def _ocr_parallel(path, pages, src_lang, assets, n_total, progress):
    """Read the scanned pages with Tesseract, several at a time. Returns {page number: (blocks, extras)}."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from .. import ocr_vision, vi_fix
    workers = ocr_workers(len(pages))
    if workers < 2:
        return {}
    if src_lang == "vi":
        vi_fix.fix_text("khởi động")              # load the dictionaries once, before the threads start
    job = ocr_vision.current_job()

    def one(pno):
        ocr_vision.set_job(job)
        if ocr_vision.aborted():
            raise RuntimeError("The document was deleted while it was being read")
        d = pymupdf.open(path)                   # each thread has its own copy of the file
        try:
            return ocr.ocr_page(d[pno], src_lang, assets_dir=assets, pno=pno)
        finally:
            d.close()

    old = os.environ.get("OMP_THREAD_LIMIT")
    os.environ["OMP_THREAD_LIMIT"] = "1"          # each Tesseract uses one core, so they don't fight
    out, done = {}, 0
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(one, p): p for p in pages}
            for f in as_completed(futs):
                out[futs[f]] = f.result()
                done += 1
                if progress:
                    progress(done, n_total, f"{done} of {len(pages)} scanned pages read ({workers} at a time)")
    finally:
        if old is None:
            os.environ.pop("OMP_THREAD_LIMIT", None)
        else:
            os.environ["OMP_THREAD_LIMIT"] = old
    return out


def extract(path, src_lang="en", force_ocr=False, progress=None, ai=None):
    import json
    from .. import scanlayout
    doc = pymupdf.open(path)
    scanned_pages = [pno for pno, page in enumerate(doc) if force_ocr or _is_scanned(page)]
    engine = _ocr_engine(ai) if scanned_pages else "none"
    if scanned_pages and not ocr.available():
        raise RuntimeError("This PDF is a scan and no OCR engine is installed. "
                           "Mac: brew install tesseract tesseract-lang. Windows: run install.bat again.")
    layout_file, assets = _layout_paths(path)
    layout = {"pages": {}}
    segs = []
    # Standard OCR: read several scanned pages at the same time (one Tesseract per CPU core).
    pre = _ocr_parallel(path, scanned_pages, src_lang, assets, len(doc), progress) \
        if engine == "tesseract" and len(scanned_pages) > 1 else {}
    for pno, page in enumerate(doc):
        from .. import ocr_vision
        if ocr_vision.aborted():
            raise RuntimeError("The document was deleted while it was being read")
        scanned = pno in scanned_pages
        extras = {"tables": [], "images": [], "margins": None}
        if pno in pre:
            blocks, extras = pre[pno]
        elif scanned:
            use_vision = engine == "vision"
            note = (lambda t, _p=pno: progress(_p, len(doc), t)) if progress else None
            try:
                blocks, extras = ocr.ocr_page(page, src_lang, assets_dir=assets, pno=pno,
                                              vision=use_vision, note=note)
            except Exception as e:
                from .. import ocr_vision
                if not (use_vision and isinstance(e, ocr_vision.VisionError)):
                    raise
                logging.warning("AI reading unavailable (%s); using Tesseract", e)
                NOTES[str(path)] = f"AI reading stopped ({e}); read with the standard OCR instead"
                engine = "tesseract"
                blocks, extras = ocr.ocr_page(page, src_lang, assets_dir=assets, pno=pno)
        else:
            blocks = _digital_blocks(page)
        layout["pages"][str(pno)] = {"size": [page.rect.width, page.rect.height], **extras}
        for b in blocks:
            meta = {"page": pno, "bbox": b["bbox"], "size": b["size"],
                    "color": b.get("color", "#000000"), "bold": b.get("bold", False), "scanned": scanned,
                    "ocr": "tesseract" if scanned else "",
                    "conf": b.get("conf"), "unsure": b.get("unsure", []),
                    "align": b.get("align", "left"), "kind": b.get("kind", "para"),
                    "line_boxes": b.get("line_boxes"), "fixed": b.get("fixed", []),
                    "reader": b.get("reader"), "tess_text": b.get("tess_text")}
            if b.get("kind") == "cell":
                meta["cell"] = [b["table"], b["row"], b["col"]]
            elif b.get("group") is not None:
                meta["group"], meta["gcol"] = b["group"], b["col"]
            elif b.get("lrow") is not None:
                meta["lrow"] = b["lrow"]
            segs.append({"text": b["text"], "meta": meta})
        if progress:
            progress(pno + 1, len(doc))
    if scanned_pages:
        layout_file.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf-8")
    if engine == "vision" or NOTES.get(str(path), "").startswith("AI reading stopped"):
        from .. import ocr_vision
        ocr_vision.unload()
    return segs


def rebuild(path, segments, out_path, tgt_lang, with_docx=True):
    doc = pymupdf.open(path)
    css, arch = _css_and_archive()
    by_page = {}
    for s in segments:
        if (s.get("target") or "").strip() or s["meta"].get("clear"):
            by_page.setdefault(s["meta"]["page"], []).append(s)
    for pno, segs in by_page.items():
        page = doc[pno]
        scanned = any(s["meta"].get("scanned") for s in segs)
        for s in segs:
            r = _cell_inner(s["meta"]) if s["meta"].get("kind") == "cell" and scanned else pymupdf.Rect(s["meta"]["bbox"])
            page.add_redact_annot(r, fill=(1, 1, 1) if scanned else None)
        kwargs = {"images": pymupdf.PDF_REDACT_IMAGE_PIXELS if scanned else pymupdf.PDF_REDACT_IMAGE_NONE}
        if hasattr(pymupdf, "PDF_REDACT_LINE_ART_NONE"):
            kwargs["graphics"] = pymupdf.PDF_REDACT_LINE_ART_NONE
        page.apply_redactions(**kwargs)
        all_boxes = [pymupdf.Rect(x["meta"]["bbox"]) for x in segments if x["meta"]["page"] == pno]
        for s in segs:
            m = s["meta"]
            if m.get("clear"):
                continue                     # merged into the previous block: just erased
            if m.get("kind") == "cell":
                r = _cell_inner(m) if m.get("scanned") else pymupdf.Rect(m["bbox"])
            else:
                r = _room_sideways(pymupdf.Rect(m["bbox"]), m, all_boxes, page.rect) \
                    if len(m.get("line_boxes") or [1]) <= 1 else pymupdf.Rect(m["bbox"])
                r = _room_below(r, all_boxes, page.rect)
            text = escape(re.sub(r"</?g\d+>", "", s["target"]))
            style = (f"font-size:{m['size']}pt; color:{m.get('color', '#000000')};"
                     f"{' font-weight:bold;' if m.get('bold') else ''}"
                     f" text-align:{m.get('align', 'left')};")
            html = f'<p style="{style}">{text}</p>'
            spare, _scale = page.insert_htmlbox(r, html, css=css, archive=arch, scale_low=0.6)
            if spare < 0:
                # Still too long: allow the box to grow downwards a little.
                r2 = pymupdf.Rect(r.x0, r.y0, r.x1, min(page.rect.y1 - 10, r.y1 + r.height))
                page.insert_htmlbox(r2, html, css=css, archive=arch, scale_low=0)
    doc.save(out_path, garbage=3, deflate=True)
    outputs = [out_path]
    if with_docx:
        docx_path = str(Path(out_path).with_suffix(".docx"))
        from .scan_docx import build as build_docx
        build_docx(path, segments, docx_path, tgt_lang)
        outputs.append(docx_path)
    return outputs


def _cell_inner(m):
    """Inside of a scanned table cell, so erasing the old text keeps the table's ruling lines."""
    x0, y0, x1, y1 = m["bbox"]
    return pymupdf.Rect(x0 + 3, y0 + 3, x1 - 3, y1 - 3)


def _room_sideways(r, m, boxes, page_rect):
    """A one-line block (title, heading, signature) is often cut tight around the original words.
    Give a longer translation room to the side - keeping its alignment - before shrinking it."""
    left_lim, right_lim = page_rect.x0 + 36, page_rect.x1 - 36
    for b in boxes:
        if b == r or b.y1 <= r.y0 + 1 or b.y0 >= r.y1 - 1:
            continue                                    # not on the same row
        if b.x1 <= r.x0:
            left_lim = max(left_lim, b.x1 + 6)
        elif b.x0 >= r.x1:
            right_lim = min(right_lim, b.x0 - 6)
    left_lim, right_lim = min(left_lim, r.x0), max(right_lim, r.x1)
    align = m.get("align", "left")
    if align == "center":
        grow = min(r.x0 - left_lim, right_lim - r.x1)
        return pymupdf.Rect(r.x0 - grow, r.y0, r.x1 + grow, r.y1)
    if align == "right":
        return pymupdf.Rect(left_lim, r.y0, r.x1, r.y1)
    return pymupdf.Rect(r.x0, r.y0, right_lim, r.y1)


def _room_below(r, boxes, page_rect):
    """Grow the box down to the next block below it (or the bottom margin), so a longer
    translation flows into free space instead of being shrunk."""
    limit = page_rect.y1 - 36
    for b in boxes:
        if b.y0 >= r.y1 - 1 and b.x0 < r.x1 and b.x1 > r.x0 and b != r:
            limit = min(limit, b.y0 - 2)
    return pymupdf.Rect(r.x0, r.y0, r.x1, max(r.y1, limit))
