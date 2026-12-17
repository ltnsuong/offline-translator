"""Read scans with a local AI vision model (through Ollama), the way a person - or Claude - reads them.

Tesseract finds where the text is: blocks, lines, table cells, columns, stamps. That layout is
kept. Each text block is then cut out of the page image and given to the vision model, which
reads the words with their accents far better than letter-by-letter OCR. Everything stays on this
computer: the model runs in Ollama on 127.0.0.1, like the translation model.

Safety: a small model can misread or "invent" text. Every answer is compared with what Tesseract
saw in the same place (letters only, ignoring accents); if they do not plausibly match, the
Tesseract reading is kept and the block is marked for checking."""
import base64
import io
import json
import logging
import re
import threading
import urllib.error
import urllib.request

from . import config

LANG_NAMES = {"vi": "Vietnamese", "en": "English", "ru": "Russian"}
# Preference order when the user has not picked a model. Qwen3-VL reads Vietnamese and Russian
# documents best among small local models; Gemma 3 is the same family as TranslateGemma.
PREFERRED = ["qwen3-vl:8b", "qwen3-vl:4b", "qwen3-vl:2b", "qwen3-vl",
             "qwen2.5vl:7b", "qwen2.5vl:3b", "qwen2.5vl",
             "gemma3:12b", "gemma3:4b", "gemma3",
             "minicpm-v", "llama3.2-vision", "granite3.2-vision"]
MATCH_MIN = 62        # letters-only similarity (0-100) needed to trust the model over Tesseract
_cache = {"url": None, "models": None, "caps": {}}


class VisionError(Exception):
    pass


def _opener():
    from .engine import LOCAL, _check_local
    url = config.load_settings()["ollama_url"].rstrip("/")
    _check_local(url)
    return LOCAL, url


def _post(path, payload, timeout):
    opener, url = _opener()
    req = urllib.request.Request(url + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise VisionError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:200]}")
    except urllib.error.URLError as e:
        raise VisionError(f"Cannot reach Ollama ({e.reason})")
    except (TimeoutError, OSError) as e:
        raise VisionError(f"the vision model did not answer in time ({e}); the computer may be too slow "
                          f"or short of memory for it")
    except ValueError as e:
        raise VisionError(f"unexpected answer from Ollama ({e})")


def installed_vision_models():
    """Names of installed Ollama models that can look at images."""
    opener, url = _opener()
    if _cache["url"] == url and _cache["models"] is not None:
        return _cache["models"]
    try:
        with opener.open(urllib.request.Request(url + "/api/tags"), timeout=5) as r:
            names = [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
    except Exception:
        return []
    found = []
    for n in names:
        if "translategemma" in n:            # translates what it sees; not for copying text out
            continue
        try:
            info = _post("/api/show", {"model": n}, 10)
        except VisionError:
            continue
        caps = info.get("capabilities") or []
        _cache["caps"][n] = caps
        if "vision" in caps or (not caps and any(k in n for k in ("vl", "vision", "minicpm-v", "llava"))):
            found.append(n)
    _cache.update(url=url, models=found)
    return found


def forget_models():
    _cache.update(url=None, models=None, caps={})


def pick_model():
    """The model chosen in Settings, or the best installed one; None if there is none."""
    want = config.load_settings().get("vision_model") or ""
    have = installed_vision_models()
    if want and (want in have or f"{want}:latest" in have):
        return want
    for p in PREFERRED:
        hit = next((h for h in have if h == p or h.startswith(p + ":") or h == p + ":latest"), None)
        if hit:
            return hit
    return have[0] if have else None


def available():
    try:
        return pick_model() is not None
    except Exception:
        return False


def _prompt(lang, kind):
    name = LANG_NAMES.get(lang, "the document's language")
    what = "one cell of a table" if kind == "cell" else "a piece of a scanned document"
    return (f"The image shows {what}, written in {name}. Copy out exactly the text you see, "
            f"letter for letter, with every accent and punctuation mark. Do not translate, correct, explain "
            f"or add anything, and do not use Markdown. Keep the line breaks. If there is no text, answer with nothing.")


def _clean_answer(text):
    t = (text or "").strip()
    t = re.sub(r"^```[a-z]*\n?|```$", "", t).strip()
    t = re.sub(r"^(here is|here's|the text (in|from) the image|text:)[^\n]*:\s*\n", "", t, flags=re.I)
    t = t.replace("**", "").replace("__", "")
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    return t.strip().strip('"“”').strip()


IDLE_TIMEOUT = 300     # give up only if the model says nothing at all for this long
LINE_PX = 30           # crops are scaled so a line of text is about this many pixels high


def _stream_chat(payload):
    """POST /api/chat with streaming: a slow computer can take minutes per block, which is fine as
    long as the model keeps writing; only silence counts as a time-out."""
    opener, url = _opener()
    payload = dict(payload, stream=True)
    req = urllib.request.Request(url + "/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    parts = []
    try:
        with opener.open(req, timeout=IDLE_TIMEOUT) as r:
            for line in r:
                if not line.strip():
                    continue
                msg = json.loads(line.decode())
                if msg.get("error"):
                    raise VisionError(f"Ollama error: {msg['error']}")
                parts.append((msg.get("message") or {}).get("content", ""))
                if msg.get("done"):
                    break
    except urllib.error.HTTPError as e:
        raise VisionError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:200]}")
    except urllib.error.URLError as e:
        raise VisionError(f"Cannot reach Ollama ({e.reason})")
    except (TimeoutError, OSError) as e:
        raise VisionError(f"the vision model did not answer in time ({e}); the computer may be too slow "
                          f"or short of memory for it")
    except ValueError as e:
        raise VisionError(f"unexpected answer from Ollama ({e})")
    return "".join(parts)


