"""Jobs: a document goes through extract -> translate (TM + local model) -> review -> export."""
import re
import json
import logging
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import config, db, engine, learning, memory, qa
from .formats import handler_for, image_to_pdf, kind_of

_running = {}          # job_id -> threading.Event (set = cancel)


def job_dir(job_id) -> Path:
    return config.JOBS / job_id


def get_job(job_id):
    rows = db.query("SELECT * FROM jobs WHERE id=?", (job_id,))
    return rows[0] if rows else None


def list_jobs():
    return db.query("SELECT * FROM jobs ORDER BY created DESC")


def _set(job_id, **kw):
    cols = ", ".join(f"{k}=?" for k in kw)
    db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*kw.values(), job_id))


def source_path(job):
    d = job_dir(job["id"])
    ext = ".pdf" if job["kind"] in ("pdf", "image") else "." + job["kind"]
    return d / ("source" + ext)


def create_job(upload_path, filename, src_lang, tgt_lang):
    if src_lang not in config.LANGS or tgt_lang not in config.LANGS or src_lang == tgt_lang:
        raise ValueError("Choose two different languages among vi, en, ru")
    kind = kind_of(filename)
    job_id = uuid.uuid4().hex[:10]
    d = job_dir(job_id)
    (d / "output").mkdir(parents=True, exist_ok=True)
    db.execute("INSERT INTO jobs (id, filename, kind, src_lang, tgt_lang, status) VALUES (?,?,?,?,?,?)",
               (job_id, filename, kind, src_lang, tgt_lang, "new"))
    job = get_job(job_id)
    if kind == "image":
        image_to_pdf(str(upload_path), str(source_path(job)))
    else:
        shutil.copy(upload_path, source_path(job))
    return job_id


def _warm_translation_model(job):
    """Load the translation model while the document is being read, unless the AI vision model reads
    it (then both models would fight for memory on a laptop)."""
    s = config.load_settings()
    if s.get("model") == "mock" or not s.get("warm_up", True):
        return
    read_ai = job.get("read_ai", -1)
    if read_ai == 1 or (read_ai in (None, -1) and s.get("ocr_engine") == "vision"):
        return
    try:
        eng = engine.get_engine(s)
    except Exception:
        return
    if hasattr(eng, "warm_up"):
        start_background(eng.warm_up)


def extract_job(job_id, force_ocr=False):
    job = get_job(job_id)
    if job is None:
        return
    _set(job_id, status="extracting", message="Reading document…", progress=0, total=0)
    _warm_translation_model(job)
    try:
        path = source_path(job)
        handler = handler_for(path)
        if job["src_lang"] == "vi":
            try:
                from . import memory, vi_fix
                vi_fix.add_terms([t["vi"] for t in memory.terms_all() if t["vi"]])
            except Exception:
                pass
        if path.suffix == ".pdf":
            def prog(i, n, note=None):
                msg = f"Reading page {min(i + 1, n) if note else i} of {n}" + (f": {note}" if note else "…")
                _set(job_id, message=msg, progress=i, total=n)
            from . import ocr_vision
            ocr_vision.set_job(job_id)
            read_ai = job.get("read_ai", -1)
            segs = handler.extract(str(path), job["src_lang"],
                                   force_ocr=force_ocr or job["kind"] == "image", progress=prog,
                                   ai=None if read_ai in (None, -1) else bool(read_ai))
            ocr_vision.STOP.discard(job_id)
            if job_id in ocr_vision.ABORT:
                ocr_vision.ABORT.discard(job_id)
                return
        else:
            segs = handler.extract(str(path), job["src_lang"])
        db.execute("DELETE FROM segments WHERE job_id=?", (job_id,))
        db.executemany("INSERT INTO segments (job_id, idx, source, meta) VALUES (?,?,?,?)",
                       [(job_id, i, s["text"], json.dumps(s["meta"], ensure_ascii=False))
                        for i, s in enumerate(segs)])
        if get_job(job_id) is None:                  # deleted while it was being read
            db.execute("DELETE FROM segments WHERE job_id=?", (job_id,))
            return
        _pretranslate_tm(job_id)
        done, total = progress_counts(job_id)
        note = ""
        try:
            from .formats import pdf_fmt
            note = pdf_fmt.NOTES.pop(str(path), "")
        except Exception:
            pass
        _set(job_id, status="ready", message=f"{len(segs)} segments" + (f" · {note}" if note else ""),
             progress=done, total=total)
    except Exception as e:
        from . import ocr_vision
        if job_id in ocr_vision.ABORT:               # deleted while being read: nothing to report
            ocr_vision.ABORT.discard(job_id)
            return
        traceback.print_exc()
        logging.exception("Reading %s failed", job_id)
        _set(job_id, status="error", message=f"Could not read the document: {type(e).__name__}: {e}"
             if str(e) else f"Could not read the document ({type(e).__name__})")


