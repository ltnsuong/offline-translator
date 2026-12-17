"""Align an original document with its verified translation into sentence pairs for the
translation memory (what Trados calls "alignment").

How the pairs are found (no AI model needed, works offline in seconds):
1. Both files are read with the normal readers (Word, Excel, PDF, scans with OCR, text).
2. Paragraphs are paired first, then the sentences inside each pair of paragraphs.
3. Pairing is the classic Gale-Church method - a translation's length is roughly proportional to
   the original's - combined with "anchors" that survive translation: numbers and dates
   (25 tháng 02 năm 2026 = March 12, 2026 = 25.02.2026), codes and names in Latin letters
   (115/QĐ-SCT, SMP-HH, Sao Mai). One sentence translated as two, or a paragraph left out,
   is handled.
Every pair gets a confidence score; doubtful ones are shown for checking before anything is saved."""
import json
import logging
import math
import re
import shutil
import threading
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

from . import config

ALIGN_DIR = config.DATA / "alignments"

# ---------------------------------------------------------------------------------------- reading


def read_units(path, lang, note=None):
    """Paragraph texts of a document, in reading order. note(text) reports progress (scans)."""
    from .formats import handler_for, image_to_pdf, kind_of
    path = Path(path)
    if kind_of(path.name) == "image":
        pdf = path.with_suffix(".pdf")
        image_to_pdf(str(path), str(pdf))
        path = pdf
    h = handler_for(path)
    if path.suffix.lower() == ".pdf":
        def prog(i, n, extra=None):
            if note:
                note(f"page {min(i + 1, n)} of {n}" + (f" ({extra})" if extra else ""))
        segs = h.extract(str(path), lang, force_ocr=False, ai=False, progress=prog)
    else:
        segs = h.extract(str(path), lang)
    out = []
    for s in segs:
        t = re.sub(r"</?g\d+>", "", s.get("text") or "")
        t = re.sub(r"\s+", " ", t).strip()
        if t and re.search(r"[^\W\d_]|\d", t):
            out.append(t)
    return _join_page_breaks(out)


def _join_page_breaks(units):
    """A paragraph that runs on to the next page comes back in two pieces, sometimes with a stamp
    or page header in between ('… bảo đảm tiến độ' / 'LS P VN' / 'trong năm 2027, …'). A piece that
    starts with a small letter is joined to the last long paragraph that has not ended its sentence."""
    out = []
    for t in units:
        if t[:1].islower() and out:
            for k in range(len(out) - 1, max(-1, len(out) - 5), -1):
                prev = out[k]
                if len(prev) >= 40:
                    if not re.search(r"[.;:!?]$", prev.rstrip()):
                        out[k] = prev.rstrip() + " " + t
                        t = None
                    break
            if t is None:
                continue
        out.append(t)
    return out


# ------------------------------------------------------------------------------------- sentences

_ABBR = {"no", "mr", "mrs", "ms", "dr", "st", "ltd", "co", "inc", "corp", "jsc", "vs", "e.g", "i.e", "etc",
         "art", "fig", "tel", "ext", "approx", "dept", "tp", "q", "p", "ts", "ths", "ks", "pgs", "gs", "ông",
         "т", "г", "гг", "ул", "им", "т.д", "т.п", "т.е", "д", "стр", "рис", "см", "тыс", "млн", "млрд", "руб",
         "долл", "англ", "напр", "п", "пп", "ст", "кв", "м", "км"}
_SENT_END = re.compile(r"([.!?…]+[\"”»)]*)\s+(?=[\"“«(]?[A-ZÀ-ỸĐА-ЯЁ0-9])")


