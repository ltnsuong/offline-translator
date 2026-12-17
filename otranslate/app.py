"""Local web interface. Listens on 127.0.0.1 only, so nothing on the network can reach it."""
import logging
import io
import tempfile
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template, request, send_file, url_for)

from . import config, db, engine, learning, memory, project, scheduler
from .formats import SUPPORTED

app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"))
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024


@app.context_processor
def _globals():
    return {"LANGS": config.LANGS, "VERSION": config.VERSION}


@app.get("/api/ping")
def ping():
    return jsonify(app="offline-translator")


def _open_in_finder(path):
    import subprocess
    import sys
    path = str(path)
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
    elif sys.platform.startswith("win"):
        import os
        os.startfile(path)  # noqa: S606 - opens a local folder in Explorer
    else:
        subprocess.Popen(["xdg-open", path])


@app.post("/api/job/<job_id>/open_folder")
def job_open_folder(job_id):
    job = project.get_job(job_id) or abort(404)
    folder = project.export_folder(job)
    if not folder.exists():
        project.export_job(job_id)
    _open_in_finder(folder)
    return jsonify(ok=True, folder=str(folder))


@app.post("/api/open_exports")
def open_exports():
    config.EXPORTS.mkdir(parents=True, exist_ok=True)
    _open_in_finder(config.EXPORTS)
    return jsonify(ok=True)


@app.route("/favicon.ico")
def favicon():
    return "", 204


@app.route("/")
def index():
    from . import ocr_vision
    try:
        vision = ocr_vision.pick_model()
    except Exception:
        vision = None
    return render_template("index.html", supported=", ".join(SUPPORTED), settings=config.load_settings(), vision=vision,
                           exports=str(config.EXPORTS), msg=request.args.get("msg", ""))