def _shown_qa(issues, meta):
    """Warnings minus the ones you marked as checked ("ignore") for this segment."""
    ign = set((meta or {}).get("qa_ignore") or [])
    return [q for q in issues if q not in ign]


def _pos(seg):
    """Where a segment stands in the list. Segments keep their number (idx) for good; moving or splitting
    only changes this position, so links to the Word view, the original page and the learning stay right."""
    return seg["meta"].get("pos", float(seg["idx"]))


def segments(job_id):
    rows = db.query("SELECT * FROM segments WHERE job_id=? ORDER BY idx", (job_id,))
    for r in rows:
        r["meta"] = json.loads(r["meta"] or "{}")
        r["qa"] = _shown_qa(json.loads(r["qa"] or "[]"), r["meta"])
    rows.sort(key=_pos)
    return rows


def _pretranslate_tm(job_id):
    """Fill exact (100%) TM matches right away, before any model call."""
    s = config.load_settings()
    job = get_job(job_id)
    for seg in segments(job_id):
        if seg["status"] != "new":
            continue
        m = memory.tm_lookup(job["src_lang"], job["tgt_lang"], seg["source"], limit=1, threshold=100)
        if m and m[0]["score"] == 100 and s.get("auto_accept_100", True):
            terms = memory.terms_in(seg["source"], job["src_lang"], job["tgt_lang"])
            issues = qa.check(seg["source"], m[0]["target"], job["src_lang"], job["tgt_lang"], terms)
            db.execute("UPDATE segments SET target=?, mt=?, status='tm', score=100, qa=? WHERE job_id=? AND idx=?",
                       (m[0]["target"], m[0]["target"], json.dumps(issues, ensure_ascii=False), job_id, seg["idx"]))


def translate_segment(job, seg_source, eng, settings):
    """Memory first, then the model with everything learned so far:
    similar approved sentences, sentences sharing key terms, glossary terms and correction rules."""
    src, tgt = job["src_lang"], job["tgt_lang"]
    matches = memory.tm_lookup(src, tgt, seg_source, limit=settings["max_examples"],
                               threshold=settings["fuzzy_threshold"])
    terms = memory.terms_in(seg_source, src, tgt)
    if matches and matches[0]["score"] == 100 and settings.get("auto_accept_100", True):
        target, status, score = matches[0]["target"], "tm", 100
    else:
        context = memory.context_examples(src, tgt, seg_source, exclude=[m["source"] for m in matches])
        rules = learning.prompt_rules(tgt)
        target = eng.translate(seg_source, src, tgt, matches + context, terms, rules=rules)
        target, _applied = learning.apply_rules(target, tgt)
        status, score = "mt", (matches[0]["score"] if matches else 0)
    issues = qa.check(seg_source, target, src, tgt, terms)
    return target, status, score, issues


BATCH_CHARS = 600          # short lines sent together in one request: at most this many characters…
BATCH_MAX = 12             # …and this many lines
SHORT = 120                # a line this short (table cell, heading, list line) can go in a group


def _batchable(job, seg, settings):
    """Short, plain lines with no close match in memory: they need no examples, so several can be
    translated in one request without losing quality."""
    src = seg["source"]
    if len(src) > SHORT or "<g" in src or "\n" in src:
        return False
    m = memory.tm_lookup(job["src_lang"], job["tgt_lang"], src, limit=1, threshold=settings["fuzzy_threshold"])
    return not m


def translate_batch(job, sources, eng, settings):
    """Several short lines in one model call. Returns [(target, status, score, issues)] or None."""
    src, tgt = job["src_lang"], job["tgt_lang"]
    terms, seen = [], set()
    per = [memory.terms_in(x, src, tgt) for x in sources]
    for ts in per:
        for t in ts:
            if t["source"].lower() not in seen:
                seen.add(t["source"].lower()); terms.append(t)
    try:
        outs = eng.translate_many(sources, src, tgt, terms, rules=learning.prompt_rules(tgt))
    except engine.EngineError:
        raise
    except Exception:
        return None
    if not outs:
        return None
    res = []
    for x, out, ts in zip(sources, outs, per):
        out, _ = learning.apply_rules(out, tgt)
        res.append((out, "mt", 0, qa.check(x, out, src, tgt, ts)))
    return res


def _fmt_secs(sec):
    sec = int(round(sec))
    if sec < 60:
        return f"{sec} s"
    m, s = divmod(sec, 60)
    return f"{m} min {s:02d} s" if m < 60 else f"{m // 60} h {m % 60:02d} min"


_timing = {}               # job id -> time spent translating so far (the queue translates in turns)


