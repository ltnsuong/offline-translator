"""End-to-end test with the mock engine (no model needed). Run: python3 tests/test_pipeline.py"""
import os
import shutil
import re
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otr_")
os.environ["OTRANSLATE_HOME"] = HOME
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from otranslate import config, db, engine, memory, project, qa  # noqa: E402
import make_samples  # noqa: E402

S = Path(HOME) / "samples"
S.mkdir()
make_samples.make_docx(S / "report_en.docx")
make_samples.make_xlsx(S / "wells_en.xlsx")
make_samples.make_pdf(S / "geology_en.pdf")
make_samples.make_scan_image(S / "scan_ru.png", ["ОТЧЁТ О БУРЕНИИ", "Скважина ТН-2Х пробурена до глубины 3250 м.",
                                                 "Давление в пласте составляет 285 бар."])
make_samples.make_scan_image(S / "scan_vi.png", ["BÁO CÁO ĐỊA CHẤT", "Giếng khoan HA-3X đã đạt độ sâu 3250 m.",
                                                 "Áp suất vỉa là 285 bar."])
make_samples.make_scan_pdf(S / "scan_ru.pdf", str(S / "scan_ru.png"))

settings = config.load_settings()
settings["model"] = "mock"
config.save_settings(settings)

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


# --- memory
tmx = b"""<?xml version="1.0"?><tmx version="1.4"><header/><body>
<tu><tuv xml:lang="en-US"><seg>Pressure test passed.</seg></tuv><tuv xml:lang="vi-VN"><seg>Th\xe1\xbb\xad \xc3\xa1p th\xc3\xa0nh c\xc3\xb4ng.</seg></tuv>
<tuv xml:lang="ru-RU"><seg>\xd0\x98\xd1\x81\xd0\xbf\xd1\x8b\xd1\x82\xd0\xb0\xd0\xbd\xd0\xb8\xd0\xb5 \xd0\xbf\xd1\x80\xd0\xbe\xd0\xb9\xd0\xb4\xd0\xb5\xd0\xbd\xd0\xbe.</seg></tuv></tu>
<tu><tuv xml:lang="en"><seg>The reservoir consists of fractured granite basement.</seg></tuv><tuv xml:lang="vi"><seg>V\xe1\xbb\x89a ch\xe1\xbb\xa9a l\xc3\xa0 \xc4\x91\xc3\xa1 m\xc3\xb3ng granit n\xe1\xbb\xa9t n\xe1\xbb\x9b.</seg></tuv></tu>
</body></tmx>"""
check(memory.import_tmx(tmx) == 4, "TMX import (3 pairs from 3-language TU + 1)")
m = memory.tm_lookup("en", "vi", "Pressure test passed.")
check(m and m[0]["score"] == 100, "exact TM match")
m = memory.tm_lookup("vi", "en", "Thử áp thành công.")
check(m and m[0]["target"] == "Pressure test passed.", "reverse-direction TM match")
m = memory.tm_lookup("en", "vi", "The reservoir consists of fractured basement.", threshold=60)
check(m and 60 <= m[0]["score"] < 100, f"fuzzy TM match {m[0]['score'] if m else None}%")
memory.term_add(vi="van gaslift", en="gas lift valve", ru="газлифтный клапан")
memory.term_add(vi="áp suất vỉa", en="reservoir pressure", ru="пластовое давление", forbidden="áp lực vỉa")
t = memory.terms_in("The Gas lift valve was replaced", "en", "vi")
check(t and t[0]["target"] == "van gaslift", "glossary hit, case-insensitive")
check(memory.import_terms_csv("vi;en;ru\nđá móng;basement;фундамент\n".encode()) == 1, "glossary CSV import")
check("<tu" in memory.export_tmx(), "TMX export")

# --- QA
check(qa.check("Depth 3,250 m", "Độ sâu 3.250 m", "en", "vi") == [], "QA numbers across separators")
check(any("missing" in i for i in qa.check("Depth 3,250 m at 285 bar", "Độ sâu 3.250 m", "en", "vi")),
      "QA catches missing number")

# --- engine prompt
eng = engine.MockEngine(settings)
eng.translate("The gas lift valve failed.", "en", "ru",
              memory.tm_lookup("en", "ru", "Pressure test passed."), memory.terms_in("gas lift valve", "en", "ru"))
