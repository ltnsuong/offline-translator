"""The translated document as an editable Word page inside the app.

docx -> HTML for the in-app editor (paragraph alignment and indents, bold/italic/underline,
fonts, sizes, colours, tabs, lists, tables, pictures), and the edited HTML -> docx again.
The Word file is rebuilt on top of the translated .docx itself, so page size, margins, styles,
headers and pictures (including stamps floating on the page) are kept exactly. Pictures are shown
in the editor but not editable there; they go back into the file unchanged.

Each paragraph that holds exactly one segment's translation is marked with data-seg, so edits
made in the Word view can be passed back to the segment (and the translation memory)."""
import base64
import copy
import html
import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree
from lxml import html as lhtml

ALIGN_CSS = {WD_ALIGN_PARAGRAPH.CENTER: "center", WD_ALIGN_PARAGRAPH.RIGHT: "right",
             WD_ALIGN_PARAGRAPH.JUSTIFY: "justify", WD_ALIGN_PARAGRAPH.LEFT: "left"}
CSS_ALIGN = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT,
             "justify": WD_ALIGN_PARAGRAPH.JUSTIFY, "left": WD_ALIGN_PARAGRAPH.LEFT,
             "start": WD_ALIGN_PARAGRAPH.LEFT, "end": WD_ALIGN_PARAGRAPH.RIGHT}
FONT_SIZES = {"1": 8, "2": 10, "3": 12, "4": 14, "5": 18, "6": 24, "7": 36}   # <font size=N>


def plain(text):
    return re.sub(r"\s+", " ", re.sub(r"</?g\d+>", "", text or "")).strip()


# =============================================================================== docx -> HTML

def page_setup(doc):
    s = doc.sections[0]
    pt = lambda v, d: round(v.pt, 1) if v is not None else d   # noqa: E731
    return {"width": pt(s.page_width, 595), "height": pt(s.page_height, 842),
            "left": pt(s.left_margin, 72), "right": pt(s.right_margin, 72),
            "top": pt(s.top_margin, 72), "bottom": pt(s.bottom_margin, 72)}


def base_font(doc):
    st = doc.styles["Normal"].font
    return {"size": st.size.pt if st.size else 11, "name": st.name or "Calibri"}


def docx_to_html(path, seg_texts=None, style_fonts=False):
    """-> (html, objects, page): objects are the XML of the pictures, kept aside for the way back.
    seg_texts: {segment idx: translation} to link paragraphs to their segments."""
    doc = Document(path)
    lookup = {}
    for idx, t in (seg_texts or {}).items():
        p = plain(t)
        if p:
            lookup.setdefault(p, []).append(idx)
    lookup = {k: v[0] for k, v in lookup.items() if len(v) == 1}
    ctx = {"doc": doc, "objects": [], "lookup": lookup, "used": set(), "style_fonts": style_fonts}
    out = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            out.append(_p_html(Paragraph(child, doc), ctx))
        elif child.tag == qn("w:tbl"):
            out.append(_table_html(Table(child, doc), ctx))
    return "".join(out), ctx["objects"], page_setup(doc)


def _p_html(p, ctx):
    pf = p.paragraph_format
    style = []
    align = pf.alignment if pf.alignment is not None else p.style.paragraph_format.alignment
    if align in ALIGN_CSS and align != WD_ALIGN_PARAGRAPH.LEFT:
        style.append(f"text-align:{ALIGN_CSS[align]}")
    if pf.left_indent:
        style.append(f"margin-left:{pf.left_indent.pt:.1f}pt")
    if pf.right_indent:
        style.append(f"margin-right:{pf.right_indent.pt:.1f}pt")
    if pf.first_line_indent:
        style.append(f"text-indent:{pf.first_line_indent.pt:.1f}pt")
    if pf.space_before:
        style.append(f"margin-top:{pf.space_before.pt:.1f}pt")
    if pf.space_after:
        style.append(f"margin-bottom:{pf.space_after.pt:.1f}pt")
    if ctx.get("style_fonts"):
        style += _style_font(p.style)          # headings etc. (read-only view of the original)
    inner, page_break = [], False
    for node in p._p.iterchildren():
        if node.tag == qn("w:r"):
            h, pb = _run_html(node, p, ctx)
            inner.append(h)
            page_break |= pb
        elif node.tag == qn("w:hyperlink"):
            for r in node.iterchildren(qn("w:r")):
                h, pb = _run_html(r, p, ctx)
                inner.append(h)
    text = plain(p.text)
    attrs = ""
    if text and text in ctx["lookup"] and ctx["lookup"][text] not in ctx["used"]:
        idx = ctx["lookup"][text]
        ctx["used"].add(idx)
        attrs = f' data-seg="{idx}" data-src="{html.escape(text, quote=True)}"'
    style_name = (p.style.name or "").lower()
    tag = "p"
    if style_name.startswith("list bullet"):
        attrs += ' data-list="ul"'
    elif style_name.startswith("list number"):
        attrs += ' data-list="ol"'
    body = "".join(inner)
    if page_break and not plain(p.text) and "<img" not in body:
        return '<hr class="pb" contenteditable="false">'     # a paragraph that only breaks the page
    body = body or "<br>"
    out = f'<{tag}{attrs}{" style=" + chr(34) + ";".join(style) + chr(34) if style else ""}>{body}</{tag}>'
    if page_break:
        out += '<hr class="pb" contenteditable="false">'
    return out