def finished_message(job_id):
    """The message for a job whose translation just finished (used by the queue)."""
    tm = _timing.pop(job_id, None) or {"secs": 0, "n": 0, "calls": 0}
    return _finished_message(tm["secs"], tm["n"], tm["calls"], config.load_settings())


def _eta(spent, n, left):
    if n < 3 or left <= 0:
        return ""
    return f" · about {_fmt_secs(spent / n * left)} left"


def _finished_message(secs, n, calls, settings):
    msg = "Translation finished"
    if n:
        msg += f" in {_fmt_secs(secs)}"
    msg += ". Review and approve, then export."
    model = str(settings.get("model", ""))
    if calls >= 5 and secs / calls > 8 and re.search(r"(12|27)b", model):
        msg += (f" Tip: this took about {round(secs / calls)} s per request with {model}. "
                "translategemma:4b is about 3 times faster on a laptop (Settings → Model).")
    return msg


_active = set()            # jobs currently inside translate_job
_stopped = set()           # jobs asked to stop
_active_lock = threading.Lock()


def progress_counts(job_id):
    """(translated, total) over the segments that will be exported (deleted/merged ones not counted)."""
    rows = db.query("SELECT status FROM segments WHERE job_id=?", (job_id,))
    live = [r for r in rows if r["status"] not in ("skip", "merged")]
    return sum(1 for r in live if r["status"] != "new"), len(live)


def pending(job_id):
    return db.query("SELECT COUNT(*) n FROM segments WHERE job_id=? AND status='new'", (job_id,))[0]["n"]


def mark_for_redo(job_id):
    """Queue every machine/memory translation again; your own edits and approvals are kept."""
    db.execute("UPDATE segments SET status='new' WHERE job_id=? AND status IN ('mt','tm')", (job_id,))


def translate_job(job_id, redo=False, eng=None, limit=None):
    """Translate up to `limit` waiting segments of a job (all when None).
    Each segment is saved as soon as it is done. Returns how many segments are still waiting."""
    with _active_lock:
        if job_id in _active:
            return pending(job_id)
        _active.add(job_id)
    _stopped.discard(job_id)
    try:
        job = get_job(job_id)
        if job is None:
            return 0
        if redo:
            mark_for_redo(job_id)
        settings = config.load_settings()
        eng = eng or engine.get_engine(settings)
        todo = [s for s in segments(job_id) if s["status"] == "new"]
        units = 0                       # model requests made in this turn (`limit` counts these)
        done, total = progress_counts(job_id)
        _set(job_id, status="translating", progress=done, total=total, message=f"Translating… {done} of {total}")
        cache = {}
        t0, calls, start_done = time.time(), 0, done
        tm = _timing.setdefault(job_id, {"secs": 0.0, "n": 0, "calls": 0})
        if redo or start_done == 0:
            tm.update(secs=0.0, n=0, calls=0)
        key_of = lambda sg: memory.normalize(sg["source"]) if "<g" not in sg["source"] else sg["source"]

        def write(seg, result):
            nonlocal done
            target, status, score, issues = result
            db.execute("UPDATE segments SET target=?, mt=?, status=?, score=?, qa=? "
                       "WHERE job_id=? AND idx=? AND status='new'",
                       (target, target, status, score, json.dumps(issues, ensure_ascii=False), job_id, seg["idx"]))
            done += 1
            _set(job_id, progress=done, message=f"Translating… {done} of {total}" +
                 _eta(tm["secs"] + time.time() - t0, tm["n"] + done - start_done, total - done))

        batching = settings.get("batch_short", True) and hasattr(eng, "translate_many")
        batch_fails = 0
        i = 0
        while i < len(todo):
            if limit and units >= limit:
                break
            if job_id in _stopped:
                _set(job_id, status="ready", message="Stopped")
                return 0
            seg = todo[i]
            key = key_of(seg)
            if key in cache:
                write(seg, cache[key]); i += 1
                continue
            if not re.search(r"[^\W\d_]", memory.strip_tags(seg["source"])):
                # only numbers, dates, codes or punctuation: nothing to translate
                cache[key] = (seg["source"], "mt", 0, [])
                write(seg, cache[key]); i += 1
                continue
            if batching and _batchable(job, seg, settings):
                group, keys, size = [seg], {key}, len(seg["source"])
                j = i + 1
                while j < len(todo) and len(group) < BATCH_MAX:
                    nxt = todo[j]
                    k = key_of(nxt)
                    if k in keys or k in cache or not _batchable(job, nxt, settings) or \
                            size + len(nxt["source"]) > BATCH_CHARS:
                        break
                    group.append(nxt); keys.add(k); size += len(nxt["source"]); j += 1
                if len(group) > 1:
                    results = translate_batch(job, [g["source"] for g in group], eng, settings)
                    calls += 1
                    units += 1
                    if not results:
                        batch_fails += 1
                        if batch_fails >= 2:          # this model doesn't answer lists well: one by one
                            batching = False
                    if results:
                        for g, r in zip(group, results):
                            cache[key_of(g)] = r
                            write(g, r)
                        i += len(group)
                        continue
            result = translate_segment(job, seg["source"], eng, settings)
            calls += result[1] == "mt"
            units += 1
            cache[key] = result
            write(seg, result)
            i += 1
        tm["secs"] += time.time() - t0
        tm["n"] += done - start_done
        tm["calls"] += calls
        left = pending(job_id)
        if left == 0 and get_job(job_id):
            _set(job_id, status="done", progress=total, total=total,
                 message=_finished_message(tm["secs"], tm["n"], tm["calls"], settings))
            _timing.pop(job_id, None)
        return left
    except Exception as e:
        traceback.print_exc()
        if get_job(job_id):
            logging.exception("Reading %s failed", job_id)
        _set(job_id, status="error", message=f"Could not read the document: {type(e).__name__}: {e}"
             if str(e) else f"Could not read the document ({type(e).__name__})")
        return 0
    finally:
        with _active_lock:
            _active.discard(job_id)


