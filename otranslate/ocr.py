"""OCR for scanned pages with Tesseract (runs locally). Returns paragraphs with their position."""
import re
import io
import os
import shutil
import statistics
import sys

from . import config

DPI = 300
LOCAL_TESSDATA = config.ROOT / "tessdata"     # high-accuracy language files installed next to the app
LOW_CONFIDENCE = 88                           # segment average below this (0-100) -> "OCR unsure"
LOW_WORD = 60                                 # a word below this is highlighted for checking
WINDOWS_TESSERACT = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
]


def _setup():
    import pytesseract
    if not shutil.which("tesseract") and sys.platform.startswith("win"):
        for exe in WINDOWS_TESSERACT:
            if os.path.exists(exe):
                pytesseract.pytesseract.tesseract_cmd = exe
                break
    return pytesseract


def _tess_config():
    # Language files shipped next to the app win over the system ones (set via TESSDATA_PREFIX,
    # which avoids quoting problems with paths containing spaces on Windows).
    if (LOCAL_TESSDATA / "eng.traineddata").exists():
        os.environ["TESSDATA_PREFIX"] = str(LOCAL_TESSDATA)
    return ""


def available():
    try:
        _setup().get_tesseract_version()
        return True
    except Exception:
        return False


def tess_langs(src_lang):
    """Vietnamese alone reads accents best (measured); Russian gets English too for Latin names."""
    pytesseract = _setup()
    have = set(pytesseract.get_languages(config=_tess_config()))
    want = {"vi": ["vie"], "ru": ["rus", "eng"], "en": ["eng"]}.get(src_lang, ["eng"])
    use = [l for l in want if l in have]
    if not use:
        raise RuntimeError(f"Tesseract has no language data for {want}. "
                           "Mac: ./update_ocr_models.sh  Windows: update_ocr_models.bat")
    return "+".join(use)


def model_quality():
    """'best' when the high-accuracy language files are installed next to the app."""
    f = LOCAL_TESSDATA / "vie.traineddata"
    return "best" if f.exists() and f.stat().st_size > 9_000_000 else "standard"


# ------------------------------------------------------------ image clean-up before OCR
# Measured on Vietnamese test scans (good scan, grey scan, fax, poor 100-dpi fax, phone photo):
#  - evening out the lighting rescues photos and shaded scans (0% -> 100% words on a phone photo);
#  - black-and-white faxes additionally gain from de-speckling + Otsu threshold (accented words 81% -> 88%).

def _otsu(a):
    import numpy as np
    hist = np.bincount(a.ravel(), minlength=256).astype(float)
    p = hist / hist.sum()
    om, mu = np.cumsum(p), np.cumsum(p * np.arange(256))
    return int(np.argmax((mu[-1] * om - mu) ** 2 / (om * (1 - om) + 1e-9)))


def _flatten(gray, dpi):
    """Divide by a blurred estimate of the paper so shadows and uneven light disappear."""
    import numpy as np
    from PIL import Image, ImageFilter, ImageOps
    r = max(15, int(dpi / 12))
    bg = gray.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(r))
    a = np.asarray(gray, dtype=np.float32)
    b = np.asarray(bg, dtype=np.float32) + 1
    out = np.clip(a / b * 255, 0, 255).astype(np.uint8)
    return ImageOps.autocontrast(Image.fromarray(out), cutoff=1)


def is_bilevel(gray):
    """True for fax-like pages that are already (almost) pure black and white."""
    import numpy as np
    a = np.asarray(gray)
    return float(((a < 40) | (a > 215)).mean()) > 0.97


def clean_image(img, dpi=DPI):
    try:
        import numpy as np  # noqa: F401
    except ImportError:          # older install without numpy: read the page as it is
        return img
    import numpy as np
    from PIL import Image, ImageFilter, ImageOps
    gray = ImageOps.grayscale(img)
    bilevel = is_bilevel(gray)
    flat = _flatten(gray, dpi)
    if not bilevel:
        return flat
    flat = flat.filter(ImageFilter.MedianFilter(3))
    a = np.asarray(flat)
    return Image.fromarray(np.where(a > _otsu(a), 255, 0).astype(np.uint8))