check("газлифтный клапан" in eng.prompts[-1] and "Испытание" in eng.prompts[-1], "prompt has glossary + TM")
try:
    engine.OllamaEngine({**settings, "model": "x", "ollama_url": "http://example.com:11434"})
    check(False, "refuses remote model server")
except engine.EngineError:
    check(True, "refuses remote model server")

# --- documents
out_dir = Path(HOME) / "out"
out_dir.mkdir()
cases = [("report_en.docx", "en", "vi"), ("wells_en.xlsx", "en", "ru"), ("geology_en.pdf", "en", "vi"),
         ("scan_ru.pdf", "ru", "en"), ("scan_vi.png", "vi", "ru")]
for fname, src, tgt in cases:
    jid = project.create_job(S / fname, fname, src, tgt)
    project.extract_job(jid)
    job = project.get_job(jid)
    check(job["status"] == "ready", f"{fname}: extracted {job['message']}")
    project.translate_job(jid)
    job = project.get_job(jid)
    check(job["status"] == "done", f"{fname}: translated ({job['message']})")
    segs = project.segments(jid)
    project.save_segment(jid, segs[0]["idx"], segs[0]["target"] + " ", approve=True)
    outs = project.export_job(jid)
    for o in outs:
        check(o.exists() and o.stat().st_size > 0, f"{fname}: wrote {o.name}")
        shutil.copy(o, out_dir / o.name)
    if fname == "report_en.docx":
        tm_hit = [s for s in segs if s["status"] == "tm"]
        check(len(tm_hit) == 1, "DOCX: 100% TM match reused without the model")
        dup = [s for s in segs if s["source"].startswith("The well")]
        check(any("<g1>" in s["source"] for s in dup), "DOCX: bold run tagged")
        from docx import Document
        d = Document(outs[0])
        p = [p for p in d.paragraphs if "HA-3X" in p.text][0]
        check(any(r.bold and "HA-3X" in r.text for r in p.runs), "DOCX: bold word kept bold after translation")
        check(d.tables[0].cell(1, 0).text.startswith("[vi]"), "DOCX: table cell translated")
        check(d.sections[0].header.paragraphs[0].text.startswith("[vi]"), "DOCX: header translated")
    if fname.startswith("scan"):
        check(any("3250" in s["source"] for s in segs), f"{fname}: OCR read the numbers")
        print("   OCR:", [s["source"] for s in segs])

check(memory.tm_lookup("en", "vi", "Well Completion Report")[0]["score"] == 100, "approved segment saved to TM")


# --- OCR: a photo with uneven light (previously read as nothing at all)
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
make_samples.make_scan_image(S / "photo_vi.png", ["BÁO CÁO ĐỊA CHẤT", "Giếng khoan HA-3X đã đạt độ sâu 3250 m.",
                                                  "Áp suất vỉa là 285 bar."])
im = Image.open(S / "photo_vi.png").convert("L")
a = np.asarray(im).astype(np.float32) * np.linspace(0.55, 1.0, im.width)[None, :]
Image.fromarray(a.clip(0, 255).astype(np.uint8)).save(S / "photo_vi.png")
jid = project.create_job(S / "photo_vi.png", "photo_vi.png", "vi", "en")
project.extract_job(jid)
txt = " ".join(x["source"] for x in project.segments(jid))
check("Áp suất vỉa" in txt and "ĐỊA CHẤT" in txt, f"OCR reads a shaded photo with accents: {txt[:80]}")

# --- edit / delete / merge source segments
from docx import Document  # noqa: E402
jid = project.create_job(S / "report_en.docx", "report_en.docx", "en", "ru")
project.extract_job(jid)
segs = project.segments(jid)
by = {s["source"]: s["idx"] for s in segs}
i_head = by["Well Completion Report"]
i_param = by["Parameter"]
i_value = by["Value"]
i_last = [s["idx"] for s in segs if s["source"].startswith("The well HA-3X reached")][0]
r = project.edit_source(jid, i_head, "Well Completion Report (final)")
check(r["source"].endswith("(final)") and r["status"] == "new", "edit source: text changed, segment re-queued")
project.set_skip(jid, i_last, True)
check(project._seg(jid, i_last)["status"] == "skip", "delete segment")
seg, gone = project.merge_next(jid, i_param)
check(seg["source"] == "Parameter Value" and gone == i_value, "merge with next")
project.translate_job(jid)
segs = project.segments(jid)
check(project._seg(jid, i_last)["target"] == "" and project._seg(jid, i_value)["status"] == "merged",
      "deleted / merged segments are not translated")