def start_background(fn, *args, **kw):
    t = threading.Thread(target=fn, args=args, kwargs=kw, daemon=True)
    t.start()
    return t


def cancel(job_id):
    _stopped.add(job_id)


def save_segment(job_id, idx, target, approve=False):
    job = get_job(job_id)
    seg = db.query("SELECT * FROM segments WHERE job_id=? AND idx=?", (job_id, idx))[0]
    terms = memory.terms_in(seg["source"], job["src_lang"], job["tgt_lang"])
    issues = qa.check(seg["source"], target, job["src_lang"], job["tgt_lang"], terms)
    status = "approved" if approve else ("edited" if target != seg["target"] else seg["status"])
    db.execute("UPDATE segments SET target=?, status=?, qa=? WHERE job_id=? AND idx=?",
               (target, status, json.dumps(issues, ensure_ascii=False), job_id, idx))
    if approve and target.strip():
        memory.tm_add(job["src_lang"], job["tgt_lang"], seg["source"], target, origin="human")
    if status in ("approved", "edited") and target.strip():
        learning.record(job, seg, target)
    return {"status": status, "qa": _shown_qa(issues, json.loads(seg["meta"] or "{}"))}


def _seg(job_id, idx):
    rows = db.query("SELECT * FROM segments WHERE job_id=? AND idx=?", (job_id, idx))
    if not rows:
        raise KeyError(idx)
    r = rows[0]
    r["meta"] = json.loads(r["meta"] or "{}")
    r["qa"] = _shown_qa(json.loads(r["qa"] or "[]"), r["meta"])
    return r


def edit_source(job_id, idx, source):
    """Fix the source text (e.g. an OCR mistake). A machine translation of the old text is cleared so it
    gets translated again; a translation you edited or approved is kept and re-checked."""
    job = get_job(job_id)
    seg = _seg(job_id, idx)
    source = source.strip()
    if not source:
        return set_skip(job_id, idx, True)
    if seg["status"] in ("approved", "edited"):
        terms = memory.terms_in(source, job["src_lang"], job["tgt_lang"])
        issues = qa.check(source, seg["target"], job["src_lang"], job["tgt_lang"], terms)
        status, target = "edited", seg["target"]
    else:
        issues, status, target = [], "new", ""
    meta = seg["meta"]
    if meta.get("conf") is not None or meta.get("unsure"):
        meta["conf"], meta["unsure"], meta["ocr_checked"] = 100, [], True    # you checked it
    db.execute("UPDATE segments SET source=?, target=?, status=?, score=0, qa=?, meta=? WHERE job_id=? AND idx=?",
               (source, target, status, json.dumps(issues, ensure_ascii=False),
                json.dumps(meta, ensure_ascii=False), job_id, idx))
    return _seg(job_id, idx)


def set_skip(job_id, idx, skip=True):
    """Delete (skip) a segment: it is not translated and the original is left untouched on export.
    Restoring brings it back as it was."""
    seg = _seg(job_id, idx)
    if skip:
        meta = seg["meta"]
        meta["status_before"] = seg["status"]
        db.execute("UPDATE segments SET status='skip', meta=? WHERE job_id=? AND idx=?",
                   (json.dumps(meta, ensure_ascii=False), job_id, idx))
    else:
        meta = seg["meta"]
        before = meta.pop("status_before", "new")
        if before in ("skip", "merged"):
            before = "new"
        if before != "new" and not seg["target"].strip():
            before = "new"
        db.execute("UPDATE segments SET status=?, meta=? WHERE job_id=? AND idx=?",
                   (before, json.dumps(meta, ensure_ascii=False), job_id, idx))
    return _seg(job_id, idx)


