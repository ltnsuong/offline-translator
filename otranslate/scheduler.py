"""Work queue so many documents can be added and processed at the same time.

Two stages, each with its own workers:
  reading      - opening the file / OCR of scans (1 worker: OCR is memory-hungry)
  translating  - N workers (Settings: "documents translated at the same time")

Fair turns: a translation worker takes a document from the queue, translates a few segments
(CHUNK), then puts it at the back of the queue. So every document moves forward, and a short
file is not stuck behind a long one. "Translate first" keeps one document at the front until it
is done. Everything is saved per segment, so the queue is rebuilt from the database after a restart."""
import logging
import threading
from collections import deque

from . import config, db, project

CHUNK = 5
MAX_WORKERS = 4

_instance = None
_instance_lock = threading.Lock()


def get():
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = Scheduler()
        return _instance


def _wants_ai(job):
    if not job:
        return False
    r = job.get("read_ai", -1)
    if r in (None, -1):
        return config.load_settings().get("ocr_engine") == "vision"
    return bool(r)


class Scheduler:
    def __init__(self):
        self.cv = threading.Condition()
        self.read_q = deque()          # normal reading: seconds per page
        self.ai_q = deque()            # AI reading: minutes per page, so it has its own lane
        self.trans_q = deque()
        self.busy = {}                 # job_id -> "read" | "translate"
        self.restart = set()           # "continue" pressed while the job was still finishing a segment
        self.n_trans = 1
        self.trans_threads = 0
        self.reader_started = False

    # ------------------------------------------------------------ workers
    def start(self):
        with self.cv:
            if not self.reader_started:
                self.reader_started = True
                threading.Thread(target=self._reader, args=("fast",), daemon=True, name="reader").start()
                threading.Thread(target=self._reader, args=("ai",), daemon=True, name="ai-reader").start()
        self.resize(config.load_settings().get("parallel_documents", 1))

    def resize(self, n):
        n = max(1, min(MAX_WORKERS, int(n or 1)))
        with self.cv:
            self.n_trans = n
            while self.trans_threads < n:
                i = self.trans_threads
                self.trans_threads += 1
                threading.Thread(target=self._translator, args=(i,), daemon=True, name=f"translator-{i}").start()
            self.cv.notify_all()

    def _reader(self, lane="fast"):
        while True:
            with self.cv:
                q = self.ai_q if lane == "ai" else self.read_q
                while not q:
                    self.cv.wait()
                job_id = q.popleft()
                self.busy[job_id] = "read"
            try:
                job = project.get_job(job_id)
                if job:
                    project.extract_job(job_id, force_ocr=bool(job.get("force_ocr")))
            except Exception:
                logging.exception("reading %s failed", job_id)
            finally:
                with self.cv:
                    self.busy.pop(job_id, None)
                    self.cv.notify_all()
            job = project.get_job(job_id)
            if job and job["status"] == "ready" and job.get("auto_translate", 1):
                self.submit_translate(job_id)

    def _translator(self, i):
        while True:
            with self.cv:
                while not (i < self.n_trans and self.trans_q):
                    self.cv.wait()
                job_id = self.trans_q.popleft()
                self.busy[job_id] = "translate"
            remaining = 0
            try:
                remaining = project.translate_job(job_id, limit=CHUNK)
            except Exception:
                logging.exception("translating %s failed", job_id)
            with self.cv:
                self.busy.pop(job_id, None)
                job = project.get_job(job_id)
                if job_id in self.restart:
                    self.restart.discard(job_id)
                    if job and project.pending(job_id) > 0:
                        project._set(job_id, status="waiting", message="Continuing…")
                        self.trans_q.append(job_id)
                    elif job:
                        done, total = project.progress_counts(job_id)
                        project._set(job_id, status="done", progress=done, total=total,
                                     message=project.finished_message(job_id))
                    self.cv.notify_all()
                    continue
                if remaining > 0 and job and job["status"] == "translating":
                    done, total = project.progress_counts(job_id)
                    project._set(job_id, status="waiting", message=f"Waiting for its next turn · {done} of {total} done")
                    if job.get("priority"):
                        self.trans_q.appendleft(job_id)     # "Translate first": keep going
                    else:
                        self.trans_q.append(job_id)         # fair turn: back of the line
                self.cv.notify_all()

    # ------------------------------------------------------------ actions
    def submit_read(self, job_id):
        with self.cv:
            if job_id in self.read_q or job_id in self.ai_q or self.busy.get(job_id) == "read":
                return
            ai = _wants_ai(project.get_job(job_id))
            project._set(job_id, status="queued",
                         message="Waiting to be read with AI" if ai else "Waiting to be read")
            (self.ai_q if ai else self.read_q).append(job_id)
            self.cv.notify_all()

    def skip_ai(self, job_id):
        """Stop AI reading of this document: the rest is read the normal way."""
        from . import ocr_vision
        ocr_vision.STOP.add(job_id)
        with self.cv:
            if job_id in self.ai_q:                 # not started yet: move it to the normal lane
                self.ai_q.remove(job_id)
                db.execute("UPDATE jobs SET read_ai=0 WHERE id=?", (job_id,))
                ocr_vision.STOP.discard(job_id)
                self.read_q.append(job_id)
                project._set(job_id, message="Waiting to be read")
                self.cv.notify_all()

    def submit_translate(self, job_id, redo=False):
        if redo:
            project.mark_for_redo(job_id)
        with self.cv:
            if job_id in self.trans_q:
                return
            if self.busy.get(job_id) == "translate":
                self.restart.add(job_id)        # queued again as soon as the current segment is done
                project._set(job_id, status="waiting", message="Continuing…")
                return
            if project.pending(job_id) == 0:
                done, total = project.progress_counts(job_id)
                project._set(job_id, status="done", progress=done, total=total,
                             message="Translation finished. Review and approve, then export.")
                return
            done, total = project.progress_counts(job_id)
            project._set(job_id, status="waiting", progress=done, total=total, message="Waiting for translation")
            job = project.get_job(job_id)
            if job and job.get("priority"):
                self.trans_q.appendleft(job_id)
            else:
                self.trans_q.append(job_id)
            self.cv.notify_all()

    def prioritize(self, job_id, on=True):
        db.execute("UPDATE jobs SET priority=? WHERE id=?", (1 if on else 0, job_id))
        with self.cv:
            for q in (self.read_q, self.ai_q, self.trans_q):
                if job_id in q:
                    q.remove(job_id)
                    if on:
                        q.appendleft(job_id)
                    else:
                        q.append(job_id)
            self.cv.notify_all()

    def stop(self, job_id, quiet=False):
        """Stop translating a document (finished segments are kept). Reading cannot be interrupted."""
        with self.cv:
            was_queued = job_id in self.trans_q
            if was_queued:
                self.trans_q.remove(job_id)
            if job_id in self.read_q or job_id in self.ai_q:
                for q in (self.read_q, self.ai_q):
                    if job_id in q:
                        q.remove(job_id)
                if not quiet:
                    project._set(job_id, status="new", message="Not read yet: press Read")
            running = self.busy.get(job_id) == "translate"
            self.restart.discard(job_id)
        project.cancel(job_id)
        if running and not quiet:
            project._set(job_id, message="Stopping after the current segment…")
        if was_queued and not running and not quiet:
            done, total = project.progress_counts(job_id)
            project._set(job_id, status="ready", progress=done, total=total, message="Stopped")

    def positions(self):
        """job_id -> (stage, position in queue starting at 1) for waiting jobs."""
        with self.cv:
            out = {j: ("read", i + 1) for i, j in enumerate(self.read_q)}
            out.update({j: ("read", i + 1) for i, j in enumerate(self.ai_q)})
            out.update({j: ("translate", i + 1) for i, j in enumerate(self.trans_q)})
            for j, stage in self.busy.items():
                out[j] = (stage, 0)
            return out

    def resume(self):
        """After a restart: put every unfinished job back in the queue, oldest first."""
        self.start()
        resumed = []
        for job in sorted(project.list_jobs(), key=lambda j: j["created"]):
            if job["status"] in ("queued", "extracting"):
                self.submit_read(job["id"])
                resumed.append(job["id"])
            elif job["status"] in ("waiting", "translating"):
                project._set(job["id"], message="Resuming after restart…")
                self.submit_translate(job["id"])
                resumed.append(job["id"])
        return resumed
