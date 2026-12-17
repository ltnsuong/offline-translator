"""How the program gets smarter from your corrections.

1. Every segment you edit or approve is recorded together with what the model (or memory) had
   proposed. That gives a history of "machine said X, you wrote Y".
2. The differences are compared word by word. Changes that repeat (e.g. the model writes
   "áp lực vỉa" and you always change it to "áp suất vỉa") are offered as suggestions.
3. A suggestion you accept becomes a correction rule. Rules are
   - told to the model as preferred wording,
   - applied automatically to new machine translations,
   - checked by QA, so the old wording is flagged if it appears.
4. The history also measures progress: how often you accept the machine translation unchanged,
   week by week. That number should go up as the memory, glossary and rules grow."""
import difflib
import json
import re
from collections import Counter

from rapidfuzz import fuzz

from . import db, memory

TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
MAX_SPAN = 4           # words on each side of a suggested change


def _clean(text):
    return re.sub(r"\s+", " ", memory.strip_tags(text or "")).strip()


# ------------------------------------------------------------ recording

def record(job, seg, final):
    """Remember what the machine proposed and what the translator kept."""
    mt = _clean(seg.get("mt") or "")
    final_c = _clean(final)
    if not mt or not final_c:
        return
    changed = 1 if memory.normalize(mt) != memory.normalize(final_c) else 0
    sim = fuzz.ratio(memory.normalize(mt), memory.normalize(final_c))
    db.execute(
        "INSERT INTO corrections (job_id, idx, src_lang, tgt_lang, source, mt, final, changed, similarity) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id, idx) DO UPDATE SET final=excluded.final, "
        "changed=excluded.changed, similarity=excluded.similarity, updated=datetime('now')",
        (job["id"], seg["idx"], job["src_lang"], job["tgt_lang"], _clean(seg["source"]), mt, final_c, changed, sim))


# ------------------------------------------------------------ finding repeated changes

def _tokens(text):
    return [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(text)]


def changes(mt, final):
    """Word-level replacements between machine text and the corrected text: [(wrong, right), ...].
    One unchanged word of context is kept on each side of very short changes, so a rule says
    'áp lực vỉa -> áp suất vỉa' rather than the risky 'lực -> suất'."""
    a, b = _tokens(mt), _tokens(final)
    al, bl = [t[0].lower() for t in a], [t[0].lower() for t in b]
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl, autojunk=False).get_opcodes():
        if op != "replace" or i2 - i1 > MAX_SPAN or j2 - j1 > MAX_SPAN:
            continue
        if not any(re.search(r"[^\W\d_]", t) for t, _, _ in a[i1:i2] + b[j1:j2]):
            continue                                    # only numbers/punctuation changed
        short = (i2 - i1 == 1 and len(a[i1][0]) < 6) or (j2 - j1 == 1 and len(b[j1][0]) < 6)
        if short:                                           # add a neighbouring word, never punctuation
            if i1 > 0 and j1 > 0 and al[i1 - 1] == bl[j1 - 1] and re.match(r"\w", al[i1 - 1]):
                i1, j1 = i1 - 1, j1 - 1
            if i2 < len(a) and j2 < len(b) and al[i2] == bl[j2] and re.match(r"\w", al[i2]):
                i2, j2 = i2 + 1, j2 + 1
        # never start or end a rule on punctuation
        while i1 < i2 - 1 and j1 < j2 - 1 and not re.match(r"\w", a[i1][0]) and a[i1][0] == b[j1][0]:
            i1, j1 = i1 + 1, j1 + 1
        while i2 - 1 > i1 and j2 - 1 > j1 and not re.match(r"\w", a[i2 - 1][0]) and a[i2 - 1][0] == b[j2 - 1][0]:
            i2, j2 = i2 - 1, j2 - 1
        wrong = mt[a[i1][1]:a[i2 - 1][2]]
        right = final[b[j1][1]:b[j2 - 1][2]]
        if wrong.lower() != right.lower():
            out.append((wrong, right))
    return out


def suggestions(limit=60):
    """Changes you made, grouped and counted, minus those already turned into rules or dismissed."""
    known = {(r["tgt_lang"], r["wrong"].lower()) for r in db.query("SELECT tgt_lang, wrong FROM rules")}
    dismissed = {(r["tgt_lang"], r["wrong"].lower(), r["right"].lower())
                 for r in db.query("SELECT * FROM dismissed")}
    count, example, spelled = Counter(), {}, {}
    for c in db.query("SELECT * FROM corrections WHERE changed=1 ORDER BY updated DESC"):
        for wrong, right in changes(c["mt"], c["final"]):
            key = (c["tgt_lang"], wrong.lower(), right.lower())
            if (key[0], key[1]) in known or key in dismissed:
                continue
            count[key] += 1
            spelled.setdefault(key, (wrong, right))
            example.setdefault(key, c)
    out = []
    for key, n in count.most_common(limit):
        ex = example[key]
        out.append({"tgt_lang": key[0], "wrong": spelled[key][0], "right": spelled[key][1], "count": n,
                    "source": ex["source"], "mt": ex["mt"], "final": ex["final"]})
    return out