def merge_next(job_id, idx):
    """Join this segment with the next one (for sentences OCR split in two). The next segment's place
    in the document is cleared on export."""
    order = segments(job_id)
    here = next((k for k, s in enumerate(order) if s["idx"] == idx), None)
    segs = [s for s in order[here + 1:] if s["status"] not in ("skip", "merged")] if here is not None else []
    if not segs:
        raise ValueError("There is no next segment to merge with.")
    return _merge_pair(job_id, idx, segs[0])


def merge_many(job_id, idxs):
    """Join the selected segments into the first of them (in list order), in the order they appear."""
    order = [s for s in segments(job_id) if s["idx"] in set(idxs) and s["status"] not in ("skip", "merged")]
    if len(order) < 2:
        raise ValueError("Select at least two segments to merge.")
    first = order[0]["idx"]
    gone = []
    for b in order[1:]:
        _merge_pair(job_id, first, _seg(job_id, b["idx"]))
        gone.append(b["idx"])
    return _seg(job_id, first), gone


def _merge_pair(job_id, idx, b):
    a = _seg(job_id, idx)
    joined = (a["source"].rstrip() + " " + b["source"].lstrip()).strip()
    meta = a["meta"]
    bm = b["meta"]
    if "bbox" in meta and "bbox" in bm and meta.get("page") == bm.get("page"):
        x0, y0, x1, y1 = meta["bbox"]
        u0, v0, u1, v1 = bm["bbox"]
        meta["bbox"] = [min(x0, u0), min(y0, v0), max(x1, u1), max(y1, v1)]
    meta.setdefault("merged_from", []).append(b["idx"])
    # Your own translations are joined and kept; machine translations are redone for the whole sentence.
    mine = ("approved", "edited")
    if a["status"] in mine or b["status"] in mine:
        target, status = (a["target"] + " " + b["target"]).strip(), "edited"
    else:
        target, status = "", "new"
    db.execute("UPDATE segments SET source=?, target=?, status=?, score=0, qa='[]', meta=? WHERE job_id=? AND idx=?",
               (joined, target, status, json.dumps(meta, ensure_ascii=False), job_id, idx))
    bm["status_before"] = b["status"]
    db.execute("UPDATE segments SET status='merged', meta=? WHERE job_id=? AND idx=?",
               (json.dumps(bm, ensure_ascii=False), job_id, b["idx"]))
    return _seg(job_id, idx), b["idx"]


def split_segment(job_id, idx, pos, source=None):
    """Cut a segment in two at character `pos` of its source text (or of `source`, the text being edited).
    The second part becomes a new segment right after it. On export the parts go back into the
    original's place in the document, one after the other."""
    seg = _seg(job_id, idx)
    text = seg["source"] if source is None else source
    a, b = text[:pos].strip(), text[pos:].strip()
    if not a or not b:
        raise ValueError("Put the cursor where the segment should be cut, then click Split.")
    order = segments(job_id)
    k = next(i for i, s in enumerate(order) if s["idx"] == idx)
    p0 = _pos(order[k])
    p1 = _pos(order[k + 1]) if k + 1 < len(order) else p0 + 1
    new_idx = max(s["idx"] for s in order) + 1
    meta = seg["meta"]
    meta["pos"] = p0
    mine = seg["status"] in ("approved", "edited") and seg["target"].strip()
    if mine:
        meta["before_split"] = seg["target"]           # your translation of the whole, for reference
    bm = {k2: v for k2, v in meta.items() if k2 not in ("merged_from", "status_before", "qa_ignore", "before_split",
                                                         "line_boxes", "fixed", "unsure")}
    bm["pos"] = (p0 + p1) / 2
    bm["part_of"] = meta.get("part_of", idx)
    words_b = set(b.split())
    meta["unsure"] = [w for w in meta.get("unsure", []) if w in a.split()]
    bm["unsure"] = [w for w in seg["meta"].get("unsure", []) if w in words_b]
    db.execute("UPDATE segments SET source=?, target='', status='new', score=0, qa='[]', meta=? WHERE job_id=? AND idx=?",
               (a, json.dumps(meta, ensure_ascii=False), job_id, idx))
    db.execute("INSERT INTO segments (job_id, idx, source, meta) VALUES (?,?,?,?)",
               (job_id, new_idx, b, json.dumps(bm, ensure_ascii=False)))
    if job_id not in _active:
        done, total = progress_counts(job_id)
        _set(job_id, status="ready", progress=done, total=total, message=f"{total} segments")
    return _seg(job_id, idx), _seg(job_id, new_idx)