def _join_lines(texts):
    text = ""
    for ln in texts:
        if text.endswith("-") and ln[:1].islower():
            text = text[:-1] + ln          # re-join hyphenated words
        else:
            text = (text + " " + ln).strip()
    return text


SIZE_FACTOR = 0.86     # median word-box height (pt) / font size, calibrated on 12-15 pt Vietnamese text


def ocr_page(page, src_lang, assets_dir=None, pno=0, vision=False, note=None):
    """Read a scanned page with its layout. Returns (blocks, extras):
    blocks: [{text, bbox (pt), size, bold, align, kind: para|line|cell, conf, unsure, table/row/col, group/col}]
    vision=True: the text of each block is then re-read by the local AI vision model (ocr_vision).
    extras: {"tables": [{bbox, rows, cols} in pt], "images": [{file, bbox (pt)}]}"""
    import statistics as st
    pytesseract = _setup()
    from PIL import Image
    from . import scanlayout as sl
    try:
        import numpy as np
    except ImportError:
        np = None

    pix = page.get_pixmap(dpi=DPI)
    rgb = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    clean = clean_image(rgb, DPI)
    sx, sy = page.rect.width / pix.width, page.rect.height / pix.height
    to_pt = lambda b: [b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy]

    tables, mask, images, table_img = [], None, [], None
    if np is not None:
        rgb_a = np.asarray(rgb)
        stamps = sl.colored_regions(rgb_a, DPI)
        a = np.array(clean.convert("L"))
        if stamps:                                    # coloured ink (stamps, signatures) is not text
            a[sl.colored_mask(rgb_a)] = 255
        mask = a <= 128 if sl.is_bw(a) else sl.black_mask(Image.fromarray(a))
        tables, linemask = sl.detect_tables(mask, DPI)
        if tables:                                    # ruling lines confuse OCR: hide them
            a[linemask] = 255
            table_img = Image.fromarray(a.copy())
            for t in tables:                          # cells are read one by one below
                x0, y0, x1, y1 = (int(v) for v in t["bbox"])
                a[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = 255
        clean = Image.fromarray(a)
        for k, box in enumerate(stamps):
            entry = {"file": None, "bbox": to_pt(box)}
            if assets_dir is not None:
                assets_dir.mkdir(parents=True, exist_ok=True)
                f = assets_dir / f"p{pno}_img{k}.png"
                _stamp_png(rgb, box).save(f)
                entry["file"] = f.name
            images.append(entry)

    data = pytesseract.image_to_data(clean, lang=tess_langs(src_lang),
                                     config=f"--psm 3 -c preserve_interword_spaces=1 {_tess_config()}",
                                     output_type=pytesseract.Output.DICT)
    words = []
    for i, w in enumerate(data["text"]):
        w = (w or "").strip()
        try:
            conf = float(data["conf"][i])
        except ValueError:
            conf = -1
        if not w or conf < 0:
            continue
        x, y, ww, hh = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append({"text": w, "conf": conf, "box": [x, y, x + ww, y + hh], "h": hh,
                      "key": (data["block_num"][i], data["par_num"][i], data["line_num"][i])})

    rest = words
    # ---- ruled tables: read every cell on its own (keeps single digits and short numbers)
    cells = {}
    for ti, t in enumerate(tables):
        for r in range(len(t["rows"]) - 1):
            for c in range(len(t["cols"]) - 1):
                pad = 4
                x0, x1 = int(t["cols"][c]) + pad, int(t["cols"][c + 1]) - pad
                y0, y1 = int(t["rows"][r]) + pad, int(t["rows"][r + 1]) - pad
                if x1 - x0 < 8 or y1 - y0 < 8:
                    continue
                crop = table_img.crop((x0, y0, x1, y1))
                if np is not None and (np.asarray(crop) < 128).mean() < 0.002:
                    continue                                    # empty cell
                cd = pytesseract.image_to_data(crop, lang=tess_langs(src_lang),
                                               config=f"--psm 6 {_tess_config()}",
                                               output_type=pytesseract.Output.DICT)
                if not _real_text(cd["text"]):
                    # Only symbols came back (a lone "2" read as "^"): try again as one short
                    # line with a white border, which Tesseract handles much better.
                    from PIL import ImageOps
                    for scale, psm in ((1, 6), (1, 7), (2, 7)):
                        big = crop.resize((crop.width * scale, crop.height * scale)) if scale > 1 else crop
                        big = ImageOps.expand(big, 40, fill=255)
                        cd2 = pytesseract.image_to_data(big, lang=tess_langs(src_lang),
                                                        config=f"--psm {psm} {_tess_config()}",
                                                        output_type=pytesseract.Output.DICT)
                        if _real_text(cd2["text"]):
                            for k in ("left", "top"):
                                cd2[k] = [max(0, (v - 40) // scale) for v in cd2[k]]
                            for k in ("width", "height"):
                                cd2[k] = [v // scale for v in cd2[k]]
                            cd = cd2
                            break
                for i, w in enumerate(cd["text"]):
                    w = (w or "").strip()
                    try:
                        conf = float(cd["conf"][i])
                    except ValueError:
                        conf = -1
                    if not w or conf < 0:
                        continue
                    bx, by = cd["left"][i] + x0, cd["top"][i] + y0
                    cells.setdefault((ti, r, c), []).append({
                        "text": w, "conf": conf, "h": cd["height"][i],
                        "box": [bx, by, bx + cd["width"][i], by + cd["height"][i]],
                        "key": (cd["block_num"][i], cd["par_num"][i], cd["line_num"][i])})

    fix_vi = src_lang == "vi" and config.load_settings().get("fix_accents", True)

    def make_line(ws):
        ws = sorted(ws, key=lambda w: w["box"][0])
        box = [min(w["box"][0] for w in ws), min(w["box"][1] for w in ws),
               max(w["box"][2] for w in ws), max(w["box"][3] for w in ws)]
        fixes = []
        if fix_vi:
            from . import vi_fix
            texts, fixes = vi_fix.fix_words([w["text"] for w in ws], [w["conf"] for w in ws])
            for w, t in zip(ws, texts):
                w["text"] = t
        return {"words": ws, "text": " ".join(w["text"] for w in ws), "bbox": box,
                "height": st.median(w["h"] for w in ws), "fixes": fixes}

    lines_by_key = {}
    for w in rest:
        lines_by_key.setdefault(w["key"], []).append(w)
    _move_strays(lines_by_key)
    lines = {}
    for k, ws in lines_by_key.items():
        ws = sorted(ws, key=lambda w: w["box"][0])
        h = st.median(w["h"] for w in ws)
        gaps = [b["box"][0] - a["box"][2] for a, b in zip(ws, ws[1:])]
        normal = st.median(gaps) if gaps else h
        part, n = [ws[0]], 0
        for prev, w in zip(ws, ws[1:]):
            gap = w["box"][0] - prev["box"][2]
            if gap > max(1.5 * h, 3.5 * normal) and not (prev is ws[0] and _is_marker(prev["text"])):
                # a column gap, not a word space (but "1.   Ông ..." keeps its number)
                lines[k + (n,)] = make_line(part)
                part, n = [], n + 1
            part.append(w)
        lines[k + (n,)] = make_line(part)
    cell_lines = {}
    for key, ws in cells.items():
        rows = {}
        for w in ws:
            rows.setdefault(w["key"], []).append(w)
        cell_lines[key] = sorted((make_line(v) for v in rows.values()), key=lambda ln: ln["bbox"][1])
    if mask is not None:
        sl.mark_bold(list(lines.values()) + [ln for v in cell_lines.values() for ln in v], mask)

    def block(lns, kind, box=None):
        ws = [w for ln in lns for w in ln["words"]]
        if fix_vi and len(lns) > 1:
            # again over the whole block: a word pair split over two lines ("về dâu" / "khí")
            from . import vi_fix
            texts, more = vi_fix.fix_words([w["text"] for w in ws], [w["conf"] for w in ws])
            if more:
                for w, t in zip(ws, texts):
                    w["text"] = t
                for ln in lns:
                    ln["text"] = " ".join(w["text"] for w in ln["words"])
                lns[-1]["fixes"] = list(lns[-1].get("fixes", [])) + more
        h = st.median(w["h"] for w in ws)
        conf = st.mean(w["conf"] for w in ws)
        fixed_new = {f[1] for ln in lns for f in ln.get("fixes", [])}
        unsure = [w["text"] for w in ws if w["conf"] < LOW_WORD and any(ch.isalpha() for ch in w["text"])
                  and w["text"].strip(".,;:()“”\"'") not in fixed_new]
        box = box or [min(ln["bbox"][0] for ln in lns), min(ln["bbox"][1] for ln in lns),
                      max(ln["bbox"][2] for ln in lns), max(ln["bbox"][3] for ln in lns)]
        bold = sum(1 for ln in lns if ln.get("bold")) > len(lns) / 2
        return {"text": _tidy_marker(_join_lines([ln["text"] for ln in lns])), "bbox_px": box,
                "line_boxes": [ln["bbox"] for ln in lns], "kind": kind,
                "size": round(max(6.0, min(28.0, h * sy / SIZE_FACTOR)), 1),
                "bold": bold, "color": "#000000", "conf": round(conf, 1), "unsure": unsure[:20],
                "fixed": [list(f) for ln in lns for f in ln.get("fixes", [])][:30], "_lines": lns}

    # ---- paragraphs: keep short lines (letterheads, addresses, signatures) as separate segments
    paras = {}
    for (b, p_, l_, part), ln in lines.items():
        paras.setdefault((b, p_, part if part else 0), []).append(ln)
    all_boxes = [ln["bbox"] for ln in lines.values()]
    left, right = sl.content_margins(all_boxes, pix.width)
    width = max(1.0, right - left)
    out = []
    for key in sorted(paras, key=lambda k: min(ln["bbox"][1] for ln in paras[k])):
        lns = sorted(paras[key], key=lambda ln: ln["bbox"][1])
        widths = [ln["bbox"][2] - ln["bbox"][0] for ln in lns]
        short = max(widths) < width * 0.62
        centred = len(lns) > 1 and len({round(((ln["bbox"][0] + ln["bbox"][2]) / 2) / (width * 0.03)) for ln in lns}) == 1
        bold_mix = len({bool(ln.get("bold")) for ln in lns}) > 1
        if len(lns) > 1 and (short or centred or bold_mix):
            out += [block([ln], "line") for ln in lns]
        else:
            # a short line inside a paragraph ends it (e.g. "Kính gửi: ..." above the body text)
            pw = max(widths)
            cur = []
            for i, ln in enumerate(lns):
                if cur and (_starts_item(ln["text"]) or _caps(ln["text"]) != _caps(cur[-1]["text"])):
                    # "2. Ông ..." / "- Phiên họp ..." = new item; a CAPITALS heading is its own block
                    out.append(block(cur, "para" if len(cur) > 1 else "line"))
                    cur = []
                cur.append(ln)
                if i < len(lns) - 1 and (ln["bbox"][2] - ln["bbox"][0]) < pw * 0.75:
                    out.append(block(cur, "para" if len(cur) > 1 else "line"))
                    cur = []
            if cur:
                out.append(block(cur, "para" if len(cur) > 1 else "line"))
    out = [b for b in out if sum(ch.isalnum() for ch in b["text"]) >= 2 or
           (b["kind"] == "cell" and any(ch.isalnum() for ch in b["text"]))]
    for (ti, r, c), lns in sorted(cell_lines.items()):
        t = tables[ti]
        box = [t["cols"][c], t["rows"][r], t["cols"][c + 1], t["rows"][r + 1]]
        b = block(lns, "cell", box=[box[0] + 2, box[1] + 2, box[2] - 2, box[3] - 2])
        b.update({"table": ti, "row": r, "col": c})
        out.append(b)

    out = _join_continuations(out, block, width)
    for b in out:
        b.pop("_lines", None)

    # ---- columns and alignment
    flow = [b for b in out if b["kind"] != "cell"]
    for b in flow:
        b["bbox"] = b["bbox_px"]
    sl.column_groups(flow, pix.width)
    line_h = st.median([ln["height"] for ln in lines.values()]) if lines else 40
    sl.merge_stacked_groups(flow, line_h)
    sl.row_lists(flow, right - left)
    regions = sl.column_regions(flow, left, right)
    col_align = sl.column_alignment(flow, regions)
    for b in out:
        if b["kind"] == "cell":
            b["align"] = "left"
        elif id(b) in col_align:
            b["align"] = col_align[id(b)]
        else:
            b["align"] = sl.alignment(b["bbox_px"], b["line_boxes"], left, right,
                                      sl.half_region(b["bbox_px"], left, right))
        b["bbox"] = [v - 1 if i < 2 else v + 1 for i, v in enumerate(to_pt(b["bbox_px"]))]
        b["line_boxes"] = [to_pt(lb) for lb in b["line_boxes"]]
        del b["bbox_px"]
    out = _reading_order(out)
    if vision:
        from . import ocr_vision
        view = Image.fromarray(a) if np is not None else clean     # stamps removed; tables blanked
        ocr_vision.reread_blocks(view, out, 1 / sx, src_lang, note=note,
                                 table_img=table_img if table_img is not None else view)
    extras = {"tables": [{"bbox": to_pt(t["bbox"]), "rows": [v * sy for v in t["rows"]],
                          "cols": [v * sx for v in t["cols"]]} for t in tables],
              "images": images, "margins": [left * sx, right * sx]}
    return out, extras


def _stamp_png(rgb, box):
    """Only the coloured ink of a stamp, on a transparent background, so the black text that
    was printed under it (signature title, name) is not copied into the picture."""
    import numpy as np
    crop = np.array(rgb.crop(tuple(int(v) for v in box)).convert("RGB"))
    from . import scanlayout as sl
    keep = sl.colored_mask(crop)
    # soften: also keep pixels right next to the ink (anti-aliased edges)
    k = keep.copy()
    k[1:, :] |= keep[:-1, :]; k[:-1, :] |= keep[1:, :]; k[:, 1:] |= keep[:, :-1]; k[:, :-1] |= keep[:, 1:]
    alpha = np.where(k, 255, 0).astype(np.uint8)
    rgba = np.dstack([crop, alpha])
    from PIL import Image
    return Image.fromarray(rgba, "RGBA")


def _real_text(words):
    """True if OCR found a real letter or digit (not just marks like ^ ' ~ that Unicode calls letters)."""
    import unicodedata
    return any(ch.isdigit() or (ch.isalpha() and unicodedata.category(ch) != "Lm")
               for w in words for ch in (w or ""))


_MARKER = re.compile(r"^[(\[]?(\d{1,3}|[a-zđ]|[IVXivx]{1,4})[.):,\]_]+$|^\d{1,3}$|^[-–•+*]$")
_ITEM = re.compile(r"^\s*([(\[]?(\d{1,3}|[a-zđ]|[IVX]{1,4})[.),\]]+\s|[-–•+]\s)")


def _is_marker(word):
    """'1.', '2)', 'a.', 'IV.', '-' ... - the number or bullet at the start of a list line."""
    return bool(_MARKER.match((word or "").strip()))


def _starts_item(text):
    return bool(_ITEM.match(text or ""))


def _reading_order(blocks):
    """Top to bottom; side-by-side columns stay together column by column; a row of a list
    ("1. Ông A, Trưởng Ban ..........  - Tổ trưởng") is read left to right."""
    group_top, row_top = {}, {}
    for b in blocks:
        y = b["bbox"][1]
        if b.get("group") is not None:
            group_top[b["group"]] = min(group_top.get(b["group"], y), y)
        if b.get("lrow") is not None and b["kind"] != "cell":
            row_top[b["lrow"]] = min(row_top.get(b["lrow"], y), y)

    def key(b):
        x, y = b["bbox"][0], b["bbox"][1]
        if b["kind"] == "cell":
            return (y, 0, b["row"], b["col"])
        if b.get("lrow") is not None:
            return (row_top[b["lrow"]], 0, 0, x)
        if b.get("group") is not None:
            return (group_top[b["group"]], 1, b["col"], y)
        return (y, 0, 0, x)
    tables_top = {}
    for b in blocks:
        if b["kind"] == "cell":
            tables_top[b["table"]] = min(tables_top.get(b["table"], b["bbox"][1]), b["bbox"][1])
    for b in blocks:                                  # keep each table in one piece
        if b["kind"] == "cell":
            b["_t"] = tables_top[b["table"]]
    out = sorted(blocks, key=lambda b: (b["_t"], 0, b["row"], b["col"]) if b["kind"] == "cell" else key(b))
    for b in out:
        b.pop("_t", None)
    return out


def _caps(text):
    """A heading in CAPITALS: mostly capitals AND at least two real words (with vowels) -
    a line of abbreviations like 'KTĐT, QTNL (e-copy);' is not a heading."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 4 or sum(c.isupper() for c in letters) / len(letters) <= 0.8:
        return False
    from .vi_fix import base
    words = [w for w in re.findall(r"[^\W\d_]+", text) if len(w) >= 2]
    return sum(1 for w in words if re.search(r"[aeiouyаеёиоуыэюя]", base(w))) >= 2


def _join_continuations(blocks, make_block, content_w=None):
    """Join a block to the one above when it obviously continues the same sentence: the one above
    does not end a sentence and this one starts with a small letter, right below it and in the same
    column. ('- Thời gian làm việc ... Từ ngày 02/12/2026 đến' + 'hết ngày 11/12/2026;')
    Translating half-sentences separately gives poor translations."""
    flow = sorted([b for b in blocks if b["kind"] != "cell"], key=lambda b: b["bbox_px"][1])
    cells = [b for b in blocks if b["kind"] == "cell"]
    out = []
    for b in flow:
        prev = out[-1] if out else None
        if prev is not None and _continues(prev, b, content_w):
            out[-1] = make_block(prev["_lines"] + b["_lines"], "para")
        else:
            out.append(b)
    return out + cells


def _continues(a, b, content_w=None):
    ta, tb = a["text"].rstrip(), b["text"].lstrip()
    if not ta or not tb or re.search(r"[.!?;:]$", ta) or (b.get("conf") or 0) < 50:
        return False
    ax0, ay0, ax1, ay1 = a["bbox_px"]
    bx0, by0, bx1, by1 = b["bbox_px"]
    h = max(1, (a["line_boxes"][-1][3] - a["line_boxes"][-1][1]))
    below = -0.3 * h <= by0 - ay1 <= 1.0 * h
    same_column = bx0 < ax1 and bx1 > ax0 and abs(bx0 - ax0) < 6 * h
    if not (below and same_column):
        return False
    if tb[0].islower():
        return True
    # a long heading in CAPITALS that wraps onto the next line ("..., MUA" / "SẮM VẬT TƯ ...")
    last_w = a["line_boxes"][-1][2] - a["line_boxes"][-1][0]
    return _caps(ta) and _caps(tb) and content_w is not None and last_w > 0.75 * content_w \
        and not _starts_item(tb)


def _move_strays(lines_by_key):
    import statistics as st
    """Tesseract sometimes puts a word on the line above or below it (often a list number
    like '1.' under a heading). Move such a word to the line it really sits on."""
    def cy(w):
        return (w["box"][1] + w["box"][3]) / 2
    strays = []
    for k, ws in list(lines_by_key.items()):
        if len(ws) < 2:
            continue
        h = st.median(w["h"] for w in ws)
        mid = st.median(cy(w) for w in ws)
        off = [w for w in ws if abs(cy(w) - mid) > 0.6 * h and _is_marker(w["text"])]
        keep = [w for w in ws if w not in off]
        if keep and off:
            strays += off
            lines_by_key[k] = keep
    for w in strays:
        best, dist = None, None
        for k, ws in lines_by_key.items():
            top, bot = min(x["box"][1] for x in ws), max(x["box"][3] for x in ws)
            if top <= cy(w) <= bot:
                d = min(abs(x["box"][0] - w["box"][2]) for x in ws)
                if dist is None or d < dist:
                    best, dist = k, d
        if best is not None:
            w["key"] = best
            lines_by_key[best].append(w)
        else:
            k = (w["key"][0], w["key"][1], 100000 + len(lines_by_key))
            w["key"] = k
            lines_by_key[k] = [w]


def _tidy_marker(text):
    """'1...' / '1,' / '3. _' at the start of a list line -> '1.' (OCR noise around list numbers)."""
    return re.sub(r"^(\d{1,3})(?:\.{2,}|,|\.?\s*_)(?=\s)", r"\1.", text)
