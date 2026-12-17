"""AI vision reading of scans, tested against a stand-in Ollama server (no real model needed).

The stand-in 'model' answers with the true text of whatever block it is shown (it recognises the
block roughly with Tesseract and looks the exact text up), except that it 'hallucinates' for the
title - which the app must reject."""
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="otr_vision_"))
os.environ["OTRANSLATE_HOME"] = str(TMP / "home")

from otranslate import config, ocr_vision, project  # noqa: E402
from tests import make_samples as ms  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok &= bool(cond)


TRUTH = ["TẬP ĐOÀN DẦU KHÍ SAO MAI", "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "CÔNG TY THĂM DÒ KHAI THÁC BIỂN",
         "Độc lập - Tự do - Hạnh phúc", "Số: 1576/SM-TDKT", "Hà Nội, ngày 23 tháng 11 năm 2026",
         "THÔNG BÁO", "Về việc phê duyệt kế hoạch khai thác năm 2027",
         "Kính gửi: Liên doanh Sao Mai", "KT. TỔNG GIÁM ĐỐC", "PHÓ TỔNG GIÁM ĐỐC", "Nguyễn Văn An"]
TRUTH += ms.LETTER_BODY + [c for row in ms.LETTER_TABLE for c in row]
HALLUCINATION = "Chúc mừng năm mới, an khang thịnh vượng"
calls = {"chat": 0}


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
        if self.path == "/api/ps":
            vram = 0 if calls.get("cpu") else 3_000_000_000
            return self._send({"models": [{"name": "qwen3-vl:4b", "size": 3_000_000_000, "size_vram": vram}]})
        if self.path == "/api/tags":
            self._send({"models": [{"name": "translategemma:4b"}, {"name": "qwen3-vl:4b"}, {"name": "llama3.2:3b"}]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/generate":
            calls["load"] = calls.get("load", 0) + 1
            return self._send({"done": True})
        if self.path == "/api/show":
            caps = {"translategemma:4b": ["completion", "vision"], "qwen3-vl:4b": ["completion", "vision"],
                    "llama3.2:3b": ["completion"]}[req["model"]]
            return self._send({"capabilities": caps})
        if self.path == "/api/chat":
            calls["chat"] += 1
            if calls.get("delay"):
                import time as _t
                _t.sleep(calls["delay"])
            import base64
            import io

            import pytesseract
            from PIL import Image
            img = Image.open(io.BytesIO(base64.b64decode(req["messages"][0]["images"][0])))
            from PIL import ImageOps
            img = ImageOps.expand(img.resize((img.width * 2, img.height * 2)), 40, fill="white")
            is_cell = "cell of a table" in req["messages"][0]["content"]
            seen = pytesseract.image_to_string(img, lang="vie", config="--psm 7" if is_cell else "--psm 6")
            pool = [c for row in ms.LETTER_TABLE for c in row] if is_cell else TRUTH
            best = max(pool, key=lambda t: ocr_vision.similarity(t, seen))
            answer = HALLUCINATION if best == "THÔNG BÁO" else best
            calls["sizes"] = calls.get("sizes", []) + [img.size]
            # streamed like Ollama: one JSON line per piece of text
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            for i in range(0, len(answer), 7):
                self.wfile.write((json.dumps({"message": {"content": answer[i:i + 7]}, "done": False}) + "\n").encode())
            self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())


server = HTTPServer(("127.0.0.1", 0), FakeOllama)
threading.Thread(target=server.serve_forever, daemon=True).start()
st = config.load_settings()
st.update(model="mock", ocr_engine="auto", ollama_url=f"http://127.0.0.1:{server.server_port}")
config.save_settings(st)

# 1. model discovery
ocr_vision.forget_models()
check(ocr_vision.installed_vision_models() == ["qwen3-vl:4b"],
      "finds vision models; leaves out the translation model and text-only models")
check(ocr_vision.pick_model() == "qwen3-vl:4b", "picks the best installed vision model")
from otranslate.formats import pdf_fmt  # noqa: E402
check(pdf_fmt._ocr_engine() != "vision" and pdf_fmt._ocr_engine(ai=True) == "vision",
      "AI reading only for documents that ask for it (the tick box); others stay fast")
from otranslate import db  # noqa: E402


def new_job(name, ai=1):
    j = project.create_job(pdf, name, "vi", "en")
    db.execute("UPDATE jobs SET read_ai=? WHERE id=?", (ai, j))
    return j

# 2. a fax-quality scan read with AI vision
pdf = TMP / "letter_fax.pdf"
ms.make_letter_scan(str(pdf), quality="fax")
jid = new_job(pdf.name)
project.extract_job(jid)
segs = project.segments(jid)
by_text = {s["source"]: s for s in segs}
check(calls["chat"] >= 15, f"each text block was shown to the vision model ({calls['chat']} calls)")
for para in ms.LETTER_BODY:
    check(para in by_text and by_text[para]["meta"].get("reader") == "vision",
          f"paragraph read exactly by the vision model: {para[:40]}…")
for t in ["KT. TỔNG GIÁM ĐỐC", "Kính gửi: Liên doanh Sao Mai", "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM"]:
    check(t in by_text, f"line read exactly: {t}")
check(HALLUCINATION not in by_text and any("THÔNG" in s["source"] for s in segs),
      "an invented answer is rejected and the page's own reading is kept")
cells = sorted((s["meta"]["cell"], s["source"]) for s in segs if s["meta"].get("kind") == "cell")
bad = [(s["source"], s["meta"].get("reader"), s["meta"].get("conf")) for s in segs
       if s["meta"].get("kind") == "cell" and s["source"] not in TRUTH]
check(not bad and len(cells) == 12, f"table cells read exactly, in place {bad}")
title = [s for s in segs if "THÔNG" in s["source"]]
check(title and title[0]["meta"]["align"] == "center" and title[0]["meta"]["bold"], "layout still detected")
check(calls.get("load", 0) >= 1, "the model is loaded once before reading")
big = max(h for w, h in calls["sizes"])
check(big < 2 * 400, f"crops are scaled down before they go to the model (tallest {big} px after the stand-in's x2)")
project.translate_job(jid)
outs = project.export_job(jid)
check(any(o.suffix == ".docx" for o in outs), "formatted Word file written")

# 3. a computer without a graphics card: only the doubtful parts are given to the model
n_all = calls["chat"]
calls["cpu"] = True
jid_cpu = new_job("cpu.pdf")
project.extract_job(jid_cpu)
n_cpu = calls["chat"] - n_all
check(0 < n_cpu < n_all, f"without a graphics card only doubtful blocks are re-read ({n_cpu} of {n_all})")
check("KT. TỔNG GIÁM ĐỐC" in [x["source"] for x in project.segments(jid_cpu)], "capitals are still re-read")
calls["cpu"] = False

# 3b. the model is too slow / short of memory: the document is still read, and the user is told why
real = ocr_vision.read_image


def too_slow(*a, **k):
    raise ocr_vision.VisionError("the vision model did not answer in time (timed out)")


ocr_vision.read_image = too_slow
jid3 = new_job("slow.pdf")
project.extract_job(jid3)
j3 = project.get_job(jid3)
check(j3["status"] == "ready" and len(project.segments(jid3)) > 10 and "AI reading stopped" in j3["message"],
      f"a slow model falls back to the standard OCR and says so ({j3['message'][:90]})")
ocr_vision.read_image = real

# 3c. two reading lanes: a slow AI read does not hold up normal documents; it can be skipped
import time  # noqa: E402
from otranslate import scheduler  # noqa: E402
calls["delay"] = 1.0
sched = scheduler.get()
sched.start()
ai_job = new_job("ai_lane.pdf", 1)
fast_job = new_job("fast_lane.pdf", 0)
sched.submit_read(ai_job)
time.sleep(0.5)
sched.submit_read(fast_job)
t0 = time.time()
while project.get_job(fast_job)["status"] in ("queued", "extracting") and time.time() - t0 < 120:
    time.sleep(0.5)
check(project.get_job(fast_job)["status"] in ("ready", "waiting", "translating", "done")
      and project.get_job(ai_job)["status"] == "extracting",
      "a normal document is read while another is still being read with AI")
sched.skip_ai(ai_job)
t0 = time.time()
while project.get_job(ai_job)["status"] in ("queued", "extracting") and time.time() - t0 < 120:
    time.sleep(0.5)
j = project.get_job(ai_job)
check(j["status"] in ("ready", "waiting", "translating", "done") and len(project.segments(ai_job)) > 10,
      f"'Skip AI reading' finishes the document the normal way ({j['message'][:70]})")
for x in (ai_job, fast_job):
    sched.stop(x, quiet=True)

# deleting a document that is being read frees the reading lane at once
from otranslate import app as webapp  # noqa: E402
gone = new_job("deleted_while_reading.pdf", 1)
after = new_job("after_delete.pdf", 1)
sched.submit_read(gone)
time.sleep(4)
sched.submit_read(after)
webapp.app.test_client().post(f"/job/{gone}/delete")
t0 = time.time()
while project.get_job(after)["status"] == "queued" and time.time() - t0 < 60:
    time.sleep(0.5)
check(project.get_job(after)["status"] != "queued" and time.time() - t0 < 30,
      f"deleting a document that is being read lets the next one start ({time.time() - t0:.0f} s)")
sched.skip_ai(after)
t0 = time.time()
while project.get_job(after)["status"] in ("queued", "extracting") and time.time() - t0 < 120:
    time.sleep(0.5)
sched.stop(after, quiet=True)
calls["delay"] = 0

# 4. Ollama not running: falls back to Tesseract instead of failing
st = config.load_settings()
st.update(ocr_engine="vision", ollama_url="http://127.0.0.1:9")
config.save_settings(st)
ocr_vision.forget_models()
jid2 = new_job("again.pdf")
project.extract_job(jid2)
j2 = project.get_job(jid2)
check(j2["status"] == "ready" and len(project.segments(jid2)) > 10,
      f"without Ollama the scan is still read with Tesseract ({j2['status']}: {j2['message']})")

server.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
sys.exit(0 if ok else 1)