def warm_up(model):
    """Load the model into memory once (this alone can take minutes on a laptop) and report whether
    it runs on a graphics card. Returns 'gpu', 'cpu' or 'unknown'."""
    _post("/api/generate", {"model": model, "prompt": "", "keep_alive": "15m"}, 900)
    try:
        opener, url = _opener()
        with opener.open(urllib.request.Request(url + "/api/ps"), timeout=10) as r:
            for m in json.loads(r.read().decode()).get("models", []):
                if m.get("name") == model or m.get("model") == model:
                    return "gpu" if (m.get("size_vram") or 0) > 0.5 * (m.get("size") or 1) else "cpu"
    except Exception:
        pass
    return "unknown"


def _shrink(img, line_px):
    """Scale a crop so its text lines are about LINE_PX high: far less work for the model, with no
    loss in reading (a 300-dpi scan is much sharper than the model needs)."""
    if line_px and line_px > LINE_PX * 1.15:
        f = LINE_PX / line_px
        img = img.resize((max(8, int(img.width * f)), max(8, int(img.height * f))))
    if img.width > 1600:
        f = 1600 / img.width
        img = img.resize((1600, max(8, int(img.height * f))))
    return img


def read_image(img, lang, kind="block", model=None, timeout=None, line_px=None):
    """Text in a PIL image, read by the vision model."""
    model = model or pick_model()
    if not model:
        raise VisionError("No vision model is installed in Ollama")
    buf = io.BytesIO()
    _shrink(img, line_px).convert("RGB").save(buf, "PNG")
    payload = {
        "model": model, "keep_alive": "15m",
        "options": {"temperature": 0, "num_predict": 1024},
        "messages": [{"role": "user", "content": _prompt(lang, kind),
                      "images": [base64.b64encode(buf.getvalue()).decode()]}],
    }
    if "thinking" in _cache["caps"].get(model, []):
        payload["think"] = False             # just copy the text; no long reasoning first
    try:
        text = _stream_chat(payload)
    except VisionError as e:
        if "think" not in payload or "think" not in str(e).lower():
            raise
        payload.pop("think")                 # this Ollama/model does not accept the setting
        text = _stream_chat(payload)
    return _clean_answer(text)


def _letters(s):
    from .vi_fix import base
    return re.sub(r"[^a-z0-9а-яё]", "", base(s or ""))


def similarity(a, b):
    from rapidfuzz import fuzz
    la, lb = _letters(a), _letters(b)
    if not la or not lb:
        return 0.0
    return fuzz.ratio(la, lb)


def accept(vision_text, tess_text, tess_conf):
    """Trust the model only when its reading plausibly says the same as the page (letters only,
    accents ignored) - or when Tesseract could hardly read the block and the lengths agree."""
    if not vision_text.strip():
        return False
    sim = similarity(vision_text, tess_text)
    if sim >= MATCH_MIN:
        return True
    la, lt = len(_letters(vision_text)), len(_letters(tess_text))
    return tess_conf is not None and tess_conf < 60 and lt and 0.6 <= la / lt <= 1.6


