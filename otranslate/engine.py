"""Translation engine: builds a prompt from TM matches, glossary and style rules, then asks the
local model served by Ollama on this computer. No other network calls are made."""
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import config, memory

TAG_RE = re.compile(r"</?g\d+>")

# Talk to the local model directly. Never through a proxy: on company PCs Windows proxy settings
# would otherwise send even 127.0.0.1 traffic (with the text to translate) to the corporate proxy.
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


class EngineError(Exception):
    pass


def _check_local(url: str):
    host = (urlparse(url).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise EngineError(f"Refusing to send text to non-local host '{host}'. "
                          "The model server must run on this computer.")


NUM_CTX = 4096          # room for prompt + answer; fixed, because changing it makes Ollama reload the model


def answer_limit(text):
    """Most tokens the answer may use: plenty for a real translation, but stops a model that starts
    repeating itself (that can take minutes on a laptop)."""
    return min(NUM_CTX // 2, max(96, int(len(text) * 1.1) + 64))


def build_prompt(text, src, tgt, settings, matches, terms, rules=None, count=0):
    """Follows TranslateGemma's recommended layout (works for other models too), with memory
    matches, glossary and style rules added as context."""
    S, T = config.LANGS[src], config.LANGS[tgt]
    lines = [
        f"You are a professional {S} ({src}) to {T} ({tgt}) translator, specialising in {settings['domain']}.",
        f"Your goal is to accurately convey the meaning and nuances of the original {S} text "
        f"while adhering to {T} grammar, vocabulary, and cultural sensitivities.",
        f"Produce only the {T} translation, without any additional explanations or commentary.",
        "Keep numbers, dates, units, codes, well names and proper names exact.",
    ]
    if count:
        lines.append(f"The text is a numbered list of {count} separate short items (table cells, headings, lines). "
                     f"Translate each item on its own and answer with exactly {count} lines, each starting with "
                     "its number in square brackets, like [1], [2].")
    if TAG_RE.search(text):
        lines.append("The text contains formatting tags like <g1>...</g1>. Keep every tag, unchanged, "
                     "around the translated words they belong to.")
    style = settings.get("style_rules", {}).get(tgt, "").strip()
    if style:
        lines.append(f"Style for {T}: {style}")
    if terms:
        lines.append("Mandatory terminology (use exactly these translations):")
        for t in terms:
            extra = f"  (never use: {t['forbidden']})" if t.get("forbidden") else ""
            lines.append(f"- {t['source']} => {t['target']}{extra}")
    if rules:
        lines.append("Preferred wording learned from the translator's corrections (always follow):")
        for r in rules:
            lines.append(f"- write \"{r['right']}\", not \"{r['wrong']}\"")
    if matches:
        lines.append("Approved past translations of similar text. Follow their wording and style:")
        for m in matches:
            lines.append(f"{S}: {memory.strip_tags(m['source'])}\n{T}: {memory.strip_tags(m['target'])}")
    lines.append(f"Please translate the following {S} text into {T}:\n\n\n{text}")
    return "\n".join(lines)


def split_numbered(out, texts):
    """[1] ... [2] ... -> list of translations in order, or None when numbers are missing or extra."""
    out = THINK_RE.sub("", out or "")
    got = {}
    for m in re.finditer(r"^\s*\[(\d+)\][ \t]*(.*?)\s*(?=^\s*\[\d+\]|\Z)", out, re.M | re.S):
        n = int(m.group(1))
        if n in got:
            return None
        got[n] = " ".join(m.group(2).split())
    if sorted(got) != list(range(1, len(texts) + 1)) or not all(got.values()):
        return None
    return [clean_output(got[i + 1], texts[i]) for i in range(len(texts))]


def clean_output(out: str, source: str) -> str:
    out = THINK_RE.sub("", out or "").strip()
    # Some models echo a label line.
    out = re.sub(r"^(translation|перевод|bản dịch)\s*:\s*", "", out, flags=re.I).strip()
    if len(out) >= 2 and out[0] == out[-1] and out[0] in "\"'«" and source[:1] not in "\"'«":
        out = out[1:-1].strip()
    return out


def fix_tags(source: str, target: str) -> str:
    """If the model broke the formatting tags, drop them so the text keeps the main formatting."""
    want = sorted(TAG_RE.findall(source))
    got = sorted(TAG_RE.findall(target))
    if want == got:
        return target
    return TAG_RE.sub("", target)


class OllamaEngine:
    def __init__(self, settings=None):
        self.s = settings or config.load_settings()
        _check_local(self.s["ollama_url"])
        self._resolved = False

    def _post(self, path, payload, timeout):
        req = urllib.request.Request(self.s["ollama_url"].rstrip("/") + path,
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with LOCAL.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 407:
                raise EngineError("A network proxy intercepted the connection to the local model (error 407). "
                                  "Update the app; it now connects to Ollama directly.")
            raise EngineError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:300]}")
        except urllib.error.URLError as e:
            raise EngineError(f"Cannot reach Ollama at {self.s['ollama_url']} ({e.reason}). "
                              "Is the Ollama app running?")

    def models(self):
        req = urllib.request.Request(self.s["ollama_url"].rstrip("/") + "/api/tags")
        try:
            with LOCAL.open(req, timeout=5) as r:
                return [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
        except Exception as e:
            raise EngineError(f"Cannot reach Ollama at {self.s['ollama_url']}: {e}")

    def resolve_model(self):
        """If the chosen model is not installed, switch to an installed one (TranslateGemma first)
        and remember it, instead of failing with 'model not found'."""
        try:
            installed = self.models()
        except EngineError:
            return self.s["model"]          # server down: the real call will report it
        if not installed:
            raise EngineError("No model is installed in Ollama. In Terminal run: ollama pull translategemma:4b")
        want = self.s["model"]
        if want in installed or f"{want}:latest" in installed:
            return want
        prefs = ["translategemma:27b", "translategemma:12b", "translategemma:4b", "translategemma:latest"]
        pick = next((m for m in prefs if m in installed), None) or \
            next((m for m in installed if "translategemma" in m), None) or installed[0]
        self.s["model"] = pick
        saved = config.load_settings()
        saved["model"] = pick
        config.save_settings(saved)
        return pick

    def complete(self, prompt, limit=None):
        if not self._resolved:
            self.resolve_model()
            self._resolved = True
        opts = {"temperature": self.s["temperature"], "num_ctx": NUM_CTX}
        if limit:
            opts["num_predict"] = limit
        res = self._post("/api/chat", {
            "model": self.s["model"],
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "keep_alive": "30m",
            "options": opts,
        }, timeout=self.s["timeout_s"])
        return res.get("message", {}).get("content", "")

    def warm_up(self):
        """Load the translation model into memory now (e.g. while a scan is being read),
        so the first sentence doesn't wait for it. Errors are ignored: the real call reports them."""
        try:
            self.resolve_model()
            self._resolved = True
            self._post("/api/generate", {"model": self.s["model"], "prompt": "", "keep_alive": "30m",
                                         "options": {"num_ctx": NUM_CTX}}, timeout=self.s["timeout_s"])
        except Exception:
            pass

    def translate(self, text, src, tgt, matches=None, terms=None, rules=None):
        prompt = build_prompt(text, src, tgt, self.s, matches or [], terms or [], rules)
        out = clean_output(self.complete(prompt, answer_limit(text)), text)
        return fix_tags(text, out)

    def translate_many(self, texts, src, tgt, terms=None, rules=None):
        """Translate several short texts in one request (much faster on a laptop than one by one).
        Returns the list of translations, or None if the answer doesn't line up (then translate one by one)."""
        joined = "\n".join(f"[{i + 1}] {t}" for i, t in enumerate(texts))
        prompt = build_prompt(joined, src, tgt, self.s, [], terms or [], rules, count=len(texts))
        return split_numbered(self.complete(prompt, answer_limit(joined) + 8 * len(texts)), texts)


class MockEngine:
    """Offline stand-in used by tests: marks text instead of translating it."""

    def __init__(self, settings=None):
        self.s = settings or config.load_settings()
        self.prompts = []

    def translate(self, text, src, tgt, matches=None, terms=None, rules=None):
        self.prompts.append(build_prompt(text, src, tgt, self.s, matches or [], terms or [], rules))
        out = f"[{tgt}] {text}"
        for t in terms or []:
            out = re.sub(re.escape(t["source"]), t["target"], out, flags=re.I)
        return out


def get_engine(settings=None):
    s = settings or config.load_settings()
    if s.get("model") == "mock":
        return MockEngine(s)
    return OllamaEngine(s)
