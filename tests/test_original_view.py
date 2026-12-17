"""Original pane for Word, Excel and text files. Run: python3 tests/test_original_view.py (made-up files)."""
import os
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otrov_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docx import Document  # noqa: E402
from openpyxl import Workbook  # noqa: E402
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
d = Document()
d.add_heading("Quarterly report", 1)
d.add_paragraph("The plan was completed.")
t = d.add_table(rows=1, cols=2)
t.cell(0, 0).text, t.cell(0, 1).text = "Wells drilled", "Comment here"
d.save(S / "a.docx")
wb = Workbook()
ws = wb.active
ws["A1"], ws["B1"], ws["A2"] = "Item", 12, "Drilling services"
ws.merge_cells("A3:B3")
ws["A3"] = "Total for the year"
wb.save(S / "b.xlsx")
(S / "c.txt").write_text("First paragraph.\n\nSecond paragraph.\n", encoding="utf-8")

for name, kind, n in (("a.docx", "docx", 4), ("b.xlsx", "sheet", 3), ("c.txt", "text", 2)):
    j = project.create_job(S / name, name, "en", "vi")
    project.extract_job(j)
    v = project.original_view(j)
    segs = project.segments(j)
    linked = v["html"].count("data-seg=")
    check(v["kind"] == kind and linked == n == len(segs), f"{name}: shown as {v['kind']}, {linked} of {len(segs)} segments linked")
    # editing a source sentence keeps the link (the view shows the original file)
    project.edit_source(j, segs[0]["idx"], segs[0]["source"] + " (edited)")
    v2 = project.original_view(j)
    check(v2["html"].count("data-seg=") == n, f"{name}: links kept after editing a source sentence")
    if kind == "sheet":
        check('colspan="2"' in v["html"], "merged cells shown merged")
    if kind == "docx":
        import re
        tag = re.search(r'<p[^>]*data-src="Quarterly report"[^>]*>', v["html"])
        check(tag and "font-size" in tag.group(0), "heading keeps its size")
    # split: the first part stays linked
    a, b = project.split_segment(j, segs[1]["idx"], 5)
    v3 = project.original_view(j)
    check(f'data-seg="{a["idx"]}"' in v3["html"] and f'data-seg="{b["idx"]}"' not in v3["html"], f"{name}: split segment linked once")

pdfless = project.create_job(S / "c.txt", "c.txt", "en", "vi")
from otranslate import app as appmod  # noqa: E402
r = appmod.app.test_client().get(f"/api/job/{pdfless}/original_view")
check(r.status_code == 200 and r.get_json()["kind"] == "text", "original_view endpoint")

print("ALL PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
