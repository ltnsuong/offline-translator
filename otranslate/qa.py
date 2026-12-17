"""Automatic quality checks run on every translated segment.

Each issue is a short message that starts with its kind ("Numbers …", "Date: …", "Amount: …"),
so the report can group them (see `category`). The checks are plain rules, no AI model: they run in
a fraction of a second and catch the mistakes that matter most in official documents.
"""
import re

from . import memory

TAG_RE = re.compile(r"</?g\d+>")
NUM_RE = re.compile(r"\d[\d\s.,  ]*\d|\d")

# ------------------------------------------------------------ dates

_EN_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_EN_MON = (r"(January|February|March|April|May|June|July|August|September|October|November|December|"
           r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?")
_RU_STEMS = ["январ", "феврал", "март", "апрел", "ма[йя]", "июн", "июл", "август", "сентябр", "октябр",
             "ноябр", "декабр"]
_RU_MON = "(" + "|".join(s + r"[а-яё]*" for s in _RU_STEMS) + ")"
_ORD = r"(?:st|nd|rd|th)?"


def _en_month(name):
    return _EN_MONTHS.index(name[:3].lower()) + 1


def _ru_month(name):
    for i, s in enumerate(_RU_STEMS):
        if re.match(s, name.lower()):
            return i + 1
    return 0


def _year(y):
    if not y:
        return 0
    y = int(y)
    return y + 2000 if y < 100 else y


def _ok(d, m):
    return 1 <= m <= 12 and 0 <= d <= 31


# Each pattern: (regex, flags, function(match) -> list of candidate (day, month, year) tuples).
# A numeric English date like 05/12/2026 can be read two ways, so it gives two candidates.
def _numeric(lang):
    def f(m):
        a, b, y = int(m.group(1)), int(m.group(3)), _year(m.group(4))
        out = []
        if _ok(a, b):
            out.append((a, b, y))
        if lang == "en" and _ok(b, a) and a != b:
            out.append((b, a, y))
        return out
    return f


_DATE_PATTERNS = {
    "vi": [
        (r"ngày\s+(\d{1,2})\s*(?:tháng|/|-|\.)\s*(\d{1,2})(?:\s*(?:,\s*)?(?:năm|/|-|\.)\s*(\d{4}))?", re.I,
         lambda m: [(int(m.group(1)), int(m.group(2)), _year(m.group(3)))]),
        (r"tháng\s+(\d{1,2})\s*(?:năm|/)\s*(\d{4})", re.I, lambda m: [(0, int(m.group(1)), _year(m.group(2)))]),
        (r"tháng\s+(\d{1,2})(?!\d)", re.I, lambda m: [(0, int(m.group(1)), 0)]),
    ],
    "en": [
        (r"(\d{1,2})" + _ORD + r"\s+(?:of\s+)?" + _EN_MON + r",?(?:\s+(\d{4}))?", 0,
         lambda m: [(int(m.group(1)), _en_month(m.group(2)), _year(m.group(3)))]),
        (_EN_MON + r"\s+(\d{1,2})" + _ORD + r"(?!\d)(?:,?\s+(\d{4}))?", 0,
         lambda m: [(int(m.group(2)), _en_month(m.group(1)), _year(m.group(3)))]),
        (_EN_MON + r",?\s+(\d{4})", 0, lambda m: [(0, _en_month(m.group(1)), _year(m.group(2)))]),
        (r"\b(January|February|March|April|June|July|August|September|October|November|December)\b", 0,
         lambda m: [(0, _en_month(m.group(1)), 0)]),
    ],
    "ru": [
        (r"(\d{1,2})\s+" + _RU_MON + r"(?:\s+(\d{4})(?:\s*г\.?|\s+года)?)?", re.I,
         lambda m: [(int(m.group(1)), _ru_month(m.group(2)), _year(m.group(3)))]),
        (_RU_MON + r"\s+(\d{4})", re.I, lambda m: [(0, _ru_month(m.group(1)), _year(m.group(2)))]),
        (r"(?<![а-яё])" + _RU_MON + r"(?![а-яё])", re.I, lambda m: [(0, _ru_month(m.group(1)), 0)]),
    ],
}
_NUMERIC_DATE = r"(?<![\d/.\-])(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})(?![\d/\-]|\.\d)"
_MONTH_YEAR = r"(?<![\d/.\-])(\d{1,2})/(\d{4})(?![\d/])"


def dates(text, lang):
    """Find the dates in a text. Returns (list of (shown text, candidates), text with the dates blanked)."""
    found, chars = [], list(text)

    def take(pattern, flags, fn):
        for m in re.finditer(pattern, "".join(chars), flags):
            cands = [c for c in fn(m) if c[1] and _ok(c[0], c[1])]
            if cands:
                found.append((m.group(0).strip(), cands))
                for i in range(m.start(), m.end()):
                    chars[i] = " "

    take(_NUMERIC_DATE, 0, _numeric(lang))
    for pattern, flags, fn in _DATE_PATTERNS.get(lang, []):
        take(pattern, flags, fn)
    take(_MONTH_YEAR, 0, lambda m: [(0, int(m.group(1)), _year(m.group(2)))])
    return found, "".join(chars)


def _date_match(c, t):
    d, m, y = c
    td, tm, ty = t
    return m == tm and (d == 0 or d == td) and (y == 0 or y == ty)


def _date_issues(src_dates, tgt_dates, tgt_lang):
    issues = []
    for shown, cands in src_dates:
        if not any(_date_match(c, t) for c in cands for _s, tc in tgt_dates for t in tc):
            issues.append(f"Date: '{shown}' is not in the translation (check day, month and year)")
    if tgt_lang == "en":
        for shown, cands in tgt_dates:
            if len(cands) == 2 and re.fullmatch(_NUMERIC_DATE, shown):
                d, m, y = cands[0]
                issues.append(f"Date: '{shown}' can be read two ways in English - write it as "
                              f"'{d} {_full_month(m)} {y}'" if y else f"Date: '{shown}' can be read two ways in English")
    return issues


def _full_month(m):
    return ["January", "February", "March", "April", "May", "June", "July", "August", "September",
            "October", "November", "December"][m - 1]


# ------------------------------------------------------------ numbers

_DOT_DECIMAL = {"en"}          # English: 1,234.5 · Vietnamese and Russian: 1.234,5 / 1 234,5


def _value(token, lang):
    """The value of a number written the way `lang` writes numbers, or None when it is not clear."""
    t = token.strip().replace(" ", " ").replace(" ", " ")
    if lang in _DOT_DECIMAL:
        if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", t):
            return float(t.replace(",", ""))
        if re.fullmatch(r"\d+(\.\d+)?", t):
            return float(t)
    else:
        if re.fullmatch(r"\d{1,3}([. ]\d{3})+(,\d+)?", t):
            return float(re.sub(r"[. ]", "", t).replace(",", "."))
        if re.fullmatch(r"\d+(,\d+)?", t):
            return float(t.replace(",", "."))
    return None


def _number_tokens(text):
    return [m.strip(" ,.") for m in NUM_RE.findall(text) if re.search(r"\d", m)]


def _numbers(text):
    """Digit sequences with separators removed, so 1,234.5 (EN) == 1.234,5 (VI) == 1 234,5 (RU)."""
    return sorted(re.sub(r"\D", "", m) for m in _number_tokens(memory.strip_tags(text)))


def _number_issues(s, t, src_lang, tgt_lang):
    issues = []
    ns, nt = sorted(re.sub(r"\D", "", m) for m in _number_tokens(s)), \
        sorted(re.sub(r"\D", "", m) for m in _number_tokens(t))
    if ns != nt:
        rest = list(nt)
        missing = []
        for n in ns:
            if n in rest:
                rest.remove(n)
            else:
                missing.append(n)
        if missing:
            issues.append("Numbers missing in translation: " + ", ".join(missing[:6]))
        if rest:
            issues.append("Numbers not in source: " + ", ".join(rest[:6]))
    # Same digits but a different value: 3.250 (VI, three thousand) left as 3.250 in English (three point two)
    if src_lang != tgt_lang:
        tgt_by_digits = {}
        for tok in _number_tokens(t):
            tgt_by_digits.setdefault(re.sub(r"\D", "", tok), []).append(tok)
        for tok in _number_tokens(s):
            v = _value(tok, src_lang)
            if v is None:
                continue
            for tt in tgt_by_digits.get(re.sub(r"\D", "", tok), []):
                tv = _value(tt, tgt_lang)
                if tv is None and re.search(r"[.,]", tt) and _value(tt, src_lang) == v:
                    issues.append(f"Number format: '{tt}' is not how {_LANG[tgt_lang]} writes this number - "
                                  f"write '{_write(v, tok, tgt_lang)}'")
                    break
                if tv is not None and abs(tv - v) > 1e-9:
                    issues.append(f"Number format: '{tt}' means {_fmt(tv)} in {_LANG[tgt_lang]}, "
                                  f"but the source means {_fmt(v)} - write '{_write(v, tok, tgt_lang)}'")
                    break
    return issues


_LANG = {"en": "English", "vi": "Vietnamese", "ru": "Russian"}


def _fmt(v):
    return f"{v:,.6f}".rstrip("0").rstrip(".")


def _write(v, src_token, lang):
    """Write value v the way `lang` writes numbers, keeping the source's decimals."""
    dec = 0
    m = re.search(r"[.,](\d+)$", src_token)
    if m and v != int(v):
        dec = len(m.group(1))
    s = f"{v:,.{dec}f}"                         # 1,234.5
    if lang == "en":
        return s
    sep = "." if lang == "vi" else " "
    return s.replace(",", "\0").replace(".", ",").replace("\0", sep)


# ------------------------------------------------------------ amounts, currency, percent

_SCALES = [
    ("billion", {"vi": r"\d[\d.,]*\s*(?:tỷ|tỉ)", "en": r"billions?|bn|bln", "ru": r"млрд\.?|миллиард[а-яё]*"}),
    ("million", {"vi": r"\d[\d.,]*\s*triệu", "en": r"millions?|mln|mn", "ru": r"млн\.?|миллион[а-яё]*"}),
    ("thousand", {"vi": r"\d[\d.,]*\s*(?:nghìn|ngàn)", "en": r"thousands?|k", "ru": r"тыс\.?|тысяч[а-яё]*"}),
]
_MONEY = [
    ("VND", {"vi": r"(?:\d|triệu|tỷ|tỉ|nghìn|ngàn)\s*(?:đồng|vnđ|vnd|đ)(?!\w)|vnđ|vnd",
             "en": r"vnd|vietnamese dong|dong|₫", "ru": r"vnd|донг[а-яё]*|₫"}),
    ("USD", {"vi": r"usd|đô\s*la|\$", "en": r"usd|dollars?|\$", "ru": r"usd|доллар[а-яё]*|\$"}),
    ("RUB", {"vi": r"rúp|rub", "en": r"rub|roubles?|rubles?|₽", "ru": r"руб[а-яё]*\.?|₽|rub"}),
    ("EUR", {"vi": r"eur|euro", "en": r"eur|euros?|€", "ru": r"eur|евро|€"}),
    ("percent", {"vi": r"%|phần trăm", "en": r"%|percent|per cent", "ru": r"%|процент[а-яё]*"}),
]


def _count(pattern, text):
    return len(re.findall(r"(?<![^\W\d_])(?:" + pattern + r")(?![^\W\d_])", text, re.I))


def _amount_issues(s, t, src_lang, tgt_lang):
    issues = []
    if src_lang == tgt_lang:
        return issues
    for name, pats in _SCALES:
        if src_lang in pats and tgt_lang in pats:
            n = _count(pats[src_lang], s)
            if n and not _count(pats[tgt_lang], t):
                word = re.search(r"(?<![^\W\d_])(?:" + pats[src_lang] + r")(?![^\W\d_])", s, re.I).group(0)
                issues.append(f"Amount: '{word}' ({name}) is not in the translation - check the amount")
    for name, pats in _MONEY:
        if src_lang in pats and tgt_lang in pats:
            if _count(pats[src_lang], s) and not _count(pats[tgt_lang], t):
                what = "the percent sign" if name == "percent" else f"the currency ({name})"
                issues.append(f"Amount: the source has {what}, the translation does not")
    return issues


# ------------------------------------------------------------ words left untranslated

_VI_ONLY = "ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ"
_VI_WORD = re.compile(r"(?<![^\W\d_])[a-z" + _VI_ONLY + r"]*[" + _VI_ONLY + r"][a-z" + _VI_ONLY + r"]*(?![^\W\d_])")
_RU_WORD = re.compile(r"(?<![^\W\d_])[а-яё][а-яё]+(?![^\W\d_])")
_LATIN_WORD = re.compile(r"(?<![^\W\d_])[a-z]{3,}(?![^\W\d_])")
_UNITS = {"bar", "psi", "ppm", "bbl", "bpd", "mmscf", "scf", "kgf", "mpa", "kpa", "atm", "mol", "kwh", "mwh",
          "www", "com", "http", "https", "pdf", "docx", "xlsx", "email"}
_EN_COMMON = {"the", "and", "of", "with", "for", "shall", "will", "this", "that", "which", "from", "are",
              "is", "be", "have", "has", "been", "should", "would", "on", "by", "in", "or", "not"}


def _untranslated_issues(s, t, src_lang, tgt_lang):
    issues = []
    if src_lang == tgt_lang:
        return issues
    if src_lang == "vi" and tgt_lang in ("en", "ru"):
        left = [w for w in _VI_WORD.findall(t)]
        if left:
            issues.append("Untranslated: Vietnamese words left in the translation: " + ", ".join(_uniq(left)[:5]))
    if src_lang == "ru" and tgt_lang in ("en", "vi"):
        left = _RU_WORD.findall(t)
        if left:
            issues.append("Untranslated: Russian words left in the translation: " + ", ".join(_uniq(left)[:5]))
    if tgt_lang == "ru" and src_lang in ("en", "vi"):
        left = [w for w in _LATIN_WORD.findall(t) if w not in _UNITS]
        if src_lang == "vi":
            left += _VI_WORD.findall(t)
        if left:
            issues.append("Untranslated: Latin-script words left in the Russian text: " + ", ".join(_uniq(left)[:5]))
    if tgt_lang == "vi" and src_lang == "en":
        words = {w.lower() for w in re.findall(r"[A-Za-z]+", t)}
        left = sorted(words & _EN_COMMON)
        if len(left) >= 2:
            issues.append("Untranslated: English words left in the Vietnamese text: " + ", ".join(left[:5]))
    return issues


def _uniq(xs):
    seen, out = set(), []
    for x in xs:
        if x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


# ------------------------------------------------------------ layout and punctuation

_MARK = re.compile(r"^\s*(\(?(\d+(?:\.\d+)*)[.)]|\(?([a-zA-Zđ])[.)]|\(?([IVXLC]+)[.)]|[-–—•+*▪●])\s")


def _marker(text):
    m = _MARK.match(text)
    if not m:
        return None
    if m.group(2):
        return ("num", m.group(2), m.group(1))
    if m.group(3):
        return ("letter", m.group(3), m.group(1))
    if m.group(4):
        return ("roman", m.group(4), m.group(1))
    return ("dash", "-", m.group(0).strip())


def _layout_issues(s, t, tgt_lang):
    issues = []
    ms, mt = _marker(s), _marker(t)
    if ms:
        if not mt or mt[0] != ms[0] or (ms[0] in ("num", "roman") and mt[1] != ms[1]):
            issues.append(f"List number: the source starts with '{ms[2]}' but the translation does not")
    # first letter: capital in the source -> capital in the translation
    fs = re.search(r"[^\W_]", _MARK.sub("", s, 1))
    ft = re.search(r"[^\W_]", _MARK.sub("", t, 1))
    if fs and ft and fs.group(0).isupper() and ft.group(0).isalpha() and ft.group(0).islower():
        issues.append("Capital letter: the translation starts with a small letter")
    # sentence end
    es, et = s.rstrip()[-1:], t.rstrip()[-1:]
    if es in (":", "?") and et != es:
        issues.append(f"Punctuation: the source ends with '{es}', the translation does not")
    elif es in (".", ";") and et.isalnum() and len(s) > 25:
        issues.append(f"Punctuation: the source ends with '{es}', the translation has no end mark")
    # brackets
    for a, b in (("(", ")"), ("[", "]")):
        if t.count(a) != t.count(b):
            issues.append(f"Brackets: '{a}' and '{b}' do not match in the translation")
        elif s.count(a) != t.count(a):
            issues.append(f"Brackets: the source has {s.count(a)} '{a}…{b}', the translation has {t.count(a)}")
    # quotes
    q = "\"“”«»„"
    if any(c in s for c in q) and not any(c in t for c in q + "'‘’"):
        issues.append("Quotes: the source has quoted text, the translation has no quotes")
    # spacing and repeated words
    if re.search(r"\S  +\S", t):
        issues.append("Spacing: double space in the translation")
    if re.search(r"\w\s+[,;:!?](?!\d)|\w\s+\.(?![\d.])", t):
        issues.append("Spacing: space before a punctuation mark")
    if tgt_lang != "vi":                     # Vietnamese repeats words on purpose ("dần dần")
        m = re.search(r"(?<![^\W\d_])([^\W\d_]{2,})\s+\1(?![^\W\d_])", t, re.I)
        if m:
            issues.append(f"Repeated word: '{m.group(0)}'")
    return issues


# ------------------------------------------------------------ main entry

def check(source, target, src_lang, tgt_lang, terms=None):
    issues = []
    s, t = source.strip(), (target or "").strip()
    if not t:
        return ["Empty translation"]
    if memory.normalize(s) == memory.normalize(t) and re.search(r"[^\W\d_]{3,}", s) and src_lang != tgt_lang:
        issues.append("Target is identical to source (untranslated?)")
    if sorted(TAG_RE.findall(s)) != sorted(TAG_RE.findall(t)):
        issues.append("Formatting tags differ from source")
    ps, pt = memory.strip_tags(s), memory.strip_tags(t)

    sd, s_rest = dates(ps, src_lang)
    td, t_rest = dates(pt, tgt_lang)
    issues += _date_issues(sd, td, tgt_lang)
    issues += _number_issues(_MARK.sub(" ", s_rest, 1), _MARK.sub(" ", t_rest, 1), src_lang, tgt_lang)
    issues += _amount_issues(ps, pt, src_lang, tgt_lang)

    low = pt.lower()
    for term in terms or []:
        if term["target"] and not any(alt.strip().lower() in low
                                      for alt in term["target"].split(";") if alt.strip()):
            issues.append(f"Glossary: '{term['source']}' should be '{term['target']}'")
        for bad in (term.get("forbidden") or "").split(";"):
            bad = bad.strip()
            if bad and bad.lower() in low:
                issues.append(f"Forbidden term used: '{bad}'")
    try:
        from . import learning
        issues += learning.rule_issues(t, tgt_lang)
    except Exception:
        pass
    if not any(i.startswith("Target is identical") for i in issues):
        issues += _untranslated_issues(ps, pt, src_lang, tgt_lang)
        issues += _layout_issues(ps, pt, tgt_lang)
    ls, lt = len(ps), len(pt)
    if ls > 20 and (lt < ls * 0.35 or lt > ls * 3):
        issues.append("Length very different from source (missing or extra text?)")
    return issues


CATEGORIES = [
    ("Numbers", "Numbers"), ("Number format", "Number format"), ("Date", "Dates"), ("Amount", "Amounts and currency"),
    ("Glossary", "Glossary"), ("Forbidden", "Glossary"), ("Learned", "Learned corrections"),
    ("Empty", "Not translated"), ("Target is identical", "Not translated"), ("Untranslated", "Not translated"),
    ("List number", "List numbers"), ("Capital", "Punctuation and spacing"), ("Punctuation", "Punctuation and spacing"),
    ("Brackets", "Brackets and quotes"), ("Quotes", "Brackets and quotes"), ("Spacing", "Punctuation and spacing"),
    ("Repeated", "Punctuation and spacing"), ("Formatting", "Formatting"), ("Length", "Length"),
]


def category(issue):
    for prefix, name in CATEGORIES:
        if issue.startswith(prefix):
            return name
    return "Other"