def _style_font(st):
    """Font size, bold and colour that a paragraph style (e.g. Heading 1) gives, following its base styles."""
    size = bold = color = None
    while st is not None and (size is None or bold is None or color is None):
        f = st.font
        if size is None and f.size:
            size = f.size.pt
        if bold is None and f.bold is not None:
            bold = f.bold
        try:
            if color is None and f.color is not None and f.color.rgb is not None:
                color = str(f.color.rgb)
        except Exception:
            pass
        st = st.base_style
    out = []
    if size:
        out.append(f"font-size:{size:.1f}pt")
    if bold:
        out.append("font-weight:bold")
    if color:
        out.append(f"color:#{color}")
    return out


def _run_html(r_el, p, ctx):
    from docx.text.run import Run
    run = Run(r_el, p)
    parts, page_break = [], False
    for node in r_el.iterchildren():
        t = node.tag
        if t == qn("w:t"):
            parts.append(html.escape(node.text or ""))
        elif t == qn("w:tab"):
            parts.append("\t")
        elif t == qn("w:br"):
            if node.get(qn("w:type")) == "page":
                page_break = True
            else:
                parts.append("<br>")
        elif t == qn("w:drawing"):
            parts.append(_object_html(node, ctx))
    if not parts:
        return "", page_break
    text = "".join(parts)
    css = []
    f = run.font
    if f.size:
        css.append(f"font-size:{f.size.pt:g}pt")
    if f.name:
        css.append(f"font-family:'{f.name}'")
    try:
        if f.color is not None and f.color.type is not None and f.color.rgb not in (None, RGBColor(0, 0, 0)):
            css.append(f"color:#{f.color.rgb}")
    except (AttributeError, ValueError):
        pass
    if css:
        text = f'<span style="{";".join(css)}">{text}</span>'
    if f.underline:
        text = f"<u>{text}</u>"
    if f.italic:
        text = f"<i>{text}</i>"
    if f.bold:
        text = f"<b>{text}</b>"
    return text, page_break


def _object_html(drawing, ctx):
    """A picture: shown as an image that cannot be edited, kept as XML for the way back."""
    k = len(ctx["objects"])
    ctx["objects"].append(etree.tostring(drawing, encoding="unicode"))
    floating = drawing.find(qn("wp:anchor")) is not None
    ext = drawing.find(".//" + qn("wp:extent"))
    w = int(ext.get("cx")) / 12700 if ext is not None else 60
    src = ""
    blip = drawing.find(".//" + qn("a:blip"))
    if blip is not None:
        rid = blip.get(qn("r:embed"))
        try:
            part = ctx["doc"].part.related_parts[rid]
            mime = part.content_type or "image/png"
            src = f"data:{mime};base64," + base64.b64encode(part.blob).decode()
        except KeyError:
            pass
    cls = "obj float" if floating else "obj"
    title = "Stamp or picture placed on the page (kept as in the original)" if floating else "Picture"
    return (f'<img class="{cls}" data-k="{k}" contenteditable="false" draggable="false" title="{title}" '
            f'src="{src}" style="width:{w:.0f}pt">')