def split_sentences(text):
    """Sentences of a paragraph. Abbreviations (No., Ltd., S.I., т.д.) and numbers do not end one."""
    parts, start = [], 0
    for m in _SENT_END.finditer(text):
        before = text[start:m.end(1)]
        word = re.search(r"([\w.]+)[.!?…]+[\"”»)]*$", before)
        w = (word.group(1) if word else "").lower().rstrip(".")
        initial = len(w) == 1 or re.fullmatch(r"(?:[^\W\d_]\.)+[^\W\d_]", w or "-") is not None
        if w in _ABBR or initial:
            continue                      # an abbreviation or an initial such as "S." in "S.I."
        parts.append(text[start:m.end(1)].strip())
        start = m.end()
    rest = text[start:].strip()
    if rest:
        parts.append(rest)
    return parts or [text]


# --------------------------------------------------------------------------------------- anchors

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12,
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8, "сентябр": 9,
    "октябр": 10, "ноябр": 11, "декабр": 12,
}


def _strip(s):
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    return "".join(c for c in s if not unicodedata.combining(c))


def anchors(text):
    """Things that stay the same in a translation: numbers (dates normalised, '#…') and codes or
    names written in Latin letters ('@…')."""
    out = set()
    # month names -> numbers (English / Russian); Vietnamese "tháng 02" already has the number
    for m in re.finditer(r"[^\W\d_]+", text):
        w = m.group(0).lower()
        for k, v in _MONTHS.items():
            if w == k or (len(k) > 2 and w.startswith(k) and len(w) - len(k) <= 3):
                if k == "ма" and not re.fullmatch(r"ма[яйе]", w):
                    continue
                if k == "may" and m.group(0) == "may":
                    continue              # the verb "may"
                out.add(f"#{v}")
                break
    for n in re.findall(r"\d+(?:[.,]\d+)*", text):
        parts = re.split(r"[.,]", n)
        for part in parts:                # 25.02.2026 also gives 25, 2 and 2026
            if part.isdigit():
                out.add(f"#{int(part)}")
    # whole words only (so "Quy" is not cut out of "Quyết"): codes with digits or several capitals
    # (115/QĐ-SCT, SMP-HH, SMJ) and names (Sao Mai, Lam Son)
    for code in re.findall(r"(?<![^\W\d_])[A-Za-zĐđ][\wĐđ&\-/.]*[\wĐđ](?![^\W\d_])", text):
        if not re.fullmatch(r"[A-Za-z0-9ĐđÀ-ỹ&\-/.]+", code):
            continue
        caps = sum(c.isupper() for c in code)
        if any(c.isdigit() for c in code) or caps >= 2 or (code[0].isupper() and len(code) >= 5
                                                             and re.fullmatch(r"[A-Za-z]+", code)):
            out.add("@" + _strip(code))
    return out


def _anchor_score(a, b):
    """-1 (clearly different) .. +1 (same anchors); 0 when there is nothing to compare.
    Numbers must agree; codes and names only count when they appear on both sides (an English
    'Decision' has no Vietnamese twin, so it must not count against a pair)."""
    na, nb = {x for x in a if x[0] == "#"}, {x for x in b if x[0] == "#"}
    ca, cb = {x for x in a if x[0] == "@"}, {x for x in b if x[0] == "@"}
    common = len(ca & cb)
    if na and nb:
        inter = len(na & nb)
        score = (2 * inter / (len(na) + len(nb))) * 2 - 1 if inter else -1.0
    elif na or nb:
        score = -0.6 if len(na | nb) >= 2 else -0.2
    else:
        return min(1.0, 0.5 * common)
    return min(1.0, score + (0.3 * min(common, 2) if common else 0.0))


# ----------------------------------------------------------------------------------- Gale-Church

BEADS = {(1, 1): 0.89, (1, 0): 0.0099, (0, 1): 0.0099, (2, 1): 0.089, (1, 2): 0.089, (2, 2): 0.002,
         (3, 1): 0.004, (1, 3): 0.004}
_PRIOR = {k: -math.log(v) for k, v in BEADS.items()}


