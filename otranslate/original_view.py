"""A read-only view of the original file for the side pane, for files that are not PDFs or pictures:
Word (laid out like the page, with pictures and tables), Excel (the sheets as tables) and text files.
Paragraphs and cells are linked to their segments (data-seg), so the pane can follow the segment
you are working on."""
import html
import re

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

MAX_ROWS, MAX_COLS = 1500, 60


def build(src, src_lang, segs):
    ext = src.suffix.lower()
    if ext == ".docx":
        return _docx(src, src_lang, segs)
    if ext == ".xlsx":
        return _xlsx(src, segs)
    if ext in (".txt", ".md"):
        return _text(src, segs)
    return {"kind": "none"}


def _first_per(segs, key):
    """One segment per place in the file (the first part, when a segment was split)."""
    out = {}
    for s in segs:
        k = key(s["meta"])
        if k is not None and s["meta"].get("part_of") is None and k not in out:
            out[k] = s["idx"]
    return out


def _docx(src, src_lang, segs):
    from docx import Document
    from . import word_edit
    from .formats import docx_fmt
    original = {u["meta"]["p"]: u["text"] for u in docx_fmt.extract(str(src), src_lang)}
    by_p = _first_per(segs, lambda m: m.get("p"))
    seg_texts = {idx: original[p] for p, idx in by_p.items() if p in original}
    body, _objects, page = word_edit.docx_to_html(src, seg_texts, style_fonts=True)
    return {"kind": "docx", "html": body, "page": page, "font": word_edit.base_font(Document(src))}


def _color(c):
    try:
        if c is not None and c.type == "rgb" and isinstance(c.rgb, str) and len(c.rgb) == 8:
            return "#" + c.rgb[2:]           # ARGB; Excel often writes 00 for alpha, so it is ignored
    except Exception:
        pass
    return None


def _xlsx(src, segs):
    wb = load_workbook(src, data_only=True)
    where = _first_per(segs, lambda m: (m.get("sheet"), m.get("cell")) if m.get("cell") else None)
    out = []
    for ws in wb.worksheets:
        rows, cols = min(ws.max_row or 0, MAX_ROWS), min(ws.max_column or 0, MAX_COLS)
        if not rows or not cols:
            continue
        span, hidden = {}, set()
        for rng in ws.merged_cells.ranges:
            if rng.min_row > rows or rng.min_col > cols:
                continue
            span[(rng.min_row, rng.min_col)] = (rng.max_row - rng.min_row + 1, rng.max_col - rng.min_col + 1)
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    if (r, c) != (rng.min_row, rng.min_col):
                        hidden.add((r, c))
        head = "".join(
            f'<th style="min-width:{max(30, int((ws.column_dimensions[get_column_letter(c)].width or 9) * 7))}px">'
            f'{get_column_letter(c)}</th>' for c in range(1, cols + 1))
        body = []
        for r in range(1, rows + 1):
            tds = [f'<th class="rn">{r}</th>']
            for c in range(1, cols + 1):
                if (r, c) in hidden:
                    continue
                cell = ws.cell(r, c)
                v = cell.value
                text = "" if v is None else (v.strftime("%d.%m.%Y") if hasattr(v, "strftime") else str(v))
                attrs, style = "", []
                rs, cs = span.get((r, c), (1, 1))
                if rs > 1:
                    attrs += f' rowspan="{rs}"'
                if cs > 1:
                    attrs += f' colspan="{cs}"'
                idx = where.get((ws.title, cell.coordinate))
                if idx is not None:
                    attrs += f' data-seg="{idx}"'
                try:
                    if cell.font is not None and cell.font.b:
                        style.append("font-weight:bold")
                    if cell.fill is not None and cell.fill.fill_type == "solid":
                        bg = _color(cell.fill.fgColor)
                        if bg:
                            style.append(f"background:{bg}")
                    if cell.alignment is not None and cell.alignment.horizontal in ("center", "right"):
                        style.append(f"text-align:{cell.alignment.horizontal}")
                    elif isinstance(v, (int, float)):
                        style.append("text-align:right")
                except Exception:
                    pass
                if style:
                    attrs += f' style="{";".join(style)}"'
                tds.append(f"<td{attrs}>{html.escape(text)}</td>")
            body.append("<tr>" + "".join(tds) + "</tr>")
        more = ""
        if (ws.max_row or 0) > rows or (ws.max_column or 0) > cols:
            more = f'<div class="xlmore">Only the first {rows} rows and {cols} columns are shown.</div>'
        out.append(f'<div class="xlsheet"><div class="xlname">{html.escape(ws.title)}</div>'
                   f'<table class="xl"><tr><th class="rn"></th>{head}</tr>{"".join(body)}</table>{more}</div>')
    return {"kind": "sheet", "html": "".join(out) or '<div class="none">The workbook is empty.</div>'}


def _text(src, segs):
    from .formats import txt_fmt
    text = open(src, encoding="utf-8-sig", errors="replace").read()
    parts = txt_fmt._paras(text)
    where = _first_per(segs, lambda m: m.get("i"))
    out = []
    for i, part in enumerate(parts):
        if not part.strip():
            continue
        idx = where.get(i)
        attrs = f' data-seg="{idx}"' if idx is not None else ""
        out.append(f"<p{attrs}>{html.escape(part.strip())}</p>")
    return {"kind": "text", "html": "".join(out),
            "page": {"width": 595, "height": 842, "left": 56, "right": 56, "top": 56, "bottom": 56},
            "font": {"size": 11, "name": "Calibri"}}
