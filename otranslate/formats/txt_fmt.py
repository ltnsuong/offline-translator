"""Plain text: one segment per paragraph (blank-line separated); blank lines are kept."""
import re


def _paras(text):
    return re.split(r"(\n\s*\n)", text)


def extract(path, src_lang=None):
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    segs = []
    for i, part in enumerate(_paras(text)):
        if re.search(r"[^\W\d_]", part):
            segs.append({"text": part.strip(), "meta": {"i": i}})
    return segs


def rebuild(path, segments, out_path, tgt_lang):
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    parts = _paras(text)
    for s in segments:
        t = (s.get("target") or "").strip()
        if s["meta"].get("clear"):
            parts[s["meta"]["i"]] = ""
        elif t:
            parts[s["meta"]["i"]] = re.sub(r"</?g\d+>", "", t)
    open(out_path, "w", encoding="utf-8").write("".join(parts))
    return [out_path]