@app.post("/upload")
def upload():
    """Accepts one or many files. Each becomes its own document in the queue."""
    files = [f for f in request.files.getlist("file") if f and f.filename]
    src, tgt = request.form.get("src"), request.form.get("tgt")
    force_ocr = 1 if request.form.get("ocr") == "1" else 0
    read_ai = 1 if request.form.get("ai") == "1" else 0
    auto = 1 if request.form.get("auto") == "1" else 0
    created, errors = [], []
    sched = scheduler.get()
    sched.start()
    with tempfile.TemporaryDirectory() as tmp:
        for f in files:
            name = Path(f.filename).name
            p = Path(tmp) / name
            f.save(p)
            try:
                job_id = project.create_job(p, name, src, tgt)
            except ValueError as e:
                errors.append(f"{name}: {e}")
                continue
            db.execute("UPDATE jobs SET auto_translate=?, force_ocr=?, read_ai=? WHERE id=?",
                       (auto, force_ocr, read_ai, job_id))
            sched.submit_read(job_id)
            created.append(job_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(created=created, errors=errors)
    if len(created) == 1 and not errors:
        return redirect(url_for("job_page", job_id=created[0]))
    return redirect(url_for("index", msg="; ".join(errors) if errors else ""))


@app.get("/api/jobs")
def api_jobs():
    pos = scheduler.get().positions()
    out = []
    for j in project.list_jobs():
        stage, n = pos.get(j["id"], (None, None))
        j["queue_stage"], j["queue_pos"] = stage, n
        out.append(j)
    return jsonify(out)


@app.post("/api/job/<job_id>/priority")
def job_priority(job_id):
    on = bool((request.json or {}).get("on", True))
    scheduler.get().prioritize(job_id, on)
    return jsonify(ok=True)


@app.post("/api/job/<job_id>/read")
def job_read(job_id):
    ai = (request.get_json(silent=True) or {}).get("ai")
    if ai is not None:
        db.execute("UPDATE jobs SET read_ai=? WHERE id=?", (1 if ai else 0, job_id))
    scheduler.get().submit_read(job_id)
    return jsonify(ok=True)


@app.post("/api/job/<job_id>/skip_ai")
def job_skip_ai(job_id):
    scheduler.get().skip_ai(job_id)
    return jsonify(ok=True)


@app.post("/api/export_all")
def export_all():
    """Export every finished document (as it is now) to Documents/Offline Translator."""
    done, failed = [], []
    for j in project.list_jobs():
        if j["status"] == "done":
            try:
                project.export_job(j["id"])
                done.append(j["filename"])
            except Exception as e:
                failed.append(f"{j['filename']}: {e}")
    return jsonify(exported=done, failed=failed, folder=str(config.EXPORTS))


@app.route("/job/<job_id>")
def job_page(job_id):
    job = project.get_job(job_id) or abort(404)
    return render_template("job.html", job=job, segs=project.segments(job_id))


@app.get("/api/job/<job_id>")
def job_status(job_id):
    job = project.get_job(job_id) or abort(404)
    job["pending"] = project.pending(job_id)
    stage, pos = scheduler.get().positions().get(job_id, (None, None))
    job["queue_stage"], job["queue_pos"] = stage, pos
    return jsonify(job)


@app.get("/api/job/<job_id>/segments")
def job_segments(job_id):
    return jsonify(project.segments(job_id))


@app.post("/api/job/<job_id>/translate")
def job_translate(job_id):
    redo = request.json.get("redo", False) if request.is_json else False
    sched = scheduler.get()
    sched.start()
    sched.submit_translate(job_id, redo=redo)
    return jsonify(ok=True)


@app.post("/api/job/<job_id>/cancel")
def job_cancel(job_id):
    scheduler.get().stop(job_id)
    return jsonify(ok=True)


@app.post("/api/job/<job_id>/seg/<int:idx>")
def seg_save(job_id, idx):
    d = request.json
    return jsonify(project.save_segment(job_id, idx, d.get("target", ""), approve=bool(d.get("approve"))))


@app.post("/api/job/<job_id>/seg/<int:idx>/source")
def seg_source(job_id, idx):
    return jsonify(project.edit_source(job_id, idx, (request.json or {}).get("source", "")))


@app.post("/api/job/<job_id>/seg/<int:idx>/skip")
def seg_skip(job_id, idx):
    return jsonify(project.set_skip(job_id, idx, bool((request.json or {}).get("skip", True))))


@app.post("/api/job/<job_id>/seg/<int:idx>/merge")
def seg_merge(job_id, idx):
    try:
        seg, gone = project.merge_next(job_id, idx)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(seg=seg, merged=gone)


@app.post("/api/job/<job_id>/seg/<int:idx>/split")
def seg_split(job_id, idx):
    d = request.json or {}
    try:
        a, b = project.split_segment(job_id, idx, int(d.get("pos", 0)), d.get("source"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(a=a, b=b)


@app.post("/api/job/<job_id>/seg/<int:idx>/move")
def seg_move(job_id, idx):
    d = request.json or {}
    try:
        return jsonify(project.move_segment(job_id, idx, before=d.get("before"), after=d.get("after")))
    except ValueError as e:
        return jsonify(error=str(e)), 400


@app.post("/api/job/<job_id>/merge_selected")
def seg_merge_selected(job_id):
    try:
        seg, gone = project.merge_many(job_id, [int(i) for i in (request.json or {}).get("idxs", [])])
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(seg=seg, merged=gone)


@app.post("/api/job/<job_id>/bulk")
def seg_bulk(job_id):
    d = request.json or {}
    skip = d.get("action") == "skip"
    for idx in d.get("idxs", []):
        project.set_skip(job_id, int(idx), skip)
    return jsonify(ok=True)


@app.post("/api/job/<job_id>/seg/<int:idx>/retranslate")
def seg_retranslate(job_id, idx):
    job = project.get_job(job_id) or abort(404)
    seg = [s for s in project.segments(job_id) if s["idx"] == idx][0]
    s = config.load_settings()
    try:
        target, status, score, issues = project.translate_segment(job, seg["source"], engine.get_engine(s), s)
    except engine.EngineError as e:
        return jsonify(error=str(e)), 500
    return jsonify(project.store_translation(job_id, idx, target, status, score, issues))


@app.get("/api/job/<job_id>/matches/<int:idx>")
def seg_matches(job_id, idx):
    job = project.get_job(job_id) or abort(404)
    seg = [s for s in project.segments(job_id) if s["idx"] == idx][0]
    return jsonify(
        tm=memory.tm_lookup(job["src_lang"], job["tgt_lang"], seg["source"], limit=5, threshold=50),
        terms=memory.terms_in(seg["source"], job["src_lang"], job["tgt_lang"]))


@app.route("/api/job/<job_id>/check", methods=["GET", "POST"])
def job_check(job_id):
    project.get_job(job_id) or abort(404)
    return jsonify(project.check_job(job_id))


@app.post("/api/job/<job_id>/seg/<int:idx>/ignore")
def seg_ignore(job_id, idx):
    return jsonify(project.ignore_issue(job_id, idx, (request.json or {}).get("issue", "")))


@app.post("/api/job/<job_id>/unignore_all")
def job_unignore_all(job_id):
    return jsonify(n=project.unignore_all(job_id))


@app.post("/api/job/<job_id>/approve_all")
def job_approve_all(job_id):
    return jsonify(n=project.approve_all(job_id))


@app.get("/job/<job_id>/export")
def job_export(job_id):
    job = project.get_job(job_id) or abort(404)
    try:
        outs = project.export_job(job_id)
    except Exception as e:
        return render_template("job.html", job=job, segs=project.segments(job_id), error=f"Export failed: {e}")
    which = int(request.args.get("n", 0))
    return send_file(outs[min(which, len(outs) - 1)], as_attachment=True)


@app.get("/job/<job_id>/outputs")
def job_outputs(job_id):
    job = project.get_job(job_id) or abort(404)
    try:
        outs = project.export_job(job_id)
    except Exception as e:
        return jsonify(error=str(e)), 500
    return jsonify(folder=str(project.export_folder(job)),
                   files=[{"name": o.name, "url": url_for("job_export", job_id=job_id, n=i)} for i, o in enumerate(outs)])


@app.get("/api/job/<job_id>/pages")
def job_pages(job_id):
    project.get_job(job_id) or abort(404)
    return jsonify(original=project.page_sizes(job_id))


@app.get("/api/job/<job_id>/original_view")
def job_original_view(job_id):
    project.get_job(job_id) or abort(404)
    try:
        return jsonify(project.original_view(job_id))
    except Exception as e:
        logging.exception("original view failed")
        return jsonify(kind="error", error=str(e)), 500


@app.post("/api/job/<job_id>/preview")
def job_preview(job_id):
    project.get_job(job_id) or abort(404)
    try:
        info = project.build_preview(job_id)
    except Exception as e:
        logging.exception("preview failed")
        return jsonify(error=str(e)), 500
    return jsonify(info or {"pages": 0})


@app.get("/api/job/<job_id>/word")
def job_word(job_id):
    project.get_job(job_id) or abort(404)
    try:
        return jsonify(project.get_word(job_id, rebuild=request.args.get("rebuild") == "1"))
    except Exception as e:
        logging.exception("Word view failed")
        return jsonify(available=True, error=str(e)), 500


@app.post("/api/job/<job_id>/word")
def job_word_save(job_id):
    project.get_job(job_id) or abort(404)
    d = request.get_json(silent=True) or {}
    return jsonify(changed=project.save_word(job_id, d.get("html", ""), d.get("updates", [])))


@app.get("/job/<job_id>/word.docx")
def job_word_docx(job_id):
    job = project.get_job(job_id) or abort(404)
    out = project.preview_dir(job_id) / f"{Path(job['filename']).stem}_{job['tgt_lang'].upper()}.docx"
    project.word_docx(job_id, out)
    return send_file(out, as_attachment=True, download_name=out.name)


@app.get("/job/<job_id>/page/<which>/<int:n>.png")
def job_page_png(job_id, which, n):
    project.get_job(job_id) or abort(404)
    if which not in ("orig", "tr"):
        abort(404)
    png = project.page_png(job_id, which, n, dpi=request.args.get("dpi", type=int) or project.PREVIEW_DPI,
                           rot=request.args.get("rot", type=int) or 0)
    if png is None:
        abort(404)
    return send_file(png, max_age=0)


# ------------------------------------------------------------------ align original + translation
@app.route("/align", methods=["GET", "POST"])
def align_page():
    from . import align
    from .formats import SUPPORTED
    if request.method == "POST":
        fs, ft = request.files.get("src_file"), request.files.get("tgt_file")
        sl, tl = request.form.get("src"), request.form.get("tgt")
        err = None
        if not (fs and fs.filename and ft and ft.filename):
            err = "Choose both files: the original and its translation."
        elif sl == tl or sl not in config.LANGS or tl not in config.LANGS:
            err = "Choose two different languages."
        elif any(Path(f.filename).suffix.lower() not in SUPPORTED for f in (fs, ft)):
            err = "These file types can be aligned: " + ", ".join(SUPPORTED)
        if err:
            return render_template("align.html", items=align.list_all(), error=err, supported=", ".join(SUPPORTED))
        with tempfile.TemporaryDirectory() as tmp:
            ps, pt = Path(tmp) / ("s_" + Path(fs.filename).name), Path(tmp) / ("t_" + Path(ft.filename).name)
            fs.save(ps)
            ft.save(pt)
            aid = align.create(ps, Path(fs.filename).name, pt, Path(ft.filename).name, sl, tl)
        return redirect(url_for("align_view", aid=aid))
    return render_template("align.html", items=align.list_all(), supported=", ".join(SUPPORTED))


@app.get("/align/<aid>")
def align_view(aid):
    from . import align
    data = align.load(aid) or abort(404)
    return render_template("align_view.html", a=data)


@app.get("/api/align/<aid>")
def align_get(aid):
    from . import align
    return jsonify(align.load(aid) or abort(404))


@app.post("/api/align/<aid>/pairs")
def align_pairs(aid):
    from . import align
    data = align.update_pairs(aid, (request.get_json(silent=True) or {}).get("pairs", [])) or abort(404)
    return jsonify(ok=True, n=len(data["pairs"]))


@app.post("/api/align/<aid>/score")
def align_score(aid):
    from . import align
    return jsonify(conf=align.score((request.get_json(silent=True) or {}).get("pairs", [])))


@app.post("/api/align/<aid>/save")
def align_save(aid):
    from . import align
    align.load(aid) or abort(404)
    return jsonify(added=align.add_to_memory(aid))


@app.post("/align/<aid>/delete")
def align_delete(aid):
    from . import align
    align.delete(aid)
    return redirect(url_for("align_page"))


@app.get("/job/<job_id>/original")
def job_original(job_id):
    job = project.get_job(job_id) or abort(404)
    return send_file(project.source_path(job))


@app.post("/job/<job_id>/delete")
def job_delete(job_id):
    from . import ocr_vision
    sched = scheduler.get()
    if sched.busy.get(job_id) == "read":        # stop reading it now, so the next document can start
        ocr_vision.ABORT.add(job_id)
    sched.stop(job_id, quiet=True)
    project.delete_job(job_id)
    return redirect(url_for("index"))


# ---------------------------------------------------------------- memory

@app.route("/memory")
def memory_page():
    q = request.args.get("q", "")
    return render_template("memory.html", stats=memory.tm_stats(), q=q,
                           tm=memory.tm_search(q) if q else [], terms=memory.terms_all(request.args.get("tq", "")),
                           tq=request.args.get("tq", ""), msg=request.args.get("msg", ""))


@app.post("/memory/import")
def memory_import():
    f = request.files.get("file")
    if not f or not f.filename:
        return redirect(url_for("memory_page"))
    data, name = f.read(), f.filename.lower()
    try:
        if name.endswith(".tmx"):
            msg = f"Imported {memory.import_tmx(data)} translation units"
        elif name.endswith(".tbx"):
            msg = f"Imported {memory.import_tbx(data)} terms"
        elif name.endswith(".csv") or name.endswith(".tsv") or name.endswith(".txt"):
            msg = f"Imported {memory.import_terms_csv(data)} terms"
        elif name.endswith(".xlsx"):
            msg = f"Imported {memory.import_terms_xlsx(data)} terms"
        else:
            msg = "Use .tmx (memory), .tbx, .csv or .xlsx (glossary)"
    except Exception as e:
        msg = f"Import failed: {e}"
    return redirect(url_for("memory_page", msg=msg))


@app.get("/memory/export.tmx")
def memory_export_tmx():
    return send_file(io.BytesIO(memory.export_tmx().encode("utf-8")), as_attachment=True,
                     download_name="translation_memory.tmx", mimetype="application/xml")


@app.get("/memory/glossary.csv")
def memory_export_terms():
    return send_file(io.BytesIO(memory.export_terms_csv().encode("utf-8-sig")), as_attachment=True,
                     download_name="glossary.csv", mimetype="text/csv")


@app.post("/memory/term")
def memory_term_add():
    f = request.form
    memory.term_add(f.get("vi"), f.get("en"), f.get("ru"), f.get("note", ""), f.get("forbidden", ""))
    return redirect(url_for("memory_page"))


@app.post("/memory/term/<int:term_id>/delete")
def memory_term_delete(term_id):
    memory.term_delete(term_id)
    return redirect(url_for("memory_page"))


@app.post("/memory/tm/<int:entry_id>/delete")
def memory_tm_delete(entry_id):
    memory.tm_delete(entry_id)
    return redirect(url_for("memory_page", q=request.args.get("q", "")))


# ---------------------------------------------------------------- learning

@app.route("/learning")
def learning_page():
    return render_template("learning.html", st=learning.stats(), sugg=learning.suggestions(),
                           rules=learning.rules(), big=learning.corrections_by_rule_example(),
                           msg=request.args.get("msg", ""))


@app.post("/learning/rule")
def learning_rule_add():
    f = request.form
    ok = learning.add_rule(f.get("tgt_lang"), f.get("wrong"), f.get("right"))
    return redirect(url_for("learning_page", msg="Rule saved: new translations will use it." if ok else "Nothing to save."))


@app.post("/learning/rule/<int:rule_id>")
def learning_rule_change(rule_id):
    action = request.form.get("action")
    learning.set_rule(rule_id, enabled=(action == "enable"), delete=(action == "delete"))
    return redirect(url_for("learning_page"))


@app.post("/learning/dismiss")
def learning_dismiss():
    f = request.form
    learning.dismiss(f.get("tgt_lang"), f.get("wrong"), f.get("right"))
    return redirect(url_for("learning_page"))


@app.post("/learning/glossary")
def learning_glossary():
    """Turn a suggestion into a glossary entry: source term -> the corrected wording; the old one is 'never use'."""
    f = request.form
    src_lang, tgt_lang = f.get("src_lang"), f.get("tgt_lang")
    if src_lang not in config.LANGS or tgt_lang not in config.LANGS or src_lang == tgt_lang:
        return redirect(url_for("learning_page", msg="Choose the source language of the term."))
    vals = {"vi": "", "en": "", "ru": ""}
    vals[src_lang] = f.get("source_term", "").strip()
    vals[tgt_lang] = f.get("right", "").strip()
    ok = vals[src_lang] and memory.term_add(vals["vi"], vals["en"], vals["ru"], note="learned from corrections",
                                             forbidden=f.get("wrong", "").strip())
    if ok:
        learning.add_rule(tgt_lang, f.get("wrong"), f.get("right"))
    return redirect(url_for("learning_page", msg="Added to the glossary." if ok else "Type the source-language term first."))


@app.get("/learning/training.jsonl")
def learning_training():
    return send_file(io.BytesIO(learning.training_jsonl().encode("utf-8")), as_attachment=True,
                     download_name="training_data.jsonl", mimetype="application/jsonl")


# ---------------------------------------------------------------- settings

@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    s = config.load_settings()
    msg = ""
    if request.method == "POST":
        f = request.form
        s["model"] = f.get("model", s["model"]).strip()
        url = f.get("ollama_url", s["ollama_url"]).strip()
        try:
            engine._check_local(url)
            s["ollama_url"] = url
        except engine.EngineError as e:
            msg = str(e)
        s["domain"] = f.get("domain", s["domain"]).strip()
        s["fuzzy_threshold"] = int(f.get("fuzzy_threshold", s["fuzzy_threshold"]))
        if f.get("parallel_documents", "").isdigit():
            s["parallel_documents"] = max(1, min(scheduler.MAX_WORKERS, int(f.get("parallel_documents"))))
            scheduler.get().resize(s["parallel_documents"])
        if f.get("ocr_engine") in ("auto", "vision", "tesseract"):
            s["ocr_engine"] = f.get("ocr_engine")
        if "vision_model" in f:
            s["vision_model"] = f.get("vision_model", "")
        if f.get("vision_scope") in ("auto", "doubtful", "all"):
            s["vision_scope"] = f.get("vision_scope")
        s["auto_accept_100"] = f.get("auto_accept_100") == "1"
        s["fix_accents"] = f.get("fix_accents") == "1"
        s["batch_short"] = f.get("batch_short") == "1"
        s["warm_up"] = f.get("warm_up") == "1"
        for l in config.LANGS:
            s["style_rules"][l] = f.get(f"style_{l}", "").strip()
        config.save_settings(s)
        msg = msg or "Saved"
    models, model_error = [], ""
    try:
        models = engine.OllamaEngine(s).models()
    except Exception as e:
        model_error = str(e)
    from . import ocr, ocr_vision
    ocr_vision.forget_models()
    try:
        vmodels, vpick = ocr_vision.installed_vision_models(), ocr_vision.pick_model()
    except Exception:
        vmodels, vpick = [], None
    engines = {"tesseract": ocr.available(),
               "tess_quality": ocr.model_quality(), "vision_models": vmodels, "vision_pick": vpick}
    return render_template("settings.html", s=s, msg=msg, models=models, model_error=model_error, engines=engines)


@app.post("/api/test_model")
def test_model():
    d = request.json or {}
    s = config.load_settings()
    try:
        out = engine.get_engine(s).translate(d.get("text", ""), d.get("src", "en"), d.get("tgt", "vi"))
        return jsonify(out=out)
    except Exception as e:
        return jsonify(error=str(e)), 500


def main():
    import argparse
    import webbrowser
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    config.ensure_dirs()
    project.resume_interrupted()
    if not a.no_browser:
        import threading
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{a.port}")).start()
    print(f"Offline Translator running at http://127.0.0.1:{a.port}  (Ctrl+C to stop)")
    app.run(host="127.0.0.1", port=a.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
