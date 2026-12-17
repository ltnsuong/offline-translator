"""Quality checks. Run: python3 tests/test_qa.py (no model needed; all text is made up)."""
import os
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otrq_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from otranslate import config, memory, project, qa  # noqa: E402
import make_samples  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


def has(issues, word):
    return any(word in i for i in issues)


C = qa.check
# --- correct translations: no warnings
clean = [
    ("Hà Nội, ngày 15 tháng 12 năm 2026", "Hanoi, December 15, 2026", "vi", "en"),
    ("Hà Nội, ngày 15 tháng 12 năm 2026", "Hanoi, 15 December 2026", "vi", "en"),
    ("Ngày 15 tháng 12 năm 2026", "15 декабря 2026 г.", "vi", "ru"),
    ("Hạn chót 05/12/2026.", "Срок 05.12.2026.", "vi", "ru"),
    ("trong tháng 12 năm nay", "in December this year", "vi", "en"),
    ("Tổng vốn 5 tỷ đồng", "Total capital VND 5 billion", "vi", "en"),
    ("Tỷ lệ 3,5%", "Rate 3.5%", "vi", "en"),
    ("Tỷ lệ 3,5%", "Ставка 3,5%", "vi", "ru"),
    ("Tổng 1.250,75 tấn", "Total 1,250.75 tons", "vi", "en"),
    ("Kế hoạch năm 2026 gồm 12 giếng, trị giá 1.500.000 USD.", "The 2026 plan includes 12 wells worth USD 1,500,000.", "vi", "en"),
    ("Tỷ giá 25.400 đồng/USD", "Exchange rate VND 25,400/USD", "vi", "en"),
    ("Hợp đồng số 12/2026/HĐ", "Contract No. 12/2026/HD", "vi", "en"),
    ("đồng ý với đề xuất", "agree with the proposal", "vi", "en"),
    ("2. Yêu cầu nhà thầu báo cáo:", "2. Request the contractor to report:", "vi", "en"),
    ("The well was drilled on 3 March 2025.", "Giếng được khoan ngày 3 tháng 3 năm 2025.", "en", "vi"),
    ("May be required", "Có thể được yêu cầu", "en", "vi"),
    ("Depth 3,250 m", "Độ sâu 3.250 m", "en", "vi"),
]
for c in clean:
    got = C(*c)
    check(got == [], f"no warning: {c[1]!r} {got}")

# --- mistakes that must be caught
check(has(C("Độ sâu 3.250 m", "Depth 3.250 m", "vi", "en"), "write '3,250'"), "3.250 (VI thousands) left as 3.250 in English")
check(has(C("Tỷ lệ 3,5%", "Rate 3,5%", "vi", "en"), "write '3.5'"), "3,5 written the Vietnamese way in English")
check(has(C("Rate 3.5%", "Tỷ lệ 3.5%", "en", "vi"), "write '3,5'"), "3.5 written the English way in Vietnamese")
check(has(C("Hà Nội, ngày 15 tháng 12 năm 2026", "Hanoi, 15 November 2026", "vi", "en"), "Date:"), "wrong month")
check(has(C("Ngày 15 tháng 12 năm 2026", "December 15, 2025", "vi", "en"), "Date:"), "wrong year")
check(has(C("Hạn chót 05/12/2026.", "Deadline 05/12/2026.", "vi", "en"), "5 December 2026"), "05/12/2026 is ambiguous in English")
check(has(C("Tổng vốn 5 tỷ đồng", "Total capital 5 VND", "vi", "en"), "billion"), "'tỷ' lost")
check(has(C("Chi phí 20 triệu đồng", "Cost 20 million", "vi", "en"), "currency"), "currency lost")
check(has(C("Tăng 15%", "Increase by 15", "vi", "en"), "percent"), "percent lost")
check(has(C("Depth 3,250 m at 285 bar", "Độ sâu 3.250 m", "en", "vi"), "missing"), "number dropped")
check(has(C("2. Yêu cầu nhà thầu báo cáo:", "Request the contractor to report", "vi", "en"), "List number"), "list number dropped")
check(has(C("2. Yêu cầu nhà thầu báo cáo:", "Request the contractor to report", "vi", "en"), "':'"), "colon dropped")
check(has(C("Công ty phải đấu nối hệ thống điện.", "The company must đấu nối the power system.", "vi", "en"),
          "Untranslated"), "Vietnamese words left in English")
