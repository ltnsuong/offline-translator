"""Fix Vietnamese accent mistakes made by OCR, offline, with a word list.

Tesseract often reads the right letters with the wrong accent, mostly on capitals with two marks
(TỎNG for TỔNG, ĐÓC for ĐỐC, VĂN ĐÈ for VẤN ĐỀ) and sometimes in plain text (tiền hành for
tiến hành, Hội đông for Hội đồng). Vietnamese words are mostly made of two or more syllables,
so when two neighbouring syllables do not form a word but the same letters with other accents
form exactly one dictionary word, that word is almost certainly what was printed.

Safety rules: only accents change, never letters; syllables that are already part of a real
word are never touched; when more than one word would fit, nothing is changed.

Word lists: Viet74K and Viet11K (common words), from the Apache-2.0 'underthesea' project, plus the user's own Vietnamese
glossary terms, which are added at run time."""
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

WORDS_FILE = Path(__file__).parent / "data" / "vi_words.txt"
COMMON_FILE = Path(__file__).parent / "data" / "vi_common.txt"   # the ~11,000 most common words
OFFICIAL_FILE = Path(__file__).parent / "data" / "vi_official.txt"  # top phrases of official letters
MAX_LEN = 4
_TOKEN = re.compile(r"^([^\w]*)([\w]+)([^\w]*)$")


def base(s):
    """'Tổng' -> 'tong': letters without accents or vowel marks."""
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    return "".join(c for c in s if not unicodedata.combining(c)).replace("đ", "d")


_TONES = ["\u0300", "\u0301", "\u0309", "\u0303", "\u0323"]
_NEW_TO_OLD = {}
for _a, _b in (("o", "a"), ("o", "e"), ("u", "y")):
    for _t in _TONES:
        for _x, _y in ((_a, _b), (_a.upper(), _b.upper()), (_a.upper(), _b)):
            _NEW_TO_OLD[unicodedata.normalize("NFC", _x + _y + _t)] = unicodedata.normalize("NFC", _x + _t + _y)
_NEW_STYLE = re.compile("(" + "|".join(sorted(_NEW_TO_OLD, key=len, reverse=True)) + r")(?![^\W\d_])")


def _nfc(s):
    """NFC, and one way of placing the tone mark ('hoà' and 'hòa' are the same word)."""
    s = unicodedata.normalize("NFC", s)
    return _NEW_STYLE.sub(lambda m: _NEW_TO_OLD[m.group(1)], s)


@lru_cache(maxsize=1)
def _load():
    words, by_base = set(), {}
    _SYLL.clear()
    if WORDS_FILE.exists():
        for line in WORDS_FILE.read_text(encoding="utf-8").splitlines():
            _add(line, words, by_base)
    return words, by_base


def _add(entry, words, by_base):
    w = _nfc(entry.strip().lower())
    if not w or not re.fullmatch(r"[^\W\d_]+( [^\W\d_]+){0,3}", w):
        return
    words.add(w)
    _SYLL.update(w.split(" "))
    if " " in w:
        by_base.setdefault(base(w), set()).add(w)


_SYLL = set()


def is_syllable(s):
    _load()
    return _nfc(s.lower()) in _SYLL


_extra_cache = {"key": None, "words": set(), "by_base": {}}


def add_terms(terms):
    """Extra Vietnamese words/phrases (e.g. the glossary) that the fixer should also know."""
    key = tuple(sorted(terms))
    if _extra_cache["key"] == key:
        return
    words, by_base = set(), {}
    for t in terms:
        _add(t, words, by_base)
    _extra_cache.update(key=key, words=words, by_base=by_base)


@lru_cache(maxsize=1)
def _common():
    if not COMMON_FILE.exists():
        return set()
    return {_nfc(x.strip().lower()) for x in COMMON_FILE.read_text(encoding="utf-8").splitlines() if x.strip()}


def _is_common(phrase):
    return phrase in _common() or phrase in _extra_cache["words"]


