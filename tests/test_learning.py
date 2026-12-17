"""The program gets smarter from corrections. Run: python3 tests/test_learning.py (mock engine, no model)."""
import os
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="otrl_")
os.environ["OTRANSLATE_HOME"] = HOME
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from otranslate import config, engine, learning, memory, project  # noqa: E402
import make_samples  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and cond


S = Path(HOME) / "samples"
S.mkdir()
make_samples.make_docx(S / "r1.docx")
make_samples.make_xlsx(S / "w1.xlsx")
st = config.load_settings()
st["model"] = "mock"
config.save_settings(st)

# --- 1. translate, then correct two segments the same way
jid = project.create_job(S / "r1.docx", "r1.docx", "en", "vi")
project.extract_job(jid)
project.translate_job(jid)
segs = {s["source"]: s for s in project.segments(jid)}
rp = segs["Reservoir pressure"]
check(rp["mt"] == rp["target"] and rp["mt"].startswith("[vi]"), "machine proposal is stored with each segment")
project.save_segment(jid, rp["idx"], "[vi] Áp suất vỉa", approve=True)
gl = segs["Gas lift valve was replaced. <g1>Pressure test passed.</g1>"]
project.save_segment(jid, gl["idx"], gl["target"].replace("Pressure test passed", "Thử áp thành công"), approve=True)
same = segs["Parameter"]
project.save_segment(jid, same["idx"], same["target"], approve=True)          # accepted unchanged

c = {r["idx"]: r for r in learning.db.query("SELECT * FROM corrections WHERE job_id=?", (jid,))}
check(c[rp["idx"]]["changed"] == 1 and c[same["idx"]]["changed"] == 0, "corrections recorded (changed / unchanged)")

# --- 2. word-level changes and suggestions
ch = learning.changes("[vi] The reservoir pressure is high", "[vi] The áp suất vỉa is high")
check(("reservoir pressure", "áp suất vỉa") in ch, f"change detected: {ch}")
ch = learning.changes("Áp lực vỉa là 285 bar", "Áp suất vỉa là 285 bar")
check(ch and ch[0] == ("Áp lực vỉa", "Áp suất vỉa"), f"short change keeps context words: {ch}")
check(learning.changes("Độ sâu 3250 m", "Độ sâu 3 250 m") == [], "number-only edits are not suggested")
sugg = learning.suggestions()
check(any(g["wrong"] == "Reservoir pressure" and g["right"] == "Áp suất vỉa" for g in sugg),
      "suggestion offered for the repeated change")

# --- 3. accept as rule -> applied to new translations, in the prompt, and checked by QA
learning.add_rule("vi", "Reservoir pressure", "Áp suất vỉa")
check(not any(g["wrong"] == "Reservoir pressure" for g in learning.suggestions()), "accepted suggestion disappears")
text, applied = learning.apply_rules("[vi] Reservoir pressure 300 bar; reservoir pressure low", "vi")
check(text == "[vi] Áp suất vỉa 300 bar; áp suất vỉa low" and applied, f"rule applied with case kept: {text}")
eng = engine.MockEngine(config.load_settings())
job2 = project.create_job(S / "w1.xlsx", "w1.xlsx", "en", "vi")
project.extract_job(job2)
target, status, score, issues = project.translate_segment(project.get_job(job2), "Initial reservoir pressure is low",
                                                           eng, config.load_settings())
check("áp suất vỉa" in target.lower() and "reservoir pressure" not in target.lower(), f"new translation follows the rule: {target}")
check('write "Áp suất vỉa", not "Reservoir pressure"' in eng.prompts[-1], "rule is given to the model")
from otranslate import qa  # noqa: E402
check(any("Learned correction" in i for i in qa.check("Reservoir pressure", "Reservoir pressure", "en", "vi")),
      "QA flags the old wording")
check(learning.rules("vi")[0]["hits"] >= 2, "rule usage is counted")

# --- 4. memory: approved correction reused; examples by shared key terms
m = memory.tm_lookup("en", "vi", "Reservoir pressure")
check(m and m[0]["score"] == 100 and m[0]["target"] == "[vi] Áp suất vỉa", "approved correction reused from memory")
memory.tm_add("en", "vi", "Gas lift valve inspection on platform A", "Kiểm tra van gaslift trên giàn A")
ctx = memory.context_examples("en", "vi", "Replace the gas lift valve")
check(any("van gaslift" in e["target"] for e in ctx), "examples found by shared key terms")
target, *_ = project.translate_segment(project.get_job(job2), "Replace the gas lift valve", eng, config.load_settings())
check("Kiểm tra van gaslift" in eng.prompts[-1], "shared-term example given to the model")

# --- 5. edits without approval are learned on export
project.translate_job(job2)
segs2 = project.segments(job2)
s0 = segs2[0]
project.save_segment(job2, s0["idx"], "Giếng")                                # edited, not approved
before = memory.tm_lookup("en", "vi", s0["source"])
project.export_job(job2)
after = memory.tm_lookup("en", "vi", s0["source"])
check((not before or before[0]["target"] != "Giếng") and after and after[0]["target"] == "Giếng",
      "edited (not approved) segment saved to memory on export")

# --- 6. progress stats and training data
st = learning.stats()
check(st["reviewed"] >= 4 and 0 < st["unchanged_pct"] < 100 and st["weeks"], f"progress stats: {st['unchanged_pct']}% unchanged")
jl = learning.training_jsonl().strip().splitlines()
check(jl and '"tgt_lang": "vi"' in jl[0], f"training data export ({len(jl)} lines)")

print("ALL PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