check(has(C("Отчет о бурении", "Báo cáo về бурении", "ru", "vi"), "Untranslated"), "Russian words left")
check(has(C("Theo Quyết định (đã sửa đổi)", "According to the Decision (as amended", "vi", "en"), "Brackets"), "bracket not closed")
check(has(C("Report of the field", "Отчет по по месторождению", "en", "ru"), "Repeated"), "repeated word")
check(has(C("Báo cáo tháng", "monthly report", "vi", "en"), "Capital"), "small first letter")
check(not has(C("dần dần tăng lên", "Gradually increases", "vi", "en"), "Repeated"), "Vietnamese reduplication target not flagged")
check(has(C("Báo cáo  quý", "Quarterly  report", "vi", "en"), "Spacing"), "double space")
check(qa.category("Date: 'x' is not in the translation") == "Dates", "category of a date issue")
check(qa.category("Numbers missing in translation: 5") == "Numbers", "category of a number issue")

# --- whole-document check, ignore, export confirm data
S = Path(HOME) / "samples"
S.mkdir()
make_samples.make_docx(S / "r1.docx")
st = config.load_settings()
st["model"] = "mock"
config.save_settings(st)
jid = project.create_job(S / "r1.docx", "r1.docx", "en", "vi")
project.extract_job(jid)
segs = project.segments(jid)
rep = project.check_job(jid)
check(rep["untranslated"] == len(segs) and rep["issues"] == 0, "nothing translated yet: all counted as not translated")
project.translate_job(jid)
segs = project.segments(jid)
a, b = segs[0], segs[1]
project.save_segment(jid, a["idx"], "báo cáo  thử", approve=False)
rep = project.check_job(jid)
item = [it for it in rep["items"] if it["idx"] == a["idx"]]
check(item and rep["issues"] >= 1, f"report lists the segment with problems ({rep['issues']} issues)")
check(all(isinstance(c, list) or isinstance(c, tuple) for c in rep["categories"]), "report groups by kind")
first = item[0]["issues"][0]["text"]
project.ignore_issue(jid, a["idx"], first)
seg = [s for s in project.segments(jid) if s["idx"] == a["idx"]][0]
check(first not in seg["qa"], "an ignored warning is hidden for that segment")
rep2 = project.check_job(jid)
check(rep2["ignored"] >= 1 and rep2["issues"] == rep["issues"] - 1, "check again keeps it ignored")
project.unignore_all(jid)
check(project.check_job(jid)["issues"] == rep["issues"], "show ignored again")

# glossary added later is checked by a new full check
memory.term_add(en=b["source"].split()[0], vi="THUẬTNGỮ")
rep3 = project.check_job(jid)
check(any(q["cat"] == "Glossary" for it in rep3["items"] for q in it["issues"]), "new glossary term is checked")

# --- the HTTP side
from otranslate import app as appmod  # noqa: E402
c = appmod.app.test_client()
r = c.post(f"/api/job/{jid}/check", json={})
check(r.status_code == 200 and "categories" in r.get_json(), "check endpoint")
r = c.post(f"/api/job/{jid}/seg/{a['idx']}/ignore", json={"issue": first})
check(r.status_code == 200 and first not in r.get_json()["qa"], "ignore endpoint")
r = c.post(f"/api/job/{jid}/unignore_all", json={})
check(r.status_code == 200 and r.get_json()["n"] == 1, "unignore endpoint")

print("ALL PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