def dismiss(tgt_lang, wrong, right):
    db.execute("INSERT OR IGNORE INTO dismissed (tgt_lang, wrong, right) VALUES (?,?,?)",
               (tgt_lang, wrong.lower(), right.lower()))


# ------------------------------------------------------------ rules

def add_rule(tgt_lang, wrong, right):
    wrong, right = (wrong or "").strip(), (right or "").strip()
    if not wrong or wrong.lower() == right.lower():
        return False
    db.execute("INSERT INTO rules (tgt_lang, wrong, right) VALUES (?,?,?) "
               "ON CONFLICT(tgt_lang, wrong) DO UPDATE SET right=excluded.right, enabled=1",
               (tgt_lang, wrong, right))
    return True


def rules(tgt_lang=None, enabled_only=False):
    sql, args = "SELECT * FROM rules WHERE 1=1", []
    if tgt_lang:
        sql += " AND tgt_lang=?"
        args.append(tgt_lang)
    if enabled_only:
        sql += " AND enabled=1"
    return db.query(sql + " ORDER BY hits DESC, id DESC", tuple(args))


def set_rule(rule_id, enabled=None, delete=False):
    if delete:
        db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
    else:
        db.execute("UPDATE rules SET enabled=? WHERE id=?", (1 if enabled else 0, rule_id))


def _rule_re(wrong):
    return re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", re.IGNORECASE | re.UNICODE)


def apply_rules(text, tgt_lang):
    """Fix learned wording in a new machine translation. Returns (text, [rules applied])."""
    applied = []
    for r in rules(tgt_lang, enabled_only=True):
        rx = _rule_re(r["wrong"])

        def repl(m, right=r["right"]):
            w = m.group(0)
            # Follow the capitalisation found in the text (start of sentence or not), but never
            # touch acronyms such as "HA-3X" or "ПЗП".
            acronym = len(right) > 1 and right[:2].isupper()
            if w[:1].isupper() and right[:1].islower():
                return right[:1].upper() + right[1:]
            if w[:1].islower() and right[:1].isupper() and not acronym:
                return right[:1].lower() + right[1:]
            return right
        new, n = rx.subn(repl, text)
        if n:
            text = new
            applied.append(r)
            db.execute("UPDATE rules SET hits=hits+? WHERE id=?", (n, r["id"]))
    return text, applied


def rule_issues(target, tgt_lang):
    out = []
    for r in rules(tgt_lang, enabled_only=True):
        if _rule_re(r["wrong"]).search(memory.strip_tags(target)):
            out.append(f"Learned correction: write '{r['right']}' instead of '{r['wrong']}'")
    return out


def prompt_rules(tgt_lang, limit=15):
    return rules(tgt_lang, enabled_only=True)[:limit]


# ------------------------------------------------------------ progress

def stats():
    rows = db.query("SELECT strftime('%Y-W%W', updated) wk, COUNT(*) n, SUM(1-changed) same, "
                    "AVG(similarity) sim FROM corrections GROUP BY wk ORDER BY wk")
    weeks = [{"week": r["wk"], "reviewed": r["n"], "unchanged": r["same"] or 0,
              "unchanged_pct": round(100.0 * (r["same"] or 0) / r["n"]) if r["n"] else 0,
              "similarity": round(r["sim"] or 0)} for r in rows]
    tot = db.query("SELECT COUNT(*) n, SUM(1-changed) same, AVG(similarity) sim FROM corrections")[0]
    by_pair = db.query("SELECT src_lang, tgt_lang, COUNT(*) n, SUM(1-changed) same FROM corrections "
                       "GROUP BY 1, 2 ORDER BY 3 DESC")
    return {
        "reviewed": tot["n"] or 0,
        "unchanged": tot["same"] or 0,
        "unchanged_pct": round(100.0 * (tot["same"] or 0) / tot["n"]) if tot["n"] else 0,
        "similarity": round(tot["sim"] or 0),
        "weeks": weeks,
        "by_pair": by_pair,
        "tm": sum(r["n"] for r in memory.tm_stats()),
        "terms": db.query("SELECT COUNT(*) n FROM terms")[0]["n"],
        "rules": db.query("SELECT COUNT(*) n FROM rules WHERE enabled=1")[0]["n"],
    }


def training_jsonl():
    """Your approved translations as training data (one JSON object per line), for fine-tuning a
    model on your own documents later. Imported and human-approved memory only."""
    lines = []
    for r in db.query("SELECT src_lang, tgt_lang, source, target FROM tm WHERE origin IN ('human','import') "
                      "ORDER BY id"):
        lines.append(json.dumps({"src_lang": r["src_lang"], "tgt_lang": r["tgt_lang"],
                                 "source": memory.strip_tags(r["source"]),
                                 "target": memory.strip_tags(r["target"])}, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")


def corrections_by_rule_example(limit=5):
    """For the Learning page: recent corrections with the biggest edits."""
    rows = db.query("SELECT * FROM corrections WHERE changed=1 ORDER BY updated DESC LIMIT 200")
    rows.sort(key=lambda r: r["similarity"])
    return rows[:limit]

