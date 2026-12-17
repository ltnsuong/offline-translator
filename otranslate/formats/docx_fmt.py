"""Word (.docx): translate paragraph by paragraph and keep fonts, bold/italic, colours, tables,
headers, footers, text boxes, images and page layout.

Inside a paragraph, runs with formatting different from the main formatting are wrapped in
<g1>..</g1> tags so the model can keep e.g. a bold word bold after translation."""
import copy
import re

from docx import Document
from docx.oxml.ns import qn

TAG_SPLIT = re.compile(r"(<g\d+>.*?</g\d+>)", re.S)
TAG_ONE = re.compile(r"<g(\d+)>(.*?)</g\1>", re.S)
TEXT_TAGS = {qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr"), qn("w:rPr"), qn("w:lastRenderedPageBreak"),
             qn("w:noBreakHyphen"), qn("w:softHyphen")}


def _all_paragraphs(doc):
    seen = set()
    roots = [doc.element.body]
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header, section.first_page_footer,
                     section.even_page_header, section.even_page_footer):
            try:
                if part is not None and not part.is_linked_to_previous:
                    roots.append(part._element)
            except Exception:
                pass
    for part_name in ("footnotes_part", "endnotes_part"):
        part = getattr(doc.part, part_name, None)
        if part is not None:
            roots.append(part.element)
    for root in roots:
        for p in root.iter(qn("w:p")):
            if p not in seen:          # keeps element proxies alive, so identity is stable
                seen.add(p)
                yield p


def _text_runs(p):
    """Direct-child runs of the paragraph that contain only text (no images, fields, etc.)."""
    runs = []
    for r in p.findall(qn("w:r")):
        if all(child.tag in TEXT_TAGS for child in r):
            runs.append(r)
    return runs


def _run_text(r):
    parts = []
    for child in r:
        if child.tag == qn("w:t"):
            parts.append(child.text or "")
        elif child.tag == qn("w:tab"):
            parts.append("\t")
        elif child.tag in (qn("w:br"), qn("w:cr")):
            parts.append("\n")
    return "".join(parts)


def _rpr_key(r):
    rpr = r.find(qn("w:rPr"))
    if rpr is None:
        return ""
    rpr = copy.deepcopy(rpr)
    # Spell-check / language marks do not change how text looks.
    for tag in ("w:lang", "w:noProof"):
        for el in rpr.findall(qn(tag)):
            rpr.remove(el)
    from lxml import etree
    return etree.tostring(rpr)


def _chunks(p):
    """Consecutive runs with the same look merged: list of (key, text, first_run)."""
    chunks = []
    for r in _text_runs(p):
        t = _run_text(r)
        k = _rpr_key(r)
        if chunks and chunks[-1][0] == k:
            chunks[-1][1] += t
        else:
            chunks.append([k, t, r])
    return chunks


def _encode(chunks):
    if not chunks:
        return "", None, {}
    weights = {}
    for k, t, _ in chunks:
        weights[k] = weights.get(k, 0) + len(t.strip())
    main = max(weights, key=weights.get)
    out, tags, n = [], {}, 0
    for k, t, r in chunks:
        if k == main or not t.strip():
            out.append(t)
        else:
            n += 1
            tags[str(n)] = k
            out.append(f"<g{n}>{t}</g{n}>")
    return "".join(out), main, tags


def extract(path, src_lang=None):
    doc = Document(path)
    segs = []
    for i, p in enumerate(_all_paragraphs(doc)):
        chunks = _chunks(p)
        text, _main, _tags = _encode(chunks)
        if re.search(r"[^\W\d_]", text):     # has at least one letter
            segs.append({"text": text, "meta": {"p": i}})
    return segs


def _make_run(template_run, text):
    r = copy.deepcopy(template_run)
    for child in list(r):
        if child.tag != qn("w:rPr"):
            r.remove(child)
    lines = text.split("\n")
    for li, line in enumerate(lines):
        pieces = line.split("\t")
        for pi, piece in enumerate(pieces):
            if piece:
                t = r.makeelement(qn("w:t"), {})
                t.text = piece
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                r.append(t)
            if pi < len(pieces) - 1:
                r.append(r.makeelement(qn("w:tab"), {}))
        if li < len(lines) - 1:
            r.append(r.makeelement(qn("w:br"), {}))
    return r


def _set_lang(run, lang):
    """Mark the run's language so Word spell-checks it in the target language."""
    codes = {"vi": "vi-VN", "en": "en-US", "ru": "ru-RU"}
    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = run.makeelement(qn("w:rPr"), {})
        run.insert(0, rpr)
    for el in rpr.findall(qn("w:lang")):
        rpr.remove(el)
    lang_el = rpr.makeelement(qn("w:lang"), {qn("w:val"): codes.get(lang, lang)})
    rpr.append(lang_el)


def _apply(p, translation, tgt_lang):
    chunks = _chunks(p)
    if not chunks:
        return
    _, main, tags = _encode(chunks)
    by_key = {}
    for k, _t, r in chunks:
        by_key.setdefault(k, r)
    main_run = by_key[main]
    pieces = []
    for part in TAG_SPLIT.split(translation):
        if not part:
            continue
        m = TAG_ONE.fullmatch(part)
        if m and m.group(1) in tags:
            pieces.append((by_key[tags[m.group(1)]], m.group(2)))
        else:
            pieces.append((main_run, re.sub(r"</?g\d+>", "", part)))
    old = _text_runs(p)
    anchor = old[0]
    parent = anchor.getparent()
    pos = parent.index(anchor)
    new_runs = [_make_run(tpl, txt) for tpl, txt in pieces if txt]
    for r in new_runs:
        _set_lang(r, tgt_lang)
    for r in old:
        parent.remove(r)
    for j, r in enumerate(new_runs):
        parent.insert(pos + j, r)


def rebuild(path, segments, out_path, tgt_lang):
    doc = Document(path)
    paras = list(_all_paragraphs(doc))
    for seg in segments:
        target = seg.get("target") or ""
        i = seg["meta"]["p"]
        if i >= len(paras):
            continue
        if seg["meta"].get("clear"):
            for r in _text_runs(paras[i]):
                r.getparent().remove(r)
            continue
        if target.strip():
            _apply(paras[i], target, tgt_lang)
    doc.save(out_path)
    return [out_path]
