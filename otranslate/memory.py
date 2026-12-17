"""Translation memory (TM) and termbase, with TMX / TBX / CSV / XLSX import and export."""
import csv
import io
import re
import threading
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from rapidfuzz import fuzz, process

from . import db

TAG_RE = re.compile(r"</?g\d+>")
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def strip_tags(text: str) -> str:
    return TAG_RE.sub("", text or "")


def normalize(text: str) -> str:
    t = strip_tags(text).lower()
    t = re.sub(r"\s+", " ", t).strip()
    return t


def lang2(code: str) -> str:
    """'vi-VN' -> 'vi', 'RU_ru' -> 'ru'."""
    return (code or "").replace("_", "-").split("-")[0].lower()


# ---------------------------------------------------------------- TM

class _Index:
    """In-memory index of TM sources for one direction, rebuilt when the TM changes."""

    def __init__(self):
        self.version = -1
        self.by_pair = {}


_index = _Index()
_index_lock = threading.Lock()
_tm_version = 0


def _bump():
    global _tm_version
    _tm_version += 1


def tm_add(src_lang, tgt_lang, source, target, origin="human", client=""):
    source, target = source.strip(), target.strip()
    if not source or not target:
        return
    norm = normalize(source)
    # A new human translation of the same source replaces older ones.
    if origin == "human":
        db.execute("DELETE FROM tm WHERE src_lang=? AND tgt_lang=? AND source_norm=? AND target<>?",
                   (src_lang, tgt_lang, norm, target))
    db.execute(
        "INSERT INTO tm (src_lang, tgt_lang, source, target, source_norm, origin, client) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(src_lang, tgt_lang, source_norm, target) "
        "DO UPDATE SET updated=datetime('now'), origin=excluded.origin",
        (src_lang, tgt_lang, source, target, norm, origin, client))
    _bump()


def tm_add_many(rows, origin="import"):
    """rows: iterable of (src_lang, tgt_lang, source, target)."""
    data = []
    for s, t, src, tgt in rows:
        src, tgt = (src or "").strip(), (tgt or "").strip()
        if src and tgt:
            data.append((s, t, src, tgt, normalize(src), origin))
    db.executemany(
        "INSERT OR IGNORE INTO tm (src_lang, tgt_lang, source, target, source_norm, origin) "
        "VALUES (?,?,?,?,?,?)", data)
    _bump()
    return len(data)


def _pair_index(src_lang, tgt_lang):
    """List of (norm_source, source, target, id) usable for src->tgt, from both stored directions."""
    with _index_lock:
        if _index.version != _tm_version:
            _index.by_pair = {}
            _index.version = _tm_version
        key = (src_lang, tgt_lang)
        if key not in _index.by_pair:
            rows = db.query("SELECT id, source, target, source_norm FROM tm WHERE src_lang=? AND tgt_lang=? "
                            "ORDER BY updated DESC", (src_lang, tgt_lang))
            items = [(r["source_norm"], r["source"], r["target"], r["id"]) for r in rows]
            rev = db.query("SELECT id, source, target FROM tm WHERE src_lang=? AND tgt_lang=?",
                           (tgt_lang, src_lang))
            items += [(normalize(r["target"]), r["target"], r["source"], -r["id"]) for r in rev]
            _index.by_pair[key] = items
        return _index.by_pair[key]


def tm_lookup(src_lang, tgt_lang, text, limit=3, threshold=70):
    """Best TM matches: list of dicts {source, target, score}, best first."""
    items = _pair_index(src_lang, tgt_lang)
    if not items:
        return []
    norm = normalize(text)
    if not norm:
        return []
    exact = [it for it in items if it[0] == norm]
    if exact:
        return [{"source": it[1], "target": it[2], "score": 100} for it in exact[:limit]]
    choices = [it[0] for it in items]
    found = process.extract(norm, choices, scorer=fuzz.ratio, limit=limit * 3, score_cutoff=threshold)
    out, seen = [], set()
    for _choice, score, i in found:
        it = items[i]
        if it[2] in seen:
            continue
        seen.add(it[2])
        out.append({"source": it[1], "target": it[2], "score": int(min(score, 99))})
        if len(out) >= limit:
            break
    return out


