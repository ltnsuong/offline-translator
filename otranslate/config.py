"""Settings and paths.

Your data (translation memory, glossary, documents in progress, settings) lives in a fixed
application-data folder, separate from the program files, so it survives restarts and updates:
  macOS:   ~/Library/Application Support/OfflineTranslator
  Windows: %APPDATA%\\OfflineTranslator
Exported translations are also copied to  ~/Documents/Offline Translator/ ."""
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # program folder (code, tessdata)


def _app_data() -> Path:
    if os.environ.get("OTRANSLATE_HOME"):                # tests / portable mode
        return Path(os.environ["OTRANSLATE_HOME"]) / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "OfflineTranslator"
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "OfflineTranslator"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "OfflineTranslator"


def _exports() -> Path:
    if os.environ.get("OTRANSLATE_HOME"):
        return Path(os.environ["OTRANSLATE_HOME"]) / "exports"
    return Path.home() / "Documents" / "Offline Translator"


DATA = _app_data()
JOBS = DATA / "jobs"
DB_PATH = DATA / "translator.db"
SETTINGS_PATH = DATA / "settings.json"
LOG_PATH = DATA / "app.log"
EXPORTS = _exports()
OLD_DATA = ROOT / "data"                                   # where version 1 kept its data

VERSION = "26"                                             # shown in the menu bar
LANGS = {"vi": "Vietnamese", "en": "English", "ru": "Russian"}
TESS_LANG = {"vi": "vie", "en": "eng", "ru": "rus"}

DEFAULTS = {
    # Local Ollama server. Never point this at a remote host.
    "ollama_url": "http://127.0.0.1:11434",
    "model": "translategemma:12b",
    "temperature": 0.1,
    "timeout_s": 600,
    # OCR for scans: "auto"/"tesseract" = Tesseract with layout analysis; "vision" = AI vision model for every scan.
    "ocr_engine": "auto",
    "fix_accents": True,
    "vision_model": "",
    "vision_scope": "auto",      # auto: everything with a graphics card, only doubtful parts without
    # How many documents the model works on at the same time (1 is best on 8 GB RAM).
    "parallel_documents": 1,
    "fuzzy_threshold": 70,      # % similarity for a TM match to be shown to the model
    "auto_accept_100": True,    # 100% TM matches are used without calling the model
    "batch_short": True,        # translate short lines (table cells, headings) several per request
    "warm_up": True,            # load the translation model while a document is being read
    "max_examples": 3,          # TM matches given to the model per segment
    "domain": "oil and gas exploration and production (geology, drilling, reservoir engineering, contracts)",
    "style_rules": {
        "vi": "Use formal administrative Vietnamese. Keep units in SI. Use comma as decimal separator.",
        "en": "Use formal technical English (US spelling). Keep units in SI.",
        "ru": "Use formal technical Russian (официально-деловой стиль). Use comma as decimal separator.",
    },
}


_migrated = False


def ensure_dirs():
    global _migrated
    if not _migrated:
        _migrated = True
        # One-time move of data from the program folder (version 1) to the app-data folder.
        if OLD_DATA.exists() and OLD_DATA.resolve() != DATA.resolve() and not (DATA / "translator.db").exists():
            DATA.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(OLD_DATA, DATA, dirs_exist_ok=True)
    JOBS.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict:
    ensure_dirs()
    s = json.loads(json.dumps(DEFAULTS))
    if SETTINGS_PATH.exists():
        try:
            user = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(s.get(k), dict):
                    s[k].update(v)
                else:
                    s[k] = v
        except Exception:
            pass
    if s.get("ocr_engine") not in ("auto", "tesseract", "vision"):
        s["ocr_engine"] = "auto"           # e.g. "docling", which the app no longer uses
    return s


def save_settings(s: dict):
    ensure_dirs()
    SETTINGS_PATH.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