check(project._seg(jid, i_head)["target"].startswith("[ru] Well Completion Report (final)"), "edited source is translated")
d = Document(project.export_job(jid)[0])
texts = [p.text for p in d.paragraphs]
check(any(t.startswith("The well HA-3X reached") for t in texts), "deleted segment: original text kept in export")
check(d.tables[0].cell(0, 0).text.startswith("[ru] Parameter Value") and d.tables[0].cell(0, 1).text == "",
      "merged segment: joined text in first cell, second cleared")
project.set_skip(jid, i_last, False)
check(project._seg(jid, i_last)["status"] == "new", "restore deleted segment")

jid = project.create_job(S / "scan_ru.pdf", "scan_ru.pdf", "ru", "en")
project.extract_job(jid)
segs = project.segments(jid)
if len(segs) >= 2:
    seg, gone = project.merge_next(jid, segs[0]["idx"])
    check(seg["meta"]["bbox"][3] >= segs[1]["meta"]["bbox"][3] - 1, "scan merge: boxes joined")
    project.translate_job(jid)
    outs = project.export_job(jid)
    check(all(o.exists() for o in outs), "scan with merged segment exports")


# --- a computer that used IBM Docling before: Docling is gone, scans are read with Tesseract
st = config.load_settings(); st["ocr_engine"] = "docling"; config.save_settings(st)
check(config.load_settings()["ocr_engine"] == "auto", "an old 'docling' setting becomes Automatic")
jid = project.create_job(S / "scan_ru.pdf", "scan_ru.pdf", "ru", "en")
project.extract_job(jid)
segs = project.segments(jid)
check(project.get_job(jid)["status"] == "ready" and segs and segs[0]["meta"]["ocr"] == "tesseract",
      "scans are read with Tesseract")
st["ocr_engine"] = "auto"; config.save_settings(st)

# --- side-by-side view: original pages and a live translation preview
from otranslate import app as webapp  # noqa: E402
c = webapp.app.test_client()
jid = project.create_job(S / "scan_ru.pdf", "preview.pdf", "ru", "en")
project.extract_job(jid)
project.translate_job(jid)
pages = c.get(f"/api/job/{jid}/pages").get_json()["original"]
check(len(pages) >= 1 and pages[0][0] > 100, "page sizes of the original for the side view")
r = c.post(f"/api/job/{jid}/preview").get_json()
check(r.get("pages") == len(pages), "translation preview built")
for q in ("?dpi=200", "?rot=90", "?dpi=200&rot=270"):
    resp = c.get(f"/job/{jid}/page/orig/0.png{q}")
    check(resp.status_code == 200 and resp.data[:4] == b"\x89PNG", f"original page view tool: {q}")
import io as _io  # noqa: E402
from PIL import Image as _Im  # noqa: E402
a = _Im.open(_io.BytesIO(c.get(f"/job/{jid}/page/orig/0.png").data)).size
r90 = _Im.open(_io.BytesIO(c.get(f"/job/{jid}/page/orig/0.png?rot=90").data)).size
check(abs(r90[0] - a[1]) <= 2 and abs(r90[1] - a[0]) <= 2, "rotated page is turned sideways")
for which in ("orig", "tr"):
    resp = c.get(f"/job/{jid}/page/{which}/0.png")
    check(resp.status_code == 200 and resp.data[:4] == b"\x89PNG", f"page image: {which}")
check(not list(project.export_folder(project.get_job(jid)).glob("*")) if project.export_folder(project.get_job(jid)).exists() else True,
      "the preview does not write files into Documents")
dj = project.create_job(S / "sample.docx", "sample.docx", "en", "ru") if (S / "sample.docx").exists() else None
if dj:
    check(c.get(f"/api/job/{dj}/pages").get_json()["original"] == [], "Word files: no page view, shown as a note")