def context_examples(src_lang, tgt_lang, text, exclude=(), limit=2, threshold=60):
    """Past translations that share key words with the text even when the whole sentence is different
    (e.g. a table cell containing the same technical term). Gives the model more of your wording."""
    items = _pair_index(src_lang, tgt_lang)
    norm = normalize(text)
    if not items or len(norm) < 4:
        return []
    skip = {normalize(e) for e in exclude}
    choices = [it[0] for it in items]
    found = process.extract(norm, choices, scorer=fuzz.token_set_ratio, limit=limit * 6, score_cutoff=threshold)
    out, seen = [], set()
    # Prefer examples that share more words, then longer ones.
    found.sort(key=lambda f: (-f[1], -len(f[0])))
    for choice, score, i in found:
        it = items[i]
        if choice in skip or it[2] in seen or choice == norm:
            continue
        shared = set(choice.split()) & set(norm.split())
        if not any(len(w) >= 4 for w in shared):
            continue
        seen.add(it[2])
        out.append({"source": it[1], "target": it[2], "score": int(min(score, 99)), "context": True})
        if len(out) >= limit:
            break
    return out


def tm_stats():
    return db.query("SELECT src_lang, tgt_lang, COUNT(*) n FROM tm GROUP BY 1,2 ORDER BY 3 DESC")


def tm_search(text, limit=50):
    like = f"%{text}%"
    return db.query("SELECT * FROM tm WHERE source LIKE ? OR target LIKE ? ORDER BY updated DESC LIMIT ?",
                    (like, like, limit))


def tm_delete(entry_id):
    db.execute("DELETE FROM tm WHERE id=?", (entry_id,))
    _bump()


# ---------------------------------------------------------------- TMX

def _seg_text(seg):
    """Text of a TMX <seg>, dropping inline markup codes (bpt/ept/ph/it) but keeping their tails."""
    parts = [seg.text or ""]
    for child in seg:
        name = child.tag.split("}")[-1]
        if name in ("hi", "sub"):
            parts.append(_seg_text(child))
        parts.append(child.tail or "")
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def import_tmx(data: bytes, langs=("vi", "en", "ru")) -> int:
    root = ET.fromstring(data)
    rows = []
    for tu in root.iter("tu"):
        variants = {}
        for tuv in tu.iter("tuv"):
            lang = lang2(tuv.get(XML_LANG) or tuv.get("lang") or "")
            seg = tuv.find("seg")
            if lang in langs and seg is not None:
                variants[lang] = _seg_text(seg)
        keys = list(variants)
        # Store each pair once; lookups use both directions.
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                rows.append((a, b, variants[a], variants[b]))
    return tm_add_many(rows, origin="import")


def export_tmx() -> str:
    rows = db.query("SELECT * FROM tm ORDER BY id")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<tmx version="1.4"><header creationtool="OfflineTranslator" creationtoolversion="1.0" '
           'segtype="paragraph" o-tmf="sqlite" adminlang="en" srclang="*all*" datatype="plaintext"/><body>']
    for r in rows:
        out.append(
            f'<tu creationdate="{(r["created"] or "").replace("-", "").replace(" ", "T").replace(":", "")}Z">'
            f'<tuv xml:lang="{r["src_lang"]}"><seg>{escape(strip_tags(r["source"]))}</seg></tuv>'
            f'<tuv xml:lang="{r["tgt_lang"]}"><seg>{escape(strip_tags(r["target"]))}</seg></tuv></tu>')
    out.append("</body></tmx>")
    return "\n".join(out)


# ---------------------------------------------------------------- Termbase