def _norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _length_match(ls, lt, ratio):
    """Probability-like score 0..1 that a text of ls characters translates into lt characters."""
    if ls == 0 or lt == 0:
        return 0.0
    mean = ls * ratio
    # short texts (headings) vary much more in length between languages
    delta = (lt - mean) / math.sqrt(max(ls, 40) * 12 * max(ratio, 0.3))
    return 2 * (1 - _norm_cdf(abs(delta)))


def _cost(src, tgt, ratio, a_src, a_tgt):
    ls, lt = sum(len(x) for x in src), sum(len(x) for x in tgt)
    bead = (len(src), len(tgt))
    if 0 in bead:
        return _PRIOR[bead] + 1.5
    p = _length_match(ls, lt, ratio)
    c = -math.log(max(p, 1e-12)) + _PRIOR[bead]
    sa = set().union(*a_src) if a_src else set()
    ta = set().union(*a_tgt) if a_tgt else set()
    c -= 3.0 * _anchor_score(sa, ta)
    return c


def _confidence(src, tgt, ratio):
    if not src or not tgt:
        return 0
    ls = sum(map(len, src))
    p = _length_match(ls, sum(map(len, tgt)), ratio)
    a = _anchor_score(set().union(*map(anchors, src)), set().union(*map(anchors, tgt)))
    conf = 100 * p if a == 0 else 100 * (0.45 * p + 0.55 * (a + 1) / 2)
    if len(src) != 1 or len(tgt) != 1:
        conf *= 0.85
    if a <= 0 and ls < 80:
        # a short line with no number, code or name in common: length alone proves nothing
        # ("Q. CỤC TRƯỞNG" vs "Recipients:"), so never sure on its own
        conf = min(conf, 45)
    return int(round(min(100, max(0, conf))))


def align_lists(src, tgt, ratio=None):
    """Pairs of (list of src items, list of tgt items) covering both lists in order."""
    n, m = len(src), len(tgt)
    if not n or not m:
        return [(src, [])] if src else ([([], tgt)] if tgt else [])
    ratio = ratio or (sum(map(len, tgt)) / max(1, sum(map(len, src))))
    a_s, a_t = [anchors(x) for x in src], [anchors(x) for x in tgt]
    INF = float("inf")
    band = max(12, abs(n - m) + 12)
    cost = {(0, 0): (0.0, None)}
    for i in range(n + 1):
        jc = i * m / n
        for j in range(max(0, int(jc - band)), min(m, int(jc + band)) + 1):
            if (i, j) == (0, 0):
                continue
            best = (INF, None)
            for (di, dj) in BEADS:
                pi, pj = i - di, j - dj
                if pi < 0 or pj < 0 or (pi, pj) not in cost:
                    continue
                c = cost[(pi, pj)][0] + _cost(src[pi:i], tgt[pj:j], ratio, a_s[pi:i], a_t[pj:j])
                if c < best[0]:
                    best = (c, (pi, pj))
            if best[1] is not None:
                cost[(i, j)] = best
    if (n, m) not in cost:                 # very uneven documents: fall back to one block
        return [(src, tgt)]
    out, ij = [], (n, m)
    while ij != (0, 0):
        prev = cost[ij][1]
        out.append((src[prev[0]:ij[0]], tgt[prev[1]:ij[1]]))
        ij = prev
    return out[::-1]


def align(src_units, tgt_units):
    """Sentence pairs [{src, tgt, conf, kind}] from two lists of paragraphs."""
    ratio = sum(map(len, tgt_units)) / max(1, sum(map(len, src_units)))
    pairs = []
    for s_par, t_par in _drop_scraps(align_lists(src_units, tgt_units, ratio)):
        if not s_par or not t_par:
            pairs.append({"src": " ".join(s_par), "tgt": " ".join(t_par), "conf": 0,
                          "kind": "missing", "ok": False})
            continue
        s_sent = [x for p in s_par for x in split_sentences(p)]
        t_sent = [x for p in t_par for x in split_sentences(p)]
        sub = align_lists(s_sent, t_sent, ratio) if (len(s_sent) > 1 or len(t_sent) > 1) else [(s_sent, t_sent)]
        # if sentence pairing looks poor, keep the paragraph pair instead
        confs = [_confidence(a, b, ratio) for a, b in sub]
        if any(not a or not b for a, b in sub) and len(s_par) == 1 and len(t_par) == 1:
            sub, confs = [(s_par, t_par)], [_confidence(s_par, t_par, ratio)]
        for (a, b), c in zip(sub, confs):
            kind = "1-1" if len(a) == 1 and len(b) == 1 else f"{len(a)}-{len(b)}"
            if not a or not b:
                kind = "missing"
            pairs.append({"src": " ".join(a), "tgt": " ".join(b), "conf": c, "kind": kind,
                          "ok": bool(a and b) and c >= 50})
    _sandwich(pairs)
    return pairs