# --- the translation as an editable Word page
from docx import Document as _D  # noqa: E402
from otranslate import word_edit  # noqa: E402
w = c.get(f"/api/job/{jid}/word").get_json()
check(w["available"] and "data-seg" in w["html"] and w["page"]["width"] > 100, "Word view built from the translation, paragraphs linked to segments")
seg_idx = int(re.search(r'data-seg="(\d+)"', w["html"]).group(1))
new_html = re.sub(r'(<p data-seg="%d"[^>]*>)' % seg_idx, r'\1<b>EDITED IN WORD </b>', w["html"], count=1)
new_html = new_html.replace('<p data-seg="%d"' % seg_idx, '<p style="text-align:center" data-seg="%d"' % seg_idx, 1)
r = c.post(f"/api/job/{jid}/word", json={"html": new_html, "updates": [{"idx": seg_idx, "text": "Changed in the Word view"}]}).get_json()
check(r["changed"] and project.segments(jid)[seg_idx]["target"] == "Changed in the Word view",
      "a sentence reworded in the Word view updates its segment")
resp = c.get(f"/job/{jid}/word.docx")
open(S / "_dl.docx", "wb").write(resp.data)
d = _D(str(S / "_dl.docx"))
hit = [p for p in d.paragraphs if p.text.startswith("EDITED IN WORD")]
check(resp.status_code == 200 and hit and hit[0].runs[0].bold and hit[0].paragraph_format.alignment == 1,
      "downloaded Word file has the edits and formatting (bold, centred)")
outs = project.export_job(jid)
dx = [o for o in outs if o.suffix == ".docx"]
check(dx and any(p.text.startswith("EDITED IN WORD") for p in _D(str(dx[0])).paragraphs), "Export delivers the edited Word version")
again = c.get(f"/api/job/{jid}/word?rebuild=1").get_json()
check("EDITED IN WORD" not in again["html"] and not again["edited"], "Rebuild starts again from the segments")
# round trip keeps a Word file exactly (text, formatting, alignment, tables)
src_docx = S / "sample.docx"
if src_docx.exists():
    h, objs, _ = word_edit.docx_to_html(src_docx)
    word_edit.html_to_docx(h, src_docx, objs, S / "_rt.docx")
    a, b = _D(str(src_docx)), _D(str(S / "_rt.docx"))
    fmt = lambda doc: [(r.text, bool(r.bold), bool(r.italic)) for p in doc.paragraphs for r in p.runs if r.text]
    check([p.text for p in a.paragraphs] == [p.text for p in b.paragraphs]
          and "".join(t for t, *_ in fmt(a)) == "".join(t for t, *_ in fmt(b))
          and [c2.text for t in a.tables for r2 in t.rows for c2 in r2.cells] == [c2.text for t in b.tables for r2 in t.rows for c2 in r2.cells],
          "Word file -> editor -> Word file keeps text and tables")

# --- scanned official letter: the layout is kept in Word (columns, centred title, table, stamp)
from tests import make_samples as ms  # noqa: E402
from docx import Document as _Doc  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH as _AL  # noqa: E402
st["ocr_engine"] = "tesseract"; config.save_settings(st)
for quality in ("good", "fax"):
    lp = S / f"letter_{quality}.pdf"
    ms.make_letter_scan(str(lp), quality=quality)
    jid = project.create_job(lp, lp.name, "vi", "en")
    project.extract_job(jid)
    segs = project.segments(jid)
    cells = sorted((s["meta"]["cell"], s["source"]) for s in segs if s["meta"].get("kind") == "cell")
    check([c[1] for c in cells][3:] == [x for row in ms.LETTER_TABLE[1:] for x in row],
          f"{quality} scan: every table cell read, single digits included")
    title = [s for s in segs if "THÔNG BÁO" in s["source"]]
    check(title and title[0]["meta"]["align"] == "center" and title[0]["meta"]["bold"],
          f"{quality} scan: title found as centred bold")
    project.translate_job(jid)
    outs = project.export_job(jid)
    d = _Doc(str([o for o in outs if o.suffix == ".docx"][0]))
    grids = [t for t in d.tables if len(t.rows) == 4 and len(t.columns) == 3]
    heads = [t for t in d.tables if len(t.rows) == 1 and len(t.columns) == 2]
    check(grids and heads, f"{quality} scan: Word has the ruled table and the two-column letterhead")
    aligns = {p.paragraph_format.alignment for p in d.paragraphs if p.text.strip()}
    check(_AL.CENTER in aligns and _AL.JUSTIFY in aligns, f"{quality} scan: centred and justified text kept")
    if quality == "good":
        check(len(d.element.body.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}anchor")) >= 1,
              "colour scan: stamp kept as a picture, floating at its place")
st["ocr_engine"] = "auto"; config.save_settings(st)
print("\nOutputs in", out_dir)
print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
