"""Editable Word version of a scanned document, rebuilt with the original's layout:
page size and margins, alignment, bold, font sizes, spacing between blocks, side-by-side columns
(e.g. the letterhead of an official letter), ruled tables, and stamps/signatures as pictures."""
import json
import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER,
         "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}
FONT = "Times New Roman"          # the usual font of Vietnamese and Russian official documents
LANG = {"vi": "vi-VN", "en": "en-US", "ru": "ru-RU"}


def _text(seg):
    t = seg.get("target") or seg.get("text") or seg.get("source") or ""
    return re.sub(r"</?g\d+>", "", t).strip()


def _style_base(doc, tgt_lang):
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(12)
    rpr = st.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(a), FONT)
    lang = OxmlElement("w:lang")
    lang.set(qn("w:val"), LANG.get(tgt_lang, "en-US"))
    rpr.append(lang)
    pf = st.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing = 1.15


def _no_borders(table):
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "nil")
        borders.append(e)
    tbl_pr.append(borders)


def _set_widths(table, widths_pt):
    table.autofit = False
    for row in table.rows:
        for cell, w in zip(row.cells, widths_pt):
            cell.width = Pt(max(20, w))


def _para(container, seg, margin_left, space_before=0, in_cell=False, region_left=None, content_w=None, size=None):
    m = seg["meta"]
    p = container.add_paragraph() if not (in_cell and getattr(container, "_first_used", True) is False) else \
        container.paragraphs[0]
    if in_cell:
        container._first_used = True
    run = p.add_run(_text(seg))
    run.bold = bool(m.get("bold"))
    run.font.size = Pt(max(7, min(28, round((size or m.get("size", 12)) * 2) / 2)))
    pf = p.paragraph_format
    pf.alignment = ALIGN.get(m.get("align"), WD_ALIGN_PARAGRAPH.LEFT)
    pf.space_before = Pt(max(0, min(36, space_before)))
    if m.get("align") == "center" and not in_cell and content_w:
        x0, _, x1, _ = m["bbox"]
        shift = (x0 + x1) / 2 - (margin_left + content_w / 2)
        if abs(shift) > content_w * 0.08:                 # e.g. a signature block on the right half
            if shift > 0:
                pf.left_indent = Pt(min(2 * shift, content_w - (x1 - x0)))
            else:
                pf.right_indent = Pt(min(-2 * shift, content_w - (x1 - x0)))
    lb = m.get("line_boxes") or []
    base_left = region_left if region_left is not None else margin_left
    if m.get("align") in ("left", "justify") and not in_cell:
        x0 = min((b[0] for b in lb), default=m["bbox"][0]) if lb else m["bbox"][0]
        indent = x0 - base_left
        if indent > 8:
            pf.left_indent = Pt(indent)
        if len(lb) >= 2 and lb[0][0] - x0 > 8:                 # indented first line
            pf.first_line_indent = Pt(lb[0][0] - x0)
    return p


def _picture(doc, assets, img, margin_left, content_w, space_before):
    """A stamp or signature, floating at its place on the page over the text (transparent background), as on the original
    (an inline picture would push the signature lines apart and the letter onto an extra page)."""
    f = assets / (img.get("file") or "")
    if not img.get("file") or not f.exists():
        return
    x0, y0, x1, y1 = img["bbox"]
    p = doc.paragraphs[-1] if doc.paragraphs else doc.add_paragraph()
    run = p.add_run()
    run.add_picture(str(f), width=Pt(max(20, x1 - x0)))
    _float(run, Pt(x0), Pt(y0))


def _float(run, x, y):
    """Turn the run's inline picture into one anchored to the page at (x, y), over the text."""
    from docx.oxml import parse_xml
    inline = run._r.find(".//" + qn("wp:inline"))
    if inline is None:
        return
    extent = inline.find(qn("wp:extent"))
    graphic = inline.find(qn("a:graphic"))
    docpr = inline.find(qn("wp:docPr"))
    anchor = parse_xml(
        '<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="251659264" behindDoc="0" '
        'locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(x)}</wp:posOffset></wp:positionH>'
        f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(y)}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{extent.get("cx")}" cy="{extent.get("cy")}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
        f'<wp:docPr id="{docpr.get("id")}" name="{docpr.get("name")}"/>'
        '<wp:cNvGraphicFramePr/></wp:anchor>')
    anchor.append(graphic)
    inline.getparent().replace(inline, anchor)


