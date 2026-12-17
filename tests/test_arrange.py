"""Arranging segments: split, move, merge several. Run: python3 tests/test_arrange.py (mock model, made-up text)."""
import os
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otra_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from docx import Document  # noqa: E402
from otranslate import config, project  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


st = config.load_settings()
st["model"] = "mock"
config.save_settings(st)
S = Path(HOME) / "s"
S.mkdir()
paras = ["Báo cáo địa chất giếng khoan.", "Áp suất vỉa ban đầu là 285 bar. Nhiệt độ đáy giếng là 120 độ.",
         "Đề nghị bổ sung số liệu.", "Trân trọng cảm ơn."]
d = Document()
for t in paras:
    d.add_paragraph(t)
d.save(S / "a.docx")
jid = project.create_job(S / "a.docx", "a.docx", "vi", "en")
project.extract_job(jid)
segs = project.segments(jid)
check([s["source"] for s in segs] == paras, "four segments in document order")
two = segs[1]

# --- split at the cursor
cut = paras[1].index("Nhiệt")
a, b = project.split_segment(jid, two["idx"], cut)
order = project.segments(jid)
check([s["source"] for s in order][1:3] == ["Áp suất vỉa ban đầu là 285 bar.", "Nhiệt độ đáy giếng là 120 độ."],
      "split: two segments, second right after the first")
check(b["idx"] == 4 and a["idx"] == two["idx"], "split: the first keeps its number, the new part gets a new one")
try:
    project.split_segment(jid, a["idx"], 0)
    check(False, "split at the very start is refused")
except ValueError:
    check(True, "split at the very start is refused")
project.translate_job(jid)
out = project.export_job(jid)
docx_out = [p for p in out if str(p).endswith(".docx")][0]
texts = [p.text for p in Document(docx_out).paragraphs if p.text.strip()]
check(len(texts) == 4, f"export: still four paragraphs ({len(texts)})")
check(texts[1] == "[en] Áp suất vỉa ban đầu là 285 bar. [en] Nhiệt độ đáy giếng là 120 độ.",
      f"export: both parts in the original paragraph, in order: {texts[1]!r}")

# --- move
last = project.segments(jid)[-1]
project.move_segment(jid, last["idx"], before=project.segments(jid)[0]["idx"])
check(project.segments(jid)[0]["source"] == paras[3], "move: last segment put first")
project.move_segment(jid, last["idx"], after=project.segments(jid)[-1]["idx"])
check(project.segments(jid)[-1]["source"] == paras[3], "move: and back to the end")
texts2 = [p.text for p in Document([p for p in project.export_job(jid) if str(p).endswith(".docx")][0]).paragraphs
          if p.text.strip()]
check(texts2 == texts, "move: a Word original keeps each text in its own place")

# --- merging a split part back into its host
o = project.segments(jid)
host = [s for s in o if s["idx"] == two["idx"]][0]
part = [s for s in o if s["meta"].get("part_of") == two["idx"]][0]
seg, _ = project.merge_next(jid, host["idx"])
check(seg["source"] == paras[1], "split then merge gives the original sentence back")
project.translate_job(jid)
texts3 = [p.text for p in Document([p for p in project.export_job(jid) if str(p).endswith(".docx")][0]).paragraphs
          if p.text.strip()]
check(texts3[1] == "[en] " + paras[1], f"export after re-merge: {texts3[1]!r}")

# --- merge several selected (not next to each other)
o = [s for s in project.segments(jid) if s["status"] not in ("skip", "merged")]
seg, gone = project.merge_many(jid, [o[0]["idx"], o[2]["idx"]])
check(seg["source"] == o[0]["source"] + " " + o[2]["source"] and gone == [o[2]["idx"]], "merge selected: joined in list order")
check([s for s in project.segments(jid) if s["idx"] == o[2]["idx"]][0]["status"] == "merged", "merged one is hidden")
try:
    project.merge_many(jid, [o[0]["idx"]])
    check(False, "merge needs two")
except ValueError:
    check(True, "merging one segment is refused")

# --- HTTP
from otranslate import app as appmod  # noqa: E402
c = appmod.app.test_client()
o = [s for s in project.segments(jid) if s["status"] not in ("skip", "merged")]
r = c.post(f"/api/job/{jid}/seg/{o[1]['idx']}/split", json={"pos": 5, "source": o[1]["source"]})
check(r.status_code == 200 and r.get_json()["b"]["source"], "split endpoint")
r = c.post(f"/api/job/{jid}/seg/{o[1]['idx']}/split", json={"pos": 0})
check(r.status_code == 400, "split endpoint refuses a cut at the start")
r = c.post(f"/api/job/{jid}/seg/{o[0]['idx']}/move", json={"after": o[1]["idx"]})
check(r.status_code == 200, "move endpoint")
r = c.post(f"/api/job/{jid}/merge_selected", json={"idxs": [o[0]["idx"], o[1]["idx"]]})
check(r.status_code == 200 and r.get_json()["merged"], "merge selected endpoint")

print("ALL PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