def _table_html(t, ctx):
    tbl = t._tbl
    grid = [int(gc.get(qn("w:w"), 0)) / 20 for gc in tbl.findall(qn("w:tblGrid") + "/" + qn("w:gridCol"))]
    borders = _has_borders(t)
    cols = "".join(f'<col style="width:{w:.0f}pt">' for w in grid) if grid else ""
    rows = []
    for tr in tbl.iterchildren(qn("w:tr")):
        cells = []
        for tc in tr.iterchildren(qn("w:tc")):
            span = tc.find(qn("w:tcPr") + "/" + qn("w:gridSpan"))
            vmerge = tc.find(qn("w:tcPr") + "/" + qn("w:vMerge"))
            attrs = f' colspan="{span.get(qn("w:val"))}"' if span is not None else ""
            if vmerge is not None and vmerge.get(qn("w:val")) != "restart":
                attrs += ' data-vmerge="1"'
            inner = []
            for child in tc.iterchildren():
                if child.tag == qn("w:p"):
                    inner.append(_p_html(Paragraph(child, t._parent), ctx))
                elif child.tag == qn("w:tbl"):
                    inner.append(_table_html(Table(child, t._parent), ctx))
            cells.append(f"<td{attrs}>{''.join(inner) or '<p><br></p>'}</td>")
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return (f'<table class="{"grid" if borders else "plain"}" data-grid="{1 if borders else 0}">'
            f'<colgroup>{cols}</colgroup>{"".join(rows)}</table>')


def _has_borders(t):
    pr = t._tbl.tblPr
    b = pr.find(qn("w:tblBorders")) if pr is not None else None
    if b is not None:
        vals = [e.get(qn("w:val")) for e in b]
        return any(v not in (None, "nil", "none") for v in vals)
    try:
        return "grid" in (t.style.name or "").lower()
    except Exception:
        return False


# =============================================================================== HTML -> docx

def html_to_docx(html_text, template, objects, out_path):
    """Write the edited page as a Word file, on top of the template (the translated .docx), so the
    page setup, styles and picture files stay as they were."""
    doc = Document(template)
    body = doc.element.body
    sect = body.find(qn("w:sectPr"))
    for child in list(body):
        if child is not sect:
            body.remove(child)
    root = lhtml.fragment_fromstring(html_text or "<p></p>", create_parent="div")
    w = _Writer(doc, objects)
    w.blocks(root, doc, {}, 0)
    if not body.findall(qn("w:p")) and not body.findall(qn("w:tbl")):
        doc.add_paragraph()
    doc.save(out_path)
    return out_path


BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table", "blockquote", "hr", "section"}