def _scrap(text, other):
    """A short piece with nothing in common with the other side - a stamp, page number or OCR noise
    ('1.-42. Lnhne') - that should not be glued into a pair."""
    words = re.findall(r"[^\W\d_]{2,}", text)
    return len(text) < 20 and len(words) <= 2 and not (anchors(text) & anchors(other))


def _drop_scraps(beads):
    out = []
    for s, t in beads:
        if len(s) > 1 and t:
            other = " ".join(t)
            for x in [x for x in s if _scrap(x, other)]:
                out.append(([x], []))
            s = [x for x in s if not _scrap(x, other)] or s
        if len(t) > 1 and s:
            other = " ".join(s)
            for x in [x for x in t if _scrap(x, other)]:
                out.append(([], [x]))
            t = [x for x in t if not _scrap(x, other)] or t
        out.append((s, t))
    return out


def overall(pairs):
    """0-100: how well the two documents match as a whole. Low = probably not translations of
    each other (wrong file chosen), so nothing should be pre-selected."""
    paired = [p["conf"] for p in pairs if p["src"] and p["tgt"]]
    if not paired:
        return 0
    return int(round(sum(paired) / len(pairs)))


def _sandwich(pairs):
    """A short run (up to 3) of one-to-one pairs between two sure pairs - or the start of the
    document - can only be paired one way, so it is right even without anchors
    (e.g. 'BỘ CÔNG THƯƠNG' / 'CỤC QUẢN LÝ NĂNG LƯỢNG' before 'Số: 01/TB-NLDK')."""
    def sure(k):
        if k < 0:
            return True           # the top of a document (letterhead) is in the same order in both
        if k >= len(pairs):
            return False          # the end is not: signature and "recipients" blocks are often swapped
        p = pairs[k]
        return p["kind"] in ("1-1", "1-2", "2-1") and p["conf"] >= 70
    k = 0
    while k < len(pairs):
        if sure(k):
            k += 1
            continue
        e = k
        while e < len(pairs) and not sure(e):
            e += 1
        run = pairs[k:e]
        if len(run) <= 3 and all(p["kind"] == "1-1" for p in run) and sure(k - 1) and sure(e):
            for p in run:
                p["conf"] = max(p["conf"], 70)
                p["ok"] = True
        k = e


# ------------------------------------------------------------------------------- saved alignments

_lock = threading.Lock()


def _dir(aid):
    return ALIGN_DIR / aid


def _save(aid, data):
    p = _dir(aid) / "align.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def load(aid):
    p = _dir(aid) / "align.json"
    if not re.fullmatch(r"[0-9a-f]{10}", aid or "") or not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def list_all():
    if not ALIGN_DIR.exists():
        return []
    out = []
    for d in ALIGN_DIR.iterdir():
        a = load(d.name)
        if a:
            a = dict(a)
            a.pop("pairs", None)
            out.append(a)
    return sorted(out, key=lambda a: a["created"], reverse=True)