def move_segment(job_id, idx, before=None, after=None):
    """Put a segment before (or after) another one in the list. The output for scans (Word file) and the
    order of translation follow the list; text in Word/Excel/PDF originals stays in its own place."""
    order = [s for s in segments(job_id) if s["idx"] != idx]
    ref = before if before is not None else after
    k = next((i for i, s in enumerate(order) if s["idx"] == ref), None)
    if k is None:
        raise ValueError("Unknown segment")
    if before is not None:
        lo = _pos(order[k - 1]) if k > 0 else _pos(order[k]) - 1
        hi = _pos(order[k])
    else:
        lo = _pos(order[k])
        hi = _pos(order[k + 1]) if k + 1 < len(order) else lo + 1
    seg = _seg(job_id, idx)
    seg["meta"]["pos"] = (lo + hi) / 2
    seg["meta"]["moved"] = True
    db.execute("UPDATE segments SET meta=? WHERE job_id=? AND idx=?",
               (json.dumps(seg["meta"], ensure_ascii=False), job_id, idx))
    return _seg(job_id, idx)


def store_translation(job_id, idx, target, status, score, issues):
    db.execute("UPDATE segments SET target=?, mt=?, status=?, score=?, qa=? WHERE job_id=? AND idx=?",
               (target, target, status, score, json.dumps(issues, ensure_ascii=False), job_id, idx))
    return _seg(job_id, idx)


def approve_all(job_id):
    job = get_job(job_id)
    n = 0
    for seg in segments(job_id):
        if seg["target"].strip() and seg["status"] not in ("approved", "skip", "merged"):
            db.execute("UPDATE segments SET status='approved' WHERE job_id=? AND idx=?", (job_id, seg["idx"]))
            memory.tm_add(job["src_lang"], job["tgt_lang"], seg["source"], seg["target"], origin="human")
            learning.record(job, seg, seg["target"])
            n += 1
    return n


# ------------------------------------------------------------ quality check of the whole document

