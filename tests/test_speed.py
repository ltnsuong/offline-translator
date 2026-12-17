"""Speed features. Run: python3 tests/test_speed.py (fake local model server, made-up text)."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otrs_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from docx import Document  # noqa: E402
from otranslate import config, engine, project  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


calls = {"chat": [], "generate": 0, "broken_batches": False}


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._send({"models": [{"name": "translategemma:4b"}]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/generate":
            calls["generate"] += 1
            return self._send({"done": True})
        prompt = req["messages"][0]["content"]
        calls["chat"].append(req)
        text = prompt.split("into English:\n\n\n", 1)[1]
        if "numbered list of" in prompt:
            items = [ln.split("] ", 1)[1] for ln in text.split("\n")]
            if calls["broken_batches"]:
                out = "\n".join(f"[{i + 1}] EN {t}" for i, t in enumerate(items[:-1]))   # one line missing
            else:
                out = "Here you go:\n" + "\n".join(f"[{i + 1}] EN {t}" for i, t in enumerate(items))
        else:
            out = "EN " + text
        self._send({"message": {"content": out}})


server = HTTPServer(("127.0.0.1", 0), FakeOllama)
threading.Thread(target=server.serve_forever, daemon=True).start()
st = config.load_settings()
st.update(model="translategemma:4b", ollama_url=f"http://127.0.0.1:{server.server_port}", ocr_engine="auto")
config.save_settings(st)

S = Path(HOME) / "s"
S.mkdir()
short = [f"Dòng ngắn số {w}" for w in ["một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín", "mười"]]
long_line = ("Căn cứ kết quả thử vỉa, công ty đề nghị nhà điều hành rà soát lại kế hoạch khai thác và gửi báo cáo "
             "đánh giá trữ lượng cập nhật cho các bên liên quan trong thời gian sớm nhất có thể.")
lines = short + [long_line, "2026", "15/12/2026", short[0]]
d = Document()
for t in lines:
    d.add_paragraph(t)
d.save(S / "a.docx")

jid = project.create_job(S / "a.docx", "a.docx", "vi", "en")
project.extract_job(jid)
time.sleep(0.5)
check(calls["generate"] >= 1, "translation model is loaded while the document is read")
project.translate_job(jid)
segs = project.segments(jid)
check(all(s["status"] != "new" for s in segs), "every line translated")
n_req = len(calls["chat"])
check(n_req <= 3, f"10 short lines + 1 long line in {n_req} requests (was 11)")
by = {s["source"]: s for s in segs}
n0 = len(calls["chat"])
project.edit_source(jid, by[short[1]]["idx"], "15/12/2026")
project.translate_job(jid)
cp = [s for s in project.segments(jid) if s["source"] == "15/12/2026"][0]
check(cp["target"] == "15/12/2026" and len(calls["chat"]) == n0, "lines without words are copied, no model")
check(by[short[3]]["target"] == "EN " + short[3], "each short line gets its own translation back")
check(all(r["options"]["num_ctx"] == engine.NUM_CTX and r["options"].get("num_predict") for r in calls["chat"]),
      "answer length is capped and memory buffer is fixed")
check("Translation finished in" in project.get_job(jid)["message"], "finish message tells how long it took")

# a batch answer that doesn't line up falls back to one by one
calls["chat"].clear()
calls["broken_batches"] = True
project.translate_job(jid, redo=True)
segs = project.segments(jid)
check(all(s["status"] != "new" for s in segs) and
      {s["source"]: s for s in segs}[short[9]]["target"] == "EN " + short[9], "broken group answer: translated one by one")
calls["broken_batches"] = False

# the queue's turn limit counts model requests, not lines
calls["chat"].clear()
project.mark_for_redo(jid)
left = project.translate_job(jid, limit=1)
check(len(calls["chat"]) == 1 and left > 0, "one turn = one request (a group of lines)")
project.translate_job(jid)

# reading several scanned pages at once gives the same result as one by one
import make_samples  # noqa: E402
import pymupdf  # noqa: E402
from otranslate import ocr  # noqa: E402
from otranslate.formats import pdf_fmt  # noqa: E402
if ocr.available():
    one = S / "one.pdf"
    make_samples.make_letter_scan(one)
    src = pymupdf.open(one)
    multi = pymupdf.open()
    for _ in range(3):
        multi.insert_pdf(src)
    multi.save(S / "three.pdf")
    os.environ["OTRANSLATE_OCR_WORKERS"] = "1"
    t = time.time()
    a = pdf_fmt.extract(str(S / "three.pdf"), "vi")
    t_seq = time.time() - t
    os.environ["OTRANSLATE_OCR_WORKERS"] = "3"
    notes = []
    t = time.time()
    b = pdf_fmt.extract(str(S / "three.pdf"), "vi", progress=lambda i, n, note=None: notes.append(note))
    t_par = time.time() - t
    os.environ.pop("OTRANSLATE_OCR_WORKERS")
    check([x["text"] for x in a] == [x["text"] for x in b], f"parallel reading = same text ({len(a)} blocks)")
    check(any(n and "at a time" in n for n in notes), "progress says pages are read at the same time")
    print(f"     3 scanned pages: one by one {t_seq:.1f} s, at the same time {t_par:.1f} s ({os.cpu_count()} cores here)")
else:
    print("SKIP parallel reading (no Tesseract)")

print("ALL PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