class _Writer:
    def __init__(self, doc, objects):
        self.doc, self.objects = doc, objects or []

    # ------------------------------------------------------------- blocks
    def blocks(self, el, parent, fmt, indent):
        """Children of el written into parent (the document or a table cell)."""
        pending = []                       # inline content directly inside a block container

        def flush():
            if pending and any((n if isinstance(n, str) else n.tag) for n in pending):
                para = parent.add_paragraph()
                self._para_style(para, el, indent)
                for n in pending:
                    if isinstance(n, str):
                        self._text(para, n, fmt)
                    else:
                        self.inline(n, para, fmt)
            pending.clear()

        if el.text and el.text.strip("\n"):
            pending.append(el.text)
        for child in el:
            tag = child.tag if isinstance(child.tag, str) else ""
            if tag in BLOCKS:
                flush()
                self.block(child, parent, fmt, indent)
            elif tag:
                pending.append(child)
            if child.tail and child.tail.strip("\n"):
                pending.append(child.tail)
        flush()

    def block(self, el, parent, fmt, indent):
        tag = el.tag
        if tag == "hr":
            p = parent.add_paragraph()
            if "pb" in (el.get("class") or "") and hasattr(parent, "add_section"):
                p.add_run().add_break(WD_BREAK.PAGE)
            return
        if tag == "table":
            return self.table(el, parent, fmt)
        if tag in ("ul", "ol"):
            for n, li in enumerate([c for c in el if c.tag == "li"], 1):
                self.list_item(li, parent, fmt, indent, tag, n)
            return
        if tag == "blockquote":            # what the editor's "indent" button makes
            return self.blocks(el, parent, fmt, indent + 36)
        if any(isinstance(c.tag, str) and c.tag in BLOCKS for c in el):
            sub = dict(fmt)
            sub.update(_css_run(el.get("style")))
            return self.blocks(el, parent, sub, indent + _css_pt(_css(el.get("style")).get("margin-left")))
        para = parent.add_paragraph()
        if el.get("data-list") == "ul":
            self._list_style(para, "List Bullet", "• ")
        elif el.get("data-list") == "ol":
            self._list_style(para, "List Number", "")
        self._para_style(para, el, indent)
        f = dict(fmt)
        if tag in ("h1", "h2", "h3"):
            f["bold"] = True
            f.setdefault("size", {"h1": 16, "h2": 14, "h3": 12}[tag])
        self.inline_children(el, para, f)

    def list_item(self, li, parent, fmt, indent, kind, n):
        para = parent.add_paragraph()
        prefix = self._list_style(para, "List Bullet" if kind == "ul" else "List Number",
                                  "• " if kind == "ul" else f"{n}. ")
        self._para_style(para, li, indent)
        if prefix:
            self._text(para, prefix, fmt)
        self.inline_children(li, para, fmt)

    def _list_style(self, para, name, fallback):
        try:
            para.style = self.doc.styles[name]
            return ""
        except KeyError:
            return fallback

    def table(self, el, parent, fmt):
        trs = [tr for tr in el.iter("tr")]
        if not trs:
            return
        ncols = max(sum(int(td.get("colspan") or 1) for td in tr if td.tag in ("td", "th")) for tr in trs)
        t = parent.add_table(rows=len(trs), cols=max(1, ncols))
        if el.get("data-grid") == "1" or "grid" in (el.get("class") or ""):
            try:
                t.style = self.doc.styles["Table Grid"]
            except KeyError:
                _grid_borders(t)
        widths = [_css_pt(_css(c.get("style")).get("width")) for c in el.iter("col")]
        for r, tr in enumerate(trs):
            c = 0
            for td in [x for x in tr if x.tag in ("td", "th")]:
                span = int(td.get("colspan") or 1)
                if c >= ncols:
                    break
                cell = t.cell(r, c)
                if span > 1 and c + span - 1 < ncols:
                    cell = cell.merge(t.cell(r, c + span - 1))
                if td.get("data-vmerge") != "1":
                    cell._tc.remove(cell.paragraphs[0]._p)
                    self.blocks(td, cell, fmt, 0)
                    if not cell.paragraphs and not cell.tables:
                        cell.add_paragraph()
                    if not cell._tc.findall(qn("w:p")):
                        cell.add_paragraph()        # a cell must end with a paragraph
                    if cell._tc[-1].tag != qn("w:p"):
                        cell.add_paragraph()
                c += span
        if widths and len(widths) == ncols and all(widths):
            t.autofit = False
            for row in t.rows:
                for cell, w in zip(row.cells, widths):
                    cell.width = Pt(w)

    def _para_style(self, para, el, indent):
        css = _css(el.get("style"))
        a = (css.get("text-align") or el.get("align") or "").lower()
        if a in CSS_ALIGN:
            para.paragraph_format.alignment = CSS_ALIGN[a]
        left = indent + _css_pt(css.get("margin-left")) + _css_pt(css.get("padding-left"))
        if left:
            para.paragraph_format.left_indent = Pt(left)
        if css.get("margin-right"):
            para.paragraph_format.right_indent = Pt(_css_pt(css["margin-right"]))
        if css.get("text-indent"):
            para.paragraph_format.first_line_indent = Pt(_css_pt(css["text-indent"]))
        if css.get("margin-top"):
            para.paragraph_format.space_before = Pt(_css_pt(css["margin-top"]))
        if css.get("margin-bottom"):
            para.paragraph_format.space_after = Pt(_css_pt(css["margin-bottom"]))

    # ------------------------------------------------------------- inline
    def inline_children(self, el, para, fmt):
        kids = [c for c in el if isinstance(c.tag, str)]
        if len(kids) == 1 and kids[0].tag == "br" and not (el.text or "").strip() and not (kids[0].tail or "").strip():
            return                         # "<p><br></p>" is just an empty paragraph
        if el.text:
            self._text(para, el.text, fmt)
        for child in el:
            if isinstance(child.tag, str):
                if child.tag in BLOCKS and child.tag not in ("hr",):
                    # a block inside a paragraph (pasted content): keep its text in this paragraph
                    self.inline_children(child, para, fmt)
                else:
                    self.inline(child, para, fmt)
            if child.tail:
                self._text(para, child.tail, fmt)

    def inline(self, el, para, fmt):
        tag = el.tag
        if tag == "br":
            para.add_run().add_break()
            return
        if tag == "img":
            return self.image(el, para)
        f = dict(fmt)
        if tag in ("b", "strong"):
            f["bold"] = True
        elif tag in ("i", "em"):
            f["italic"] = True
        elif tag == "u":
            f["underline"] = True
        elif tag in ("s", "strike", "del"):
            f["strike"] = True
        elif tag == "sup":
            f["sup"] = True
        elif tag == "sub":
            f["sub"] = True
        elif tag == "font":
            if el.get("face"):
                f["name"] = el.get("face").split(",")[0].strip("'\" ")
            if el.get("size") in FONT_SIZES:
                f["size"] = FONT_SIZES[el.get("size")]
            if el.get("color"):
                f["color"] = el.get("color")
        f.update(_css_run(el.get("style")))
        self.inline_children(el, para, f)

    def image(self, el, para):
        k = el.get("data-k")
        if k is not None and k.isdigit() and int(k) < len(self.objects):
            run = para.add_run()
            run._r.append(parse_xml(self.objects[int(k)]))
            return
        src = el.get("src") or ""
        m = re.match(r"data:image/[\w.+-]+;base64,(.*)", src, re.S)
        if m:                              # a picture pasted into the editor
            w = _css_pt(_css(el.get("style")).get("width")) or None
            try:
                para.add_run().add_picture(io.BytesIO(base64.b64decode(m.group(1))), width=Pt(w) if w else None)
            except Exception:
                pass

    def _text(self, para, text, fmt):
        text = text.replace("\xa0", " ").replace("\r", "")
        text = re.sub(r"\n+", " ", text)
        if not text:
            return
        parts = text.split("\t")
        for n, part in enumerate(parts):
            run = para.add_run(part)
            if n < len(parts) - 1:
                run.add_tab()
            _apply(run, fmt)