def check_job(job_id):
    """Run every quality check again on all translated segments (with today's glossary and learned
    corrections) and return a report grouped by kind of problem."""
    job = get_job(job_id)
    items, cats, untranslated, ignored = [], {}, 0, 0
    for seg in db.query("SELECT * FROM segments WHERE job_id=? ORDER BY idx", (job_id,)):
        if seg["status"] in ("skip", "merged"):
            continue
        meta = json.loads(seg["meta"] or "{}")
        if seg["status"] == "new" or not (seg["target"] or "").strip():
            untranslated += 1
            continue
        terms = memory.terms_in(seg["source"], job["src_lang"], job["tgt_lang"])
        issues = qa.check(seg["source"], seg["target"], job["src_lang"], job["tgt_lang"], terms)
        db.execute("UPDATE segments SET qa=? WHERE job_id=? AND idx=?",
                   (json.dumps(issues, ensure_ascii=False), job_id, seg["idx"]))
        shown = _shown_qa(issues, meta)
        ignored += len(issues) - len(shown)
        if shown:
            items.append({"idx": seg["idx"], "issues": [{"text": q, "cat": qa.category(q)} for q in shown]})
            for q in shown:
                c = qa.category(q)
                cats[c] = cats.get(c, 0) + 1
    order = [name for _p, name in qa.CATEGORIES]
    by_cat = sorted(cats.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
    return {"segments_with_issues": len(items), "issues": sum(cats.values()), "categories": by_cat,
            "items": items, "untranslated": untranslated, "ignored": ignored}


def ignore_issue(job_id, idx, issue):
    seg = _seg(job_id, idx)
    meta = seg["meta"]
    ign = meta.setdefault("qa_ignore", [])
    if issue not in ign:
        ign.append(issue)
    db.execute("UPDATE segments SET meta=? WHERE job_id=? AND idx=?",
               (json.dumps(meta, ensure_ascii=False), job_id, idx))
    return _seg(job_id, idx)


def unignore_all(job_id):
    n = 0
    for seg in segments(job_id):
        if seg["meta"].pop("qa_ignore", None):
            n += 1
            db.execute("UPDATE segments SET meta=? WHERE job_id=? AND idx=?",
                       (json.dumps(seg["meta"], ensure_ascii=False), job_id, seg["idx"]))
    return n


def export_job(job_id):
    job = get_job(job_id)
    src = source_path(job)
    stem = Path(job["filename"]).stem
    ext = src.suffix
    out = job_dir(job_id) / "output" / f"{stem}_{job['tgt_lang'].upper()}{ext}"
    learn_from_edits(job)
    segs = _export_segments(job_id)
    outputs = [Path(p) for p in handler_for(src).rebuild(str(src), segs, str(out), job["tgt_lang"])]
    if word_edited(job_id):
        # the Word version was edited in the app: that is the Word file to deliver
        docx_out = out.with_suffix(".docx")
        word_docx(job_id, docx_out)
        outputs = [p for p in outputs if p.suffix.lower() != ".docx"] + [docx_out]
    # Keep a copy in Documents/Offline Translator/<document>/ so the result is easy to find later.
    folder = export_folder(job)
    folder.mkdir(parents=True, exist_ok=True)
    for p in outputs:
        shutil.copy(p, folder / p.name)
    return outputs


def _export_segments(job_id):
    segs, by_idx = [], {}
    allsegs = segments(job_id)
    into = {}                                   # merged segment -> the one it was joined into
    for sg in allsegs:
        by_idx[sg["idx"]] = sg
        for m in sg["meta"].get("merged_from", []):
            into[m] = sg["idx"]
    for sg in allsegs:
        if sg["status"] == "skip":
            continue                      # deleted: original text left as it is
        host_idx = sg["meta"].get("part_of")
        if host_idx is not None and sg["status"] != "merged":
            while host_idx in into and by_idx.get(host_idx, {}).get("status") == "merged":
                host_idx = into[host_idx]
            host = by_idx.get(host_idx)
            if host is not None and host["status"] != "skip":
                # a part of a split segment: its translation goes into the original's place, after the others
                host["target"] = ((host.get("target") or "").rstrip() + " " + (sg.get("target") or "").lstrip()).strip()
                continue
        if sg["status"] == "merged":
            if host_idx is not None:
                continue                  # a part merged elsewhere: nothing of its own to clear
            sg["target"] = ""
            sg["meta"]["clear"] = True    # its text now lives in the segment it was joined into
        segs.append(sg)
    return segs


# ------------------------------------------------------------ side-by-side preview (PDF and scans)
_preview_lock = threading.Lock()
PREVIEW_DPI = 110


def preview_dir(job_id):
    d = job_dir(job_id) / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def original_view(job_id):
    """The original Word/Excel/text file as a read-only page for the side pane (cached per file)."""
    from . import original_view as ov
    job = get_job(job_id)
    src = source_path(job)
    if src.suffix.lower() not in (".docx", ".xlsx", ".txt", ".md"):
        return {"kind": "none"}
    cache = preview_dir(job_id) / "original_view.json"
    segs = segments(job_id)
    stamp = [src.stat().st_mtime, len(segs), max([s["idx"] for s in segs] or [0])]
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("stamp") == stamp:
                return data
        except Exception:
            pass
    data = ov.build(src, job["src_lang"], segs)
    data["stamp"] = stamp
    cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def page_sizes(job_id):
    """[[width, height] in pt] of the original's pages, or [] when it is not a PDF/scan."""
    job = get_job(job_id)
    src = source_path(job)
    if src.suffix.lower() != ".pdf":
        return []
    import pymupdf
    with pymupdf.open(src) as d:
        return [[p.rect.width, p.rect.height] for p in d]


def build_preview(job_id):
    """The translated PDF as it would be exported now (no Word file, nothing copied to Documents)."""
    import time
    job = get_job(job_id)
    src = source_path(job)
    if src.suffix.lower() != ".pdf":
        return None
    out = preview_dir(job_id) / "translated.pdf"
    with _preview_lock:
        handler_for(src).rebuild(str(src), _export_segments(job_id), str(out), job["tgt_lang"], with_docx=False)
        for old in preview_dir(job_id).glob("tr_*.png"):
            old.unlink(missing_ok=True)
    import pymupdf
    with pymupdf.open(out) as d:
        n = len(d)
    return {"pages": n, "v": int(time.time() * 1000)}


def page_png(job_id, which, n, dpi=PREVIEW_DPI, rot=0):
    """PNG of page n of the original ('orig') or of the translation preview ('tr'), cached.
    dpi: sharper pictures when the viewer zooms in; rot: 0/90/180/270, clockwise."""
    import pymupdf
    dpi = dpi if dpi in (PREVIEW_DPI, 200) else PREVIEW_DPI
    rot = rot if rot in (0, 90, 180, 270) else 0
    job = get_job(job_id)
    pdf = source_path(job) if which == "orig" else preview_dir(job_id) / "translated.pdf"
    name = f"{which}_{n}.png" if (dpi, rot) == (PREVIEW_DPI, 0) else f"{which}_{n}_{dpi}_{rot}.png"
    png = preview_dir(job_id) / name
    if not png.exists() or png.stat().st_mtime < pdf.stat().st_mtime:
        with pymupdf.open(pdf) as d:
            if not 0 <= n < len(d):
                return None
            z = dpi / 72
            d[n].get_pixmap(matrix=pymupdf.Matrix(z, z).prerotate(rot)).save(str(png))
    return png


# ------------------------------------------------------------ the translation as an editable Word page
def _word_files(job_id):
    d = preview_dir(job_id)
    return {"base": d / "word_base.docx", "html": d / "word.html", "objects": d / "word_objects.json",
            "state": d / "word_state.json"}


def word_available(job):
    return source_path(job).suffix.lower() in (".pdf", ".docx")


def build_word(job_id):
    """The current translation as a Word file (from the segments), turned into an editable page.
    Replaces any edits made in the Word view."""
    from . import word_edit
    job = get_job(job_id)
    src = source_path(job)
    f = _word_files(job_id)
    with _preview_lock:
        if src.suffix.lower() == ".pdf":
            tmp_pdf = preview_dir(job_id) / "word_src.pdf"
            handler_for(src).rebuild(str(src), _export_segments(job_id), str(tmp_pdf), job["tgt_lang"], with_docx=True)
            tmp_pdf.with_suffix(".docx").replace(f["base"])
        elif src.suffix.lower() == ".docx":
            handler_for(src).rebuild(str(src), _export_segments(job_id), str(f["base"]), job["tgt_lang"])
        else:
            return None
        targets = {s["idx"]: s["target"] for s in segments(job_id) if s["target"] and s["status"] not in ("skip", "merged")}
        html_text, objects, page = word_edit.docx_to_html(f["base"], targets)
        f["html"].write_text(html_text, encoding="utf-8")
        f["objects"].write_text(json.dumps(objects), encoding="utf-8")
        from docx import Document
        state = {"edited": False, "page": page, "font": word_edit.base_font(Document(f["base"]))}
        f["state"].write_text(json.dumps(state), encoding="utf-8")
    return state


def get_word(job_id, rebuild=False):
    job = get_job(job_id)
    if not word_available(job):
        return {"available": False}
    f = _word_files(job_id)
    if rebuild or not f["html"].exists() or not f["state"].exists():
        build_word(job_id)
    state = json.loads(f["state"].read_text(encoding="utf-8"))
    return {"available": True, "html": f["html"].read_text(encoding="utf-8"), **state}


def save_word(job_id, html_text, updates=()):
    """Save the edited Word page. updates: [{idx, text}] - paragraphs whose wording was changed in
    the Word view; their segments (and so the memory) get the new text."""
    f = _word_files(job_id)
    if not f["state"].exists():
        build_word(job_id)
    f["html"].write_text(html_text, encoding="utf-8")
    state = json.loads(f["state"].read_text(encoding="utf-8"))
    state["edited"] = True
    f["state"].write_text(json.dumps(state), encoding="utf-8")
    changed = []
    by_idx = {s["idx"]: s for s in segments(job_id)}
    for u in updates or []:
        s = by_idx.get(int(u.get("idx", -1)))
        if s and not re.search(r"</?g\d+>", s["target"] or "") and (u.get("text") or "").strip():
            res = save_segment(job_id, s["idx"], u["text"].strip())
            changed.append({"idx": s["idx"], "target": u["text"].strip(), "status": res["status"], "qa": res["qa"]})
    return changed


def word_docx(job_id, out_path):
    """The Word page as it is now (with the user's formatting) written as a .docx file."""
    from . import word_edit
    f = _word_files(job_id)
    if not f["html"].exists():
        build_word(job_id)
    objects = json.loads(f["objects"].read_text(encoding="utf-8")) if f["objects"].exists() else []
    return word_edit.html_to_docx(f["html"].read_text(encoding="utf-8"), f["base"], objects, out_path)


def word_edited(job_id):
    f = _word_files(job_id)
    return f["state"].exists() and json.loads(f["state"].read_text(encoding="utf-8")).get("edited")


def learn_from_edits(job):
    """Your edits count even if you did not press Approve: on export they go into memory too."""
    n = 0
    for sg in segments(job["id"]):
        if sg["status"] == "edited" and sg["target"].strip():
            memory.tm_add(job["src_lang"], job["tgt_lang"], sg["source"], sg["target"], origin="human")
            learning.record(job, sg, sg["target"])
            n += 1
    return n


def export_folder(job) -> Path:
    safe = "".join(c for c in Path(job["filename"]).stem if c not in '\\/:*?"<>|').strip() or job["id"]
    return config.EXPORTS / f"{safe} ({job['src_lang'].upper()}-{job['tgt_lang'].upper()})"


def resume_interrupted():
    from . import scheduler
    return scheduler.get().resume()


def delete_job(job_id):
    from . import scheduler
    scheduler.get().stop(job_id, quiet=True)
    cancel(job_id)
    db.execute("DELETE FROM segments WHERE job_id=?", (job_id,))
    db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
    shutil.rmtree(job_dir(job_id), ignore_errors=True)