def term_add(vi="", en="", ru="", note="", forbidden=""):
    vals = [(vi or "").strip(), (en or "").strip(), (ru or "").strip()]
    if sum(1 for v in vals if v) < 2:
        return False
    existing = db.query("SELECT id FROM terms WHERE lower(vi)=lower(?) AND lower(en)=lower(?) AND lower(ru)=lower(?)",
                        tuple(vals))
    if existing:
        return False
    db.execute("INSERT INTO terms (vi, en, ru, note, forbidden) VALUES (?,?,?,?,?)", (*vals, note, forbidden))
    return True


def term_delete(term_id):
    db.execute("DELETE FROM terms WHERE id=?", (term_id,))


def terms_all(search=""):
    if search:
        like = f"%{search}%"
        return db.query("SELECT * FROM terms WHERE vi LIKE ? OR en LIKE ? OR ru LIKE ? ORDER BY id DESC",
                        (like, like, like))
    return db.query("SELECT * FROM terms ORDER BY id DESC")


def _term_regex(term):
    # Word boundaries that also work for Vietnamese and Cyrillic letters.
    return re.compile(r"(?<![\w])" + re.escape(term.lower()) + r"(?![\w])", re.UNICODE)


def terms_in(text, src_lang, tgt_lang):
    """Glossary entries whose source term appears in text and that have a target term."""
    if src_lang not in ("vi", "en", "ru") or tgt_lang not in ("vi", "en", "ru"):
        return []
    low = strip_tags(text).lower()
    hits = []
    for t in db.query(f"SELECT * FROM terms WHERE {src_lang}<>'' AND {tgt_lang}<>''"):
        for variant in t[src_lang].split(";"):
            v = variant.strip()
            if v and _term_regex(v).search(low):
                hits.append({"source": v, "target": t[tgt_lang].split(";")[0].strip(),
                             "note": t["note"], "forbidden": t["forbidden"]})
                break
    # Longest terms first so "gas lift valve" wins over "valve".
    hits.sort(key=lambda h: -len(h["source"]))
    return hits


def import_terms_csv(data: bytes) -> int:
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:2000]
    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t") if sample else csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return _import_term_rows(reader)


def import_terms_xlsx(data: bytes) -> int:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return 0
    header = [str(h or "").strip() for h in rows[0]]
    return _import_term_rows(dict(zip(header, r)) for r in rows[1:])


def _import_term_rows(rows) -> int:
    n = 0
    for row in rows:
        r = {lang2(str(k or "")) if lang2(str(k or "")) in ("vi", "en", "ru") else str(k or "").strip().lower(): v
             for k, v in row.items()}
        if term_add(str(r.get("vi") or ""), str(r.get("en") or ""), str(r.get("ru") or ""),
                    str(r.get("note") or r.get("notes") or ""), str(r.get("forbidden") or "")):
            n += 1
    return n


def import_tbx(data: bytes) -> int:
    root = ET.fromstring(data)
    n = 0
    for entry in root.iter():
        if entry.tag.split("}")[-1] not in ("termEntry", "conceptEntry"):
            continue
        found = {}
        for ls in entry:
            if ls.tag.split("}")[-1] != "langSet":
                continue
            lang = lang2(ls.get(XML_LANG) or ls.get("lang") or "")
            terms = [t.text.strip() for t in ls.iter() if t.tag.split("}")[-1] == "term" and t.text]
            if lang in ("vi", "en", "ru") and terms:
                found[lang] = ";".join(terms)
        if term_add(found.get("vi", ""), found.get("en", ""), found.get("ru", "")):
            n += 1
    return n


def export_terms_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["vi", "en", "ru", "note", "forbidden"])
    for t in db.query("SELECT * FROM terms ORDER BY id"):
        w.writerow([t["vi"], t["en"], t["ru"], t["note"], t["forbidden"]])
    return buf.getvalue()