def _join(text):
    """Lines of one paragraph -> one string; words broken with a hyphen at the line end are joined."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    out = ""
    for ln in lines:
        if out.endswith("-") and ln[:1].islower():
            out = out[:-1] + ln
        else:
            out = (out + " " + ln).strip()
    return out


_device = {}
STOP = set()                     # job ids whose AI reading the user skipped
_ctx = threading.local()         # which job this reading thread is working on


def set_job(job_id):
    _ctx.job_id = job_id


def current_job():
    return getattr(_ctx, "job_id", None)


ABORT = set()                    # job ids deleted while being read: stop reading at once


def _stopped():
    j = getattr(_ctx, "job_id", None)
    return j in STOP or j in ABORT


def aborted():
    return getattr(_ctx, "job_id", None) in ABORT


def unload(model=None):
    """Free the vision model's memory right away, so the translation model has room."""
    model = model or pick_model()
    if model:
        try:
            _post("/api/generate", {"model": model, "prompt": "", "keep_alive": 0}, 30)
        except VisionError:
            pass


def reread_blocks(page_img, blocks, scale, lang, note=None, table_img=None):
    """Re-read the text of each block with the vision model. blocks: ocr.ocr_page blocks (bbox in pt).
    page_img: the rendered page (PIL); table_img: the same page with the table contents kept (table
    cells are read from it); scale: pixels per pt. Changes blocks in place."""
    import time
    model = pick_model()
    if not model:
        raise VisionError("No vision model is installed in Ollama")
    if note:
        note(f"loading the AI reading model {model} (the first time can take a few minutes)")
    device = warm_up(model)                  # instant when it is already loaded
    if _device.get(model) != device:
        logging.info("Vision model %s runs on %s", model, device)
    _device[model] = device
    scope = config.load_settings().get("vision_scope", "auto")
    only_doubtful = scope == "doubtful" or (scope == "auto" and _device[model] == "cpu")
    todo = [b for b in blocks if _worth_rereading(b, lang) and (not only_doubtful or _doubtful(b, lang))]
    failures, started = 0, time.time()
    W, H = page_img.size
    for k, b in enumerate(todo, 1):
        if _stopped():
            raise VisionError("you skipped AI reading")
        if note:
            eta = ""
            if k > 2:
                left = (time.time() - started) / (k - 1) * (len(todo) - k + 1)
                eta = f", about {max(1, round(left / 60))} min left on this page"
            note(f"AI reading{' (doubtful parts)' if only_doubtful else ''} block {k} of {len(todo)}{eta}")
        x0, y0, x1, y1 = b["bbox"]
        pad = (-2 if b.get("kind") == "cell" else 6) * scale     # cells: just inside the borders
        box = (max(0, int(x0 * scale - pad)), max(0, int(y0 * scale - pad)),
               min(W, int(x1 * scale + pad)), min(H, int(y1 * scale + pad)))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            continue
        lines = b.get("line_boxes") or []
        line_px = (sorted(lb[3] - lb[1] for lb in lines)[len(lines) // 2] * scale) if lines else \
            (b.get("size") or 12) * 1.2 * scale
        src = table_img if (b.get("kind") == "cell" and table_img is not None) else page_img
        try:
            got = read_image(src.crop(box), lang, b.get("kind", "block"), model, line_px=line_px)
        except VisionError as e:
            logging.warning("Vision model failed on a block: %s", e)
            failures += 1
            if "Cannot reach" in str(e) or "memory" in str(e).lower() or failures >= 2:
                raise                     # the page is read again without the model
            continue
        failures = 0
        got = _join(got) if b.get("kind") != "cell" else " ".join(got.split())
        if accept(got, b["text"], b.get("conf")):
            if got != b["text"]:
                b["tess_text"] = b["text"]
            b["text"] = got
            b["reader"] = "vision"
            b["conf"] = max(b.get("conf") or 0, 95.0)
            b["unsure"], b["fixed"] = [], []
        else:
            b["reader"] = "tesseract"
            b["vision_rejected"] = got[:300]
            logging.info("Vision reading rejected (%.0f%% match): %r vs %r",
                         similarity(got, b["text"]), got[:80], b["text"][:80])


def _doubtful(b, lang):
    """Blocks where the normal OCR is most likely wrong - the ones worth the AI's time on a slow
    computer: low confidence, words it was unsure of, accents the dictionary had to fix, and
    Vietnamese capitals (stacked accents like Ổ Ố Ề are Tesseract's weak spot)."""
    t = b.get("text", "")
    letters = [c for c in t if c.isalpha()]
    caps = len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    return ((b.get("conf") or 0) < 93 or b.get("unsure") or b.get("fixed")
            or (lang == "vi" and caps))


def _worth_rereading(b, lang):
    letters = sum(ch.isalpha() for ch in b.get("text", ""))
    if b.get("kind") == "cell":
        return letters >= 2 and (lang == "vi" or (b.get("conf") or 0) < 92)
    if letters < 2:
        return False
    # Tesseract is reliable for English/Russian when it is confident; Vietnamese accents are
    # often wrong even when it is confident, so every Vietnamese block is re-read.
    return lang == "vi" or (b.get("conf") or 0) < 92