def create(src_file, src_name, tgt_file, tgt_name, src_lang, tgt_lang):
    """Start aligning two uploaded files (in the background). Returns the alignment id."""
    aid = uuid.uuid4().hex[:10]
    d = _dir(aid)
    (d / "src").mkdir(parents=True)
    (d / "tgt").mkdir()
    sp, tp = d / "src" / _safe(src_name), d / "tgt" / _safe(tgt_name)
    shutil.copy(src_file, sp)
    shutil.copy(tgt_file, tp)
    data = {"id": aid, "created": datetime.now().isoformat(timespec="seconds"), "src_name": src_name,
            "tgt_name": tgt_name, "src_lang": src_lang, "tgt_lang": tgt_lang, "status": "reading",
            "message": "Reading the two documents…", "pairs": [], "saved": 0}
    _save(aid, data)
    threading.Thread(target=_run, args=(aid, sp, tp), daemon=True, name=f"align-{aid}").start()
    return aid


def _safe(name):
    return "".join(c for c in Path(name).name if c not in '\\/:*?"<>|') or "file"


def _run(aid, sp, tp):
    data = load(aid)
    try:
        import time
        t0 = time.time()

        def note(which):
            def f(text):
                data["message"] = f"Reading the {which}: {text}… ({int(time.time() - t0)} s) - scans are read with OCR, " \
                                  f"about half a minute per page"
                _save(aid, data)
            return f
        data["message"] = "Reading the original…"
        _save(aid, data)
        su = read_units(sp, data["src_lang"], note("original"))
        data["message"] = "Reading the translation…"
        _save(aid, data)
        tu = read_units(tp, data["tgt_lang"], note("translation"))
        if not su or not tu:
            raise RuntimeError("No text was found in " + ("the original" if not su else "the translation"))
        data["message"] = "Pairing the sentences…"
        _save(aid, data)
        data["pairs"] = align(su, tu)
        data["match"] = overall(data["pairs"])
        if data["match"] < 50:
            for p in data["pairs"]:
                p["ok"] = False
            data.update(status="ready", message=f"These two documents do not look like translations of each "
                        f"other (match {data['match']}%). Check that you chose the right files; nothing was "
                        f"pre-selected.")
        else:
            good = sum(1 for p in data["pairs"] if p["ok"])
            data.update(status="ready", message=f"{len(data['pairs'])} pairs found; {good} look reliable "
                        f"(documents match {data['match']}%). Check the others, then add them to memory.")
    except Exception as e:
        logging.exception("Alignment %s failed", aid)
        data.update(status="error", message=f"Could not align the documents: {e}")
    _save(aid, data)


def score(pairs):
    """Confidence for each pair (after you moved text between rows): length and shared numbers/names."""
    ls = sum(len(p.get("src") or "") for p in pairs)
    lt = sum(len(p.get("tgt") or "") for p in pairs)
    ratio = lt / max(1, ls) if ls and lt else 1.0
    return [_confidence([p["src"]], [p["tgt"]], ratio) if (p.get("src") or "").strip() and (p.get("tgt") or "").strip()
            else 0 for p in pairs]


def update_pairs(aid, pairs):
    with _lock:
        data = load(aid)
        if not data:
            return None
        data["pairs"] = [{"src": p.get("src", ""), "tgt": p.get("tgt", ""), "conf": int(p.get("conf", 0)),
                          "kind": p.get("kind", "1-1"), "ok": bool(p.get("ok"))} for p in pairs]
        _save(aid, data)
        return data


def add_to_memory(aid):
    """Selected pairs go into translation memory as translations verified by a translator."""
    from . import memory
    with _lock:
        data = load(aid)
        n = 0
        for p in data["pairs"]:
            if p.get("ok") and p["src"].strip() and p["tgt"].strip():
                memory.tm_add(data["src_lang"], data["tgt_lang"], p["src"], p["tgt"], origin="human",
                              client="aligned: " + data["src_name"][:60])
                n += 1
        data["saved"] = n
        data["message"] = f"{n} pairs added to translation memory."
        _save(aid, data)
        return n


def delete(aid):
    if load(aid):
        shutil.rmtree(_dir(aid), ignore_errors=True)