def _body_sizes(segments):
    """Snap each block's font size to the page's main text size when it is close to it, so OCR
    noise does not give every line a different size; clearly bigger or smaller text keeps its size."""
    by_page = {}
    for s in segments:
        m = s["meta"]
        if m.get("kind") != "cell" and m.get("size"):
            by_page.setdefault(m["page"], []).append((len(_text(s)), m["size"]))
    body = {}
    for pg, items in by_page.items():
        items.sort(key=lambda x: x[1])
        total, acc = sum(n for n, _ in items), 0
        for n, sz in items:                       # size of the median character, not median line
            acc += n
            if acc >= total / 2:
                body[pg] = sz
                break
    for s in segments:
        m = s["meta"]
        b = body.get(m["page"])
        if b and m.get("size"):
            ratio = m["size"] / b
            m["size"] = round(b) if 0.8 <= ratio <= 1.25 else round(m["size"] * 2) / 2


def build(source_pdf, segments, out_path, tgt_lang):
    job_dir = Path(source_pdf).parent
    layout_file, assets = job_dir / "layout.json", job_dir / "scan_assets"
    layout = json.loads(layout_file.read_text(encoding="utf-8")) if layout_file.exists() else {"pages": {}}
    doc = Document()
    _style_base(doc, tgt_lang)
    segments = [dict(s, meta=dict(s["meta"])) for s in segments]
    _body_sizes(segments)

    pages = sorted({s["meta"]["page"] for s in segments} |
                   {int(k) for k, v in layout["pages"].items() if v.get("images")})
    first = True
    for pno in pages:
        info = layout["pages"].get(str(pno), {})
        page_w, page_h = info.get("size", [595, 842])
        segs = [s for s in segments if s["meta"]["page"] == pno and not s["meta"].get("clear") and _text(s)
                and not _handwriting(s)]
        flow_boxes = [s["meta"]["bbox"] for s in segs if s["meta"].get("kind") != "cell"]
        margins = info.get("margins") or [min((b[0] for b in flow_boxes), default=56),
                                          max((b[2] for b in flow_boxes), default=page_w - 56)]
        ml, mr = max(28, margins[0] - 4), max(28, page_w - margins[1] - 4)
        top = min((b[1] for b in [s["meta"]["bbox"] for s in segs]), default=56)
        if first:
            sec = doc.sections[0]
            sec.page_width, sec.page_height = Pt(page_w), Pt(page_h)
            sec.left_margin, sec.right_margin = Pt(ml), Pt(mr)
            sec.top_margin, sec.bottom_margin = Pt(max(28, top - 6)), Pt(42)
        content_w = page_w - ml - mr

        # elements in reading order: paragraphs, column groups, tables, pictures
        elements = []
        groups, tables, rows = {}, {}, {}
        for s in segs:
            m = s["meta"]
            if m.get("kind") == "cell":
                tables.setdefault(m["cell"][0], []).append(s)
            elif m.get("group") is not None:
                groups.setdefault(m["group"], []).append(s)
            elif m.get("lrow") is not None:
                rows.setdefault(m["lrow"], []).append(s)
            else:
                elements.append((m["bbox"][1], "para", s))
        for g, members in groups.items():
            elements.append((min(x["meta"]["bbox"][1] for x in members), "group", members))
        for r, members in rows.items():
            if len(members) == 1:
                elements.append((members[0]["meta"]["bbox"][1], "para", members[0]))
            else:
                elements.append((min(x["meta"]["bbox"][1] for x in members), "row", members))
        for t, cells in tables.items():
            elements.append((min(x["meta"]["bbox"][1] for x in cells), "table", (t, cells)))
        for img in info.get("images", []):
            elements.append((img["bbox"][1], "image", img))
        elements.sort(key=lambda e: e[0])
        if any(s["meta"].get("moved") for s in segs):
            # you moved paragraphs in the segment list: paragraphs follow the list order, in the same
            # slots, so tables and pictures stay where they are on the page
            rank = {id(x): k for k, x in enumerate(segments)}
            slots = [k for k, e in enumerate(elements) if e[1] == "para"]
            paras = sorted((elements[k] for k in slots), key=lambda e: rank.get(id(e[2]), 0))
            for k, e in zip(slots, paras):
                elements[k] = (elements[k][0], "para", e[2])

        if not first:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        first = False
        prev_bottom = max(28, top - 6)
        for y, kind, payload in elements:
            gap = max(0, y - prev_bottom - 2)
            if kind == "para":
                _para(doc, payload, ml, gap, content_w=content_w)
                prev_bottom = payload["meta"]["bbox"][3]
            elif kind == "image":
                _picture(doc, assets, payload, ml, content_w, gap)       # floats: takes no room
            elif kind == "row":
                _row(doc, payload, ml, gap)
                prev_bottom = max(x["meta"]["bbox"][3] for x in payload)
            elif kind == "group":
                _group(doc, payload, ml, content_w, gap)
                prev_bottom = max(x["meta"]["bbox"][3] for x in payload)
            else:
                t, cells = payload
                _table(doc, cells, info.get("tables", []), t, gap)
                prev_bottom = max(x["meta"]["bbox"][3] for x in cells)
    doc.save(out_path)
    return out_path


