"""Aligning an original with its verified translation (Vietnamese letter -> English)."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="otr_align_"))
os.environ["OTRANSLATE_HOME"] = str(TMP / "home")

from docx import Document  # noqa: E402

from otranslate import align, memory  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok &= bool(cond)


# (Vietnamese paragraph, English paragraph) as a translator would write them. Hard cases:
#  - para 3: one Vietnamese sentence translated as two English sentences
#  - para 5: two Vietnamese sentences joined into one English sentence
#  - para 7: left out by the translator
#  - an extra translator's note at the end
VI = [
    "BỘ CÔNG THƯƠNG",
    "CỤC QUẢN LÝ NĂNG LƯỢNG",
    "THÔNG BÁO",
    "Kết quả kiểm tra chấp hành quy định của pháp luật trong hoạt động dầu khí năm 2026",
    "Thực hiện Quyết định số 115/QĐ-SCT ngày 12 tháng 03 năm 2026 của Bộ trưởng Bộ Công Thương phê duyệt "
    "Kế hoạch kiểm tra năm 2026, Đoàn kiểm tra đã tiến hành kiểm tra tại Chi nhánh SMP-HH ngày 09 tháng 9 "
    "năm 2026 và Công ty Lam Sơn Petroleum B.V. ngày 10 tháng 9 năm 2026.",
    "Trên cơ sở 03 Biên bản kiểm tra, Cục Quản lý Năng lượng có ý kiến như sau.",
    "Đề nghị Tập đoàn chỉ đạo SMP-HH và LSPVN triển khai các hoạt động dầu khí tuân thủ quy định của pháp "
    "luật, thực hiện đầy đủ kết luận tại các Biên bản kiểm tra và bảo đảm tuyệt đối an toàn trong mọi trường "
    "hợp, đặc biệt đối với hoạt động thi công trên biển.",
    "Chủ động xử lý kịp thời các đề xuất của SMP-HH thuộc thẩm quyền. Báo cáo cấp có thẩm quyền đối với "
    "nội dung vượt thẩm quyền.",
    "Chỉ đạo BM GAS và HHSC bảo đảm tiến độ đồng bộ giữa FDP Bạch Lan giai đoạn 2B với đường ống thu gom "
    "khí mỏ Bạch Lan kết nối vào Đường ống dẫn khí Hồng Hà 2.",
    "Đối với các nội dung khác tại công văn số 2741/NL-QL ngày 05/08/2026 vẫn giữ nguyên, không thay đổi.",
    "Hỗ trợ LSPVN hoàn tất các hợp đồng thương mại liên quan đến hệ thống đường ống dẫn khí Hồng Hà "
    "trong năm 2027, đặc biệt trong giai đoạn cao điểm mùa khô từ tháng 4 đến hết tháng 7.",
    "Cục Quản lý Năng lượng thông báo để các đơn vị biết và thực hiện.",
    "Nơi nhận: Như trên; Lưu: VT, DK.",
]
EN = [
    "MINISTRY OF INDUSTRY AND TRADE",
    "ENERGY MANAGEMENT AGENCY",
    "NOTICE",
    "Results of the 2026 inspection of compliance with the law in petroleum operations",
    "Pursuant to Decision No. 115/QĐ-SCT dated March 12, 2026 of the Minister of Industry and Trade "
    "approving the 2026 Inspection Plan, the Inspection Team inspected the SMP-HH Branch on September 9, 2026. "
    "It also inspected Lam Son Petroleum B.V. on September 10, 2026.",
    "Based on the 03 inspection reports, the Energy Management Agency has the following opinion.",
    "The Group is requested to direct SMP-HH and LSPVN to carry out petroleum operations in compliance with "
    "the law, fully implement the conclusions of the inspection reports and ensure absolute safety in all cases, "
    "especially for offshore construction.",
    "Proactively and promptly handle the proposals of SMP-HH within its authority and report to the competent "
    "authorities on matters beyond its authority.",
    # the BM GAS / HHSC paragraph was left out by the translator
    "Other contents of Official Letter No. 2741/NL-QL dated 05/08/2026 remain unchanged.",
    "Support LSPVN in completing the commercial contracts related to the Hong Ha gas pipeline system in 2027, "
    "especially during the peak dry season from April to the end of July.",
    "The Energy Management Agency hereby notifies the units for their information and implementation.",
    "Recipients: As above; Archived: Office, DK.",
    "(Translator's note: the stamp and signature on the original are not translated.)",
]


def write_docx(paras, path):
    d = Document()
    for p in paras:
        d.add_paragraph(p)
    d.save(path)


src, tgt = TMP / "thong_bao_VI.docx", TMP / "notice_EN.docx"
write_docx(VI, src)
write_docx(EN, tgt)

# 1. the alignment itself
pairs = align.align(align.read_units(src, "vi"), align.read_units(tgt, "en"))
by_src = {p["src"]: p for p in pairs}


def pair_of(vi_start):
    return next((p for p in pairs if p["src"].startswith(vi_start)), None)


simple = [(0, 0), (1, 1), (2, 2), (3, 3), (5, 5), (6, 6), (9, 8), (10, 9), (11, 10), (12, 11)]
right = sum(1 for i, j in simple if (pair_of(VI[i][:40]) or {}).get("tgt") == EN[j])
check(right == len(simple), f"one-to-one paragraphs paired correctly ({right} of {len(simple)})")

p = pair_of("Thực hiện Quyết định số 115")
check(p and p["tgt"] == EN[4] and p["kind"] in ("1-2",), "one sentence translated as two English sentences")

p = pair_of("Chủ động xử lý")
check(p and p["tgt"] == EN[7] and p["kind"] == "2-1", "two sentences translated as one")

p = pair_of("Chỉ đạo BM GAS")
check(p and not p["tgt"] and not p["ok"], "a paragraph the translator left out is not paired with anything")

note = next((p for p in pairs if p["tgt"].startswith("(Translator")), None)
check(note and not note["src"] and not note["ok"], "the translator's extra note is left unpaired")

wrong_ok = [p for p in pairs if p["ok"] and p["src"] and p["tgt"]
            and not any(p["src"].startswith(v[:30]) and p["tgt"] in " ".join(EN) for v in VI)]
check(not wrong_ok, "no wrong pair is pre-selected for memory")
good = [p for p in pairs if p["src"] and p["tgt"]]
check(sum(p["ok"] for p in good) >= 0.8 * len(good),
      f"most correct pairs are pre-selected ({sum(p['ok'] for p in good)} of {len(good)}); the rest are shown for checking")

# 2. the whole flow: upload, read in the background, add to memory
aid = align.create(src, src.name, tgt, tgt.name, "vi", "en")
t0 = time.time()
while align.load(aid)["status"] == "reading" and time.time() - t0 < 60:
    time.sleep(0.3)
data = align.load(aid)
check(data["status"] == "ready" and len(data["pairs"]) == len(pairs), f"alignment job finished: {data['message']}")
n = align.add_to_memory(aid)
check(n == sum(1 for p in data["pairs"] if p["ok"]) and n >= 9, f"{n} verified pairs added to translation memory")
m = memory.tm_lookup("vi", "en", VI[10]) if hasattr(memory, "tm_lookup") else None
hits = memory.search("vi", "en", VI[10]) if hasattr(memory, "search") else []
found = (m and m[0]["target"] == EN[9]) if m else any(h.get("target") == EN[9] for h in (hits or []))
check(found, "the memory now finds the verified translation")

# 3. Russian dates and numbers are recognised as the same
check(align._anchor_score(align.anchors("ngày 12 tháng 03 năm 2026, số 115/QĐ-SCT"),
                          align.anchors("от 12 марта 2026 г. № 115/QĐ-SCT")) > 0.9,
      "Vietnamese and Russian dates match as anchors")

# 3b. the pages: upload two files, review, edit, add to memory
from otranslate import app as webapp  # noqa: E402
c = webapp.app.test_client()
with open(src, "rb") as f1, open(tgt, "rb") as f2:
    r = c.post("/align", data={"src_file": (f1, "thong_bao_VI.docx"), "tgt_file": (f2, "notice_EN.docx"),
                               "src": "vi", "tgt": "en"}, content_type="multipart/form-data")
check(r.status_code == 302 and "/align/" in r.headers["Location"], "upload of the two files starts an alignment")
aid2 = r.headers["Location"].rsplit("/", 1)[1]
t0 = time.time()
while align.load(aid2)["status"] == "reading" and time.time() - t0 < 60:
    time.sleep(0.3)
check(c.get(f"/align/{aid2}").status_code == 200 and c.get("/align").status_code == 200, "align pages open")
d = c.get(f"/api/align/{aid2}").get_json()
d["pairs"][0]["tgt"] = "MINISTRY OF INDUSTRY AND TRADE OF VIETNAM"     # the user edits a pair
d["pairs"][0]["ok"] = True
c.post(f"/api/align/{aid2}/pairs", json={"pairs": d["pairs"]})
added = c.post(f"/api/align/{aid2}/save").get_json()["added"]
check(added >= 9 and any(h["target"] == "MINISTRY OF INDUSTRY AND TRADE OF VIETNAM"
                         for h in memory.tm_lookup("vi", "en", "BỘ CÔNG THƯƠNG")),
      "edits made on the page are what goes into memory")
r = c.post("/align", data={"src": "vi", "tgt": "vi"}, content_type="multipart/form-data")
check(r.status_code == 200 and b"Choose both files" in r.data, "missing files are explained")
c.post(f"/align/{aid2}/delete")
check(align.load(aid2) is None, "an alignment can be deleted (its pairs stay in memory)")

# 3c. a paragraph broken by a page end with a stamp in between, and short lines with nothing in common
vi_pb = ["- Chỉ đạo BM GAS và HHSC bảo đảm tiến độ đồng bộ giữa FDP Bạch Lan và đường ống thu gom, hỗ trợ tăng huy động",
         "LS P VN", "1.-42. Lnhne", "trong năm 2027, đặc biệt trong giai đoạn cao điểm mùa khô, từ tháng 4 đến hết tháng 7.",
         "- Hỗ trợ LSPVN hoàn tất các hợp đồng thương mại liên quan đến đường ống dẫn khí Hồng Hà (HHP).",
         "Q. CỤC TRƯỞNG", "Nơi nhận: Như trên;"]
en_pb = ["- Direct BM GAS and HHSC to synchronise the Bach Lan FDP schedule with the gathering pipeline and support "
         "higher offtake in 2027, especially during the peak dry season from April to the end of July.",
         "LS P VN",
         "- Assist LSPVN in finalising commercial agreements related to the Hong Ha pipeline (HHP).",
         "Recipients: As above;", "ACTING DIRECTOR"]
pb = align.align(align._join_page_breaks(vi_pb), align._join_page_breaks(en_pb))
first = next(p for p in pb if p["src"].startswith("- Chỉ đạo BM GAS"))
check("trong năm 2027" in first["src"] and first["tgt"].startswith("- Direct BM GAS"),
      "a paragraph continued on the next page is joined again (stamp in between ignored)")
check(any(p["src"] == "1.-42. Lnhne" and not p["tgt"] for p in pb), "a stamp scrap is not glued into a pair")
short = [p for p in pb if p["src"] in ("Q. CỤC TRƯỞNG", "Nơi nhận: Như trên;")]
check(short and not any(p["ok"] for p in short),
      "short lines matched only by length are not pre-selected (signature blocks are often in a different order)")

# 4. two documents that are NOT translations of each other: almost nothing is pre-selected
OTHER = ["Report on drilling of well BL-2X in Block 09/24 completed at a depth of 3,250 m on 3 March 2027.",
         "The rig was released on 10 March 2027 after logging and testing.",
         "Gas flow during the test reached 12 million cubic feet per day.",
         "The operator will submit the final well report to the regulator within 90 days.",
         "Core samples were sent to the laboratory in Vung Tau for analysis.",
         "Total cost of the well was USD 38.5 million, 4% below budget.",
         "Next well BL-3X is planned for the third quarter of 2027."] * 2
wrong = align.align(VI, OTHER)
sel = sum(1 for p in wrong if p["ok"])
check(align.overall(wrong) < 50 <= align.overall(pairs),
      f"unrelated documents are recognised (match {align.overall(wrong)}% vs {align.overall(pairs)}% for the real pair), "
      f"so nothing is pre-selected")

# --- scoring pairs again after text was moved between rows
sc = align.score([{"src": "Hà Nội, ngày 15 tháng 12 năm 2026", "tgt": "Hanoi, 15 December 2026"},
                  {"src": "Số: 12/ABC", "tgt": "Independence - Freedom - Happiness"},
                  {"src": "Trân trọng.", "tgt": ""}])
check(sc[0] >= 70 and sc[1] < 50 and sc[2] == 0, f"re-score after moving text: {sc}")

shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
sys.exit(0 if ok else 1)