@lru_cache(maxsize=1)
def _official():
    if not OFFICIAL_FILE.exists():
        return set()
    return {_nfc(x.strip().lower()) for x in OFFICIAL_FILE.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")}


def _is_key_phrase(phrase):
    """Phrases a confidently-read word may be corrected into: official-letter phrases + glossary."""
    return phrase in _official() or phrase in _extra_cache["words"]


def _is_word(phrase):
    words, _ = _load()
    return phrase in words or phrase in _extra_cache["words"] or phrase in _official()


def _candidates(bkey):
    _, by_base = _load()
    extra = {p for p in _official() if " " in p and base(p) == bkey}
    return by_base.get(bkey, set()) | _extra_cache["by_base"].get(bkey, set()) | extra


def _case_like(new, old):
    if old.isupper():
        return new.upper()
    if old[:1].isupper():
        return new[:1].upper() + new[1:]
    return new


def _letters_only(core):
    return core.isalpha() and not any(c.isdigit() for c in core)


SURE = 93          # OCR confidence at or above which a lower-case word is left alone


def fix_words(words, confs=None):
    """Two passes: one fix can make the next one certain ('vệ dâu khí' -> 'vệ dầu khí' -> 'về dầu khí')."""
    out, changes = _fix_pass(words, confs)
    if changes:
        out2, more = _fix_pass(out, confs)
        if more:
            out, changes = out2, changes + more
    return out, changes


def _fix_pass(words, confs=None):
    """words: OCR words in reading order (may carry punctuation, e.g. 'SMJ.' or '“Lam Sơn”').
    confs: Tesseract confidence of each word (0-100), if known.
    Capitals (where Tesseract makes most accent mistakes) are fixed whenever the dictionary is
    sure. In normal text a word is changed only if it is not a Vietnamese syllable at all, or if
    the OCR itself was unsure of it - so a correct 'mỗi ngày' never becomes 'mọi ngày'.
    Returns (fixed words, [(old, new), ...])."""
    parts = []
    for w in words:
        m = _TOKEN.match(w)
        parts.append([m.group(1), m.group(2), m.group(3)] if m and _letters_only(m.group(2)) else None)
    n = len(words)
    low = [_nfc(p[1].lower()) if p else None for p in parts]

    def style(k):
        return "U" if parts[k][1].isupper() and len(parts[k][1]) > 1 else ("u" if parts[k][1].isupper() else "l")

    def joinable(i, j):
        """syllables i..j-1 can form one word: all letters, no punctuation between them,
        and the same writing (a CAPITALS word and a lower-case word are never one word)"""
        if j > n or any(parts[k] is None for k in range(i, j)):
            return False
        if len({style(k) for k in range(i + 1, j)} | ({style(i)} if style(i) != "u" else set())) > 1:
            return False
        return all(not parts[k][2] and not parts[k + 1][0] for k in range(i, j - 1))

    # 1. protect syllables that already form a real (multi-syllable) word
    protected = [False] * n
    for L in range(MAX_LEN, 1, -1):
        for i in range(n - L + 1):
            if joinable(i, i + L) and _is_word(" ".join(low[i:i + L])):
                for k in range(i, i + L):
                    protected[k] = True

    # personal names ("Ông Nguyễn Văn Hùng") are capitalised inside a sentence: never change them
    upper_line = all(p is None or p[1].isupper() or not p[1].isalpha() for p in parts)
    frozen = list(protected)
    sure_word = [False] * n
    if not upper_line:
        for k, p in enumerate(parts):
            if p and p[1][:1].isupper() and not p[1].isupper() and k > 0 and \
                    not re.search(r"[.:;!?]\W*$", words[k - 1]):
                frozen[k] = True

    for k, p in enumerate(parts):
        if p is None or frozen[k] or p[1].isupper() and len(p[1]) > 1 or p[1].isupper() and upper_line:
            continue
        unsure = confs is not None and k < len(confs) and confs[k] is not None and confs[k] < SURE
        if not unsure and is_syllable(p[1]):
            sure_word[k] = True               # a sure, valid lower-case word: only a common word may fix it

    # 2. fix runs whose accent-free letters match exactly one dictionary word
    out, changes, i = list(words), [], 0
    while i < n:
        done = False
        for L in range(MAX_LEN, 1, -1):
            if not joinable(i, i + L) or all(protected[i:i + L]):
                continue
            if any(protected[i:i + L]) and L == 2:
                continue                      # one half is already a sure word: leave the pair
            seq = low[i:i + L]
            cands = [c for c in _candidates(base(" ".join(seq))) if c != " ".join(seq)]
            if not cands:
                continue
            scored = []
            for c in cands:
                cs = c.split(" ")
                if len(cs) != L:
                    continue
                changed = [k for k in range(L) if cs[k] != seq[k]]
                if any(frozen[i + k] for k in changed):
                    continue                  # never change a syllable of a sure word or a name
                if any(sure_word[i + k] for k in changed) and not (len(changed) == 1 and _is_key_phrase(c)):
                    continue                  # a confident word: only one accent, into a key phrase
                scored.append((len(changed), c))
            if not scored:
                continue
            scored.sort()
            best = scored[0][0]
            top = [c for s, c in scored if s == best]
            if len(top) > 1:                  # tie: keep only if one of them is a common word
                top = [c for c in top if _is_common(c)]
            if len(top) != 1:
                continue                      # ambiguous: leave it
            if best > max(1, L - 1) and not (L == 2 and _is_common(top[0])):
                continue                      # too different for a rare word: leave it
            cs = top[0].split(" ")
            for k in range(L):
                p = parts[i + k]
                new_core = _case_like(cs[k], p[1])
                if new_core != p[1]:
                    changes.append((p[1], new_core))
                    out[i + k] = p[0] + new_core + p[2]
                protected[i + k] = True
            i += L
            done = True
            break
        if not done:
            i += 1
    return out, changes


def fix_text(text, confs=None):
    """Same as fix_words for a plain string (spaces kept as single spaces)."""
    words = text.split(" ")
    fixed, changes = fix_words(words, confs)
    return " ".join(fixed), changes
