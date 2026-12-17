"""Excel (.xlsx): translate text cells; numbers, formulas, formats and column widths stay as they are."""
import re

from openpyxl import load_workbook


def _cells(wb):
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if isinstance(v, str) and not v.startswith("=") and re.search(r"[^\W\d_]", v):
                    yield ws.title, c


def extract(path, src_lang=None):
    wb = load_workbook(path)
    return [{"text": c.value, "meta": {"sheet": sheet, "cell": c.coordinate}} for sheet, c in _cells(wb)]


def rebuild(path, segments, out_path, tgt_lang):
    wb = load_workbook(path)
    for seg in segments:
        t = (seg.get("target") or "").strip()
        if seg["meta"].get("clear"):
            wb[seg["meta"]["sheet"]][seg["meta"]["cell"]].value = None
        elif t:
            wb[seg["meta"]["sheet"]][seg["meta"]["cell"]].value = t
    wb.save(out_path)
    return [out_path]