def _apply(run, fmt):
    f = run.font
    if fmt.get("bold"):
        f.bold = True
    if fmt.get("italic"):
        f.italic = True
    if fmt.get("underline"):
        f.underline = True
    if fmt.get("strike"):
        f.strike = True
    if fmt.get("sup"):
        f.superscript = True
    if fmt.get("sub"):
        f.subscript = True
    if fmt.get("size"):
        f.size = Pt(fmt["size"])
    if fmt.get("name"):
        f.name = fmt["name"]
        rpr = run._r.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None:
            for a in ("w:cs", "w:eastAsia"):
                fonts.set(qn(a), fmt["name"])
    if fmt.get("color"):
        rgb = _rgb(fmt["color"])
        if rgb:
            f.color.rgb = rgb
    if fmt.get("highlight"):
        rgb = _rgb(fmt["highlight"])
        if rgb and rgb != RGBColor(0xFF, 0xFF, 0xFF):
            shd = parse_xml(f'<w:shd xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                            f'w:val="clear" w:color="auto" w:fill="{rgb}"/>')
            run._r.get_or_add_rPr().append(shd)


def _css(style):
    out = {}
    for part in (style or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _css_pt(v):
    if not v:
        return 0.0
    m = re.match(r"(-?[\d.]+)\s*(pt|px|em|cm|mm|in)?", v)
    if not m:
        return 0.0
    n, unit = float(m.group(1)), m.group(2) or "px"
    return {"pt": n, "px": n * 0.75, "em": n * 12, "cm": n * 28.35, "mm": n * 2.835, "in": n * 72}[unit]


def _css_run(style):
    css, f = _css(style), {}
    if css.get("font-weight") in ("bold", "700", "800", "900"):
        f["bold"] = True
    if css.get("font-weight") in ("normal", "400"):
        f["bold"] = False
    if css.get("font-style") == "italic":
        f["italic"] = True
    if "underline" in css.get("text-decoration", "") or "underline" in css.get("text-decoration-line", ""):
        f["underline"] = True
    if "line-through" in css.get("text-decoration", ""):
        f["strike"] = True
    if css.get("font-size"):
        size = css["font-size"]
        named = {"x-small": 8, "small": 10, "medium": 12, "large": 14, "x-large": 18, "xx-large": 24}
        f["size"] = named.get(size) or round(_css_pt(size) * 2) / 2 or None
        if not f["size"]:
            f.pop("size")
    if css.get("font-family"):
        f["name"] = css["font-family"].split(",")[0].strip("'\" ")
    if css.get("color"):
        f["color"] = css["color"]
    if css.get("background-color"):
        f["highlight"] = css["background-color"]
    return f


def _rgb(c):
    c = c.strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{6})", c) or re.fullmatch(r"#([0-9a-f]{3})", c)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(x * 2 for x in h)
        return RGBColor.from_string(h.upper())
    m = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*[\d.]+)?\)", c)
    if m:
        return RGBColor(*(int(x) for x in m.groups()))
    named = {"black": "000000", "red": "FF0000", "blue": "0000FF", "green": "008000", "yellow": "FFFF00",
             "white": "FFFFFF", "gray": "808080", "grey": "808080"}
    return RGBColor.from_string(named[c]) if c in named else None


def _grid_borders(t):
    pr = t._tbl.tblPr
    b = parse_xml('<w:tblBorders xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' +
                  "".join(f'<w:{e} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                          for e in ("top", "left", "bottom", "right", "insideH", "insideV")) +
                  "</w:tblBorders>")
    pr.append(b)


def copy_objects(objects):
    return copy.deepcopy(objects)