def _spacer(doc, gap):
    if gap > 3:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        r = p.add_run()
        r.font.size = Pt(max(1, min(36, gap * 0.8)))


def _group(doc, members, ml, content_w, gap):
    """Side-by-side columns as a borderless table; each column keeps its own lines and alignment."""
    _spacer(doc, gap)
    ncols = max(m["meta"]["gcol"] for m in members) + 1
    spans = []
    for c in range(ncols):
        col = [m["meta"]["bbox"] for m in members if m["meta"]["gcol"] == c]
        spans.append((min(b[0] for b in col), max(b[2] for b in col)) if col else None)
    # column widths from the gaps between columns
    bounds = [ml]
    for c in range(ncols - 1):
        a, b = spans[c], spans[c + 1]
        bounds.append((a[1] + b[0]) / 2 if a and b else ml + content_w * (c + 1) / ncols)
    bounds.append(ml + content_w)
    widths = [bounds[i + 1] - bounds[i] for i in range(ncols)]
    table = doc.add_table(rows=1, cols=ncols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _no_borders(table)
    _set_widths(table, widths)
    for c in range(ncols):
        cell = table.rows[0].cells[c]
        cell._first_used = False
        col = sorted((m for m in members if m["meta"]["gcol"] == c), key=lambda m: m["meta"]["bbox"][1])
        prev = None
        for m in col:
            sb = 0 if prev is None else m["meta"]["bbox"][1] - prev - 2
            _para(cell, m, ml, sb, in_cell=True, region_left=bounds[c])
            prev = m["meta"]["bbox"][3]


def _table(doc, cells, tables_info, t, gap):
    _spacer(doc, gap)
    nrows = max(c["meta"]["cell"][1] for c in cells) + 1
    ncols = max(c["meta"]["cell"][2] for c in cells) + 1
    info = tables_info[t] if t < len(tables_info) else None
    if info and len(info.get("rows", [])) - 1 >= nrows and len(info.get("cols", [])) - 1 >= ncols:
        nrows, ncols = len(info["rows"]) - 1, len(info["cols"]) - 1
        widths = [info["cols"][i + 1] - info["cols"][i] for i in range(ncols)]
    else:
        widths = []
        for c in range(ncols):
            col = [x["meta"]["bbox"] for x in cells if x["meta"]["cell"][2] == c]
            widths.append(max((b[2] - b[0] for b in col), default=80) + 8)
    table = doc.add_table(rows=nrows, cols=ncols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_widths(table, widths)
    sizes = sorted(c["meta"].get("size", 12) for c in cells)
    size = sizes[len(sizes) // 2]                       # one even size for the whole table
    for c in cells:
        _, r, k = c["meta"]["cell"]
        if r < nrows and k < ncols:
            cell = table.rows[r].cells[k]
            cell._first_used = False
            _para(cell, c, 0, 0, in_cell=True, size=size)


def _row(doc, members, ml, gap):
    """One line of a list: 'number  name, title  [tab]  - role' with tab stops where the parts were."""
    from docx.enum.text import WD_TAB_ALIGNMENT
    members = sorted(members, key=lambda m: m["meta"]["bbox"][0])
    first = members[0]
    p = _para(doc, first, ml, gap)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    base = ml + (p.paragraph_format.left_indent.pt if p.paragraph_format.left_indent else 0)
    for m in members[1:]:
        p.paragraph_format.tab_stops.add_tab_stop(Pt(max(0, m["meta"]["bbox"][0] - base)), WD_TAB_ALIGNMENT.LEFT)
        run = p.add_run("\t" + _text(m))
        run.bold = bool(m["meta"].get("bold"))
        run.font.size = Pt(max(7, min(28, round(m["meta"].get("size", 12) * 2) / 2)))
    return p


def _handwriting(seg):
    """Text the OCR could hardly read at all (handwritten numbers and dates, stamp ink) and that the
    user has not edited: leave it out of the Word file instead of printing garbage."""
    m = seg["meta"]
    if m.get("ocr_checked") or not m.get("scanned") or m.get("kind") == "cell":
        return False
    conf = m.get("conf")
    return conf is not None and conf < 50 and len((seg.get("source") or seg.get("text") or "").strip()) < 25
