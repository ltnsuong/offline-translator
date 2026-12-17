"""Several documents at once: fair turns, priority, stop, resume after a crash.
Run: python3 tests/test_queue.py   (uses a slow mock engine, no model needed)"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otrq_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from otranslate import config, engine, project, scheduler  # noqa: E402
import make_samples  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


SLOW = 0.15
_orig = engine.MockEngine.translate


def slow_translate(self, *a, **k):
    time.sleep(SLOW)
    return _orig(self, *a, **k)


engine.MockEngine.translate = slow_translate

S = Path(HOME) / "samples"
S.mkdir()
make_samples.make_docx(S / "a.docx")
make_samples.make_docx(S / "b.docx")
make_samples.make_xlsx(S / "c.xlsx")
st = config.load_settings()
st["model"] = "mock"
st["parallel_documents"] = 1
config.save_settings(st)

sched = scheduler.get()
sched.start()
ids = []
for name, (src, tgt) in (("a.docx", ("en", "vi")), ("b.docx", ("en", "ru")), ("c.xlsx", ("en", "vi"))):
    jid = project.create_job(S / name, name, src, tgt)
    sched.submit_read(jid)
    ids.append(jid)


def wait(cond, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.1)
    return False


# --- fair turns: every document has started before the first one finishes
seen_all_started = False
first_done_at = None
t0 = time.time()
while time.time() - t0 < 60:
    jobs = {j["id"]: j for j in project.list_jobs()}
    if all(jobs[i]["progress"] > 0 for i in ids) and not any(jobs[i]["status"] == "done" for i in ids):
        seen_all_started = True
    if any(jobs[i]["status"] == "done" for i in ids) and first_done_at is None:
        first_done_at = time.time()
    if all(jobs[i]["status"] == "done" for i in ids):
        break
    time.sleep(0.05)
check(seen_all_started, "all 3 documents were in progress at the same time (fair turns)")
check(all(project.get_job(i)["status"] == "done" for i in ids), "all 3 documents finished")
check(project.get_job(ids[2])["progress"] == project.get_job(ids[2])["total"] > 0, "progress counts reach the total")

# --- priority: a document marked 'First' finishes before the others
more = []
for k in range(3):
    jid = project.create_job(S / "a.docx", f"p{k}.docx", "en", "ru")
    sched.submit_read(jid)
    more.append(jid)
wait(lambda: all(project.get_job(i)["status"] in ("waiting", "translating") for i in more))
sched.prioritize(more[2], True)
wait(lambda: project.get_job(more[2])["status"] == "done")
others = [project.get_job(i)["status"] for i in more[:2]]
check(project.get_job(more[2])["status"] == "done" and all(s != "done" for s in others),
      f"'First' document finished before the others (others: {others})")

# --- stop: keeps finished segments, the rest stay untranslated
victim = more[0]
sched.stop(victim)
wait(lambda: project.get_job(victim)["status"] == "ready")
done_n, total_n = project.progress_counts(victim)
time.sleep(1)
check(project.get_job(victim)["status"] == "ready" and project.progress_counts(victim)[0] == done_n,
      f"stopped document stays stopped ({done_n}/{total_n} kept)")
sched.submit_translate(victim)
wait(lambda: project.get_job(victim)["status"] == "done" and project.get_job(more[1])["status"] == "done")
check(project.get_job(victim)["status"] == "done", "stopped document can be started again and finishes")


# --- Stop, then Continue right away while the current segment is still being translated
j = project.create_job(S / "b.docx", "race.docx", "en", "vi")
sched.submit_read(j)
wait(lambda: project.get_job(j)["status"] == "translating")
sched.stop(j)
sched.submit_translate(j)            # pressed immediately: must not be lost
wait(lambda: project.get_job(j)["status"] == "done", timeout=60)
check(project.get_job(j)["status"] == "done" and project.pending(j) == 0, "Continue pressed during Stop is not lost")

# --- crash in the middle of several documents, then restart
crash = ROOT / "tests" / "_crash_run.py"
crash.write_text(f'''
import sys, time
sys.path.insert(0, {str(ROOT)!r}); sys.path.insert(0, {str(ROOT / "tests")!r})
from otranslate import engine, project, scheduler
o = engine.MockEngine.translate
def slow(self, *a, **k):
    time.sleep(0.3); return o(self, *a, **k)
engine.MockEngine.translate = slow
s = scheduler.get(); s.start()
for n in range(3):
    j = project.create_job({str(S / "b.docx")!r}, f"crash{{n}}.docx", "en", "vi")
    s.submit_read(j)
time.sleep(60)
''')
p = subprocess.Popen([sys.executable, str(crash)], env=dict(os.environ))
time.sleep(4)
p.kill()
p.wait()
crash.unlink()
crashed = [j for j in project.list_jobs() if j["filename"].startswith("crash")]
states = [j["status"] for j in crashed]
partly = [project.progress_counts(j["id"])[0] for j in crashed]
print("   after crash:", states, partly)
check(len(crashed) == 3 and any(s in ("waiting", "translating", "queued", "extracting") for s in states),
      "crash left unfinished documents")
resumed = project.resume_interrupted()
check(len(resumed) >= 1, f"restart resumed {len(resumed)} document(s)")
wait(lambda: all(project.get_job(j["id"])["status"] == "done" for j in crashed), timeout=90)
check(all(project.get_job(j["id"])["status"] == "done" for j in crashed), "all crashed documents finished after restart")
check(all(project.progress_counts(j["id"])[0] >= n for j, n in zip(crashed, partly)), "work done before the crash was kept")

print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
