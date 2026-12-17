#!/bin/bash
# One-time setup on macOS (needs internet ONCE). After this, the tool works fully offline.
set -e
cd "$(dirname "$0")"
# Start the local Ollama server if needed and wait until it answers (max ~30 s).
ensure_ollama() {
  curl -s -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && return 0
  if [ -d /Applications/Ollama.app ] || [ -d "$HOME/Applications/Ollama.app" ]; then
    open -a Ollama 2>/dev/null
  fi
  if ! curl -s -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && command -v ollama >/dev/null 2>&1; then
    OLLAMA_HOST=127.0.0.1:11434 nohup ollama serve > /tmp/ollama.log 2>&1 &
  fi
  for i in $(seq 1 30); do
    curl -s -m 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "!! Ollama did not start. Open the Ollama app (or run 'ollama serve' in another Terminal) and try again."
  return 1
}

echo "== Offline Translator setup =="

# 1. Python environment
PY=""
for c in python3.12 python3.11 python3 /opt/homebrew/bin/python3 "$HOME/miniconda3/bin/python3"; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10+ not found. Install it with: brew install python  (or from python.org), then run this again."
  exit 1
fi
echo "Using $($PY --version) at $(command -v $PY)"
"$PY" -m venv .venv
./.venv/bin/pip install --upgrade pip -q
./.venv/bin/pip install -r requirements.txt -q
echo "Python packages installed."
# App window (optional: without it the app opens in the browser instead)
./.venv/bin/pip install -q "pywebview>=5" || echo "!! Could not install the app-window package; the app will open in your browser."

# 2. OCR engine for scans (Tesseract with Vietnamese and Russian)
BREW=$(command -v brew || ls /opt/homebrew/bin/brew "$HOME/.homebrew/bin/brew" 2>/dev/null | head -1 || true)
if command -v tesseract >/dev/null 2>&1; then
  echo "Tesseract found: $(tesseract --version 2>&1 | head -1)"
else
  if [ -n "$BREW" ]; then
    echo "Installing Tesseract OCR with language packs…"
    "$BREW" install tesseract tesseract-lang
  else
    echo "!! Homebrew not found. Install Tesseract later with: brew install tesseract tesseract-lang"
  fi
fi
if command -v tesseract >/dev/null 2>&1; then
  ./update_ocr_models.sh || true
  for l in vie rus eng; do
    tesseract --list-langs 2>/dev/null | grep -qx "$l" && echo "  OCR language $l: OK" || echo "  !! OCR language $l missing (brew install tesseract-lang)"
  done
fi

# 3. Local model server (Ollama) and translation model
if command -v ollama >/dev/null 2>&1 || [ -d /Applications/Ollama.app ]; then
  OLLAMA=$(command -v ollama || echo /Applications/Ollama.app/Contents/Resources/ollama)
  RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
  if [ "$RAM_GB" -ge 16 ]; then MODEL="translategemma:12b"; else MODEL="translategemma:4b"; fi
  echo "This Mac has ${RAM_GB} GB RAM -> recommended model: $MODEL"
  read -r -p "Download $MODEL now (one time, needs internet)? [Y/n] " ans
  if [ "${ans:-Y}" != "n" ] && [ "${ans:-Y}" != "N" ]; then
    if ensure_ollama; then
      "$OLLAMA" pull "$MODEL" && {
        ./.venv/bin/python -c "from otranslate import config as c; s=c.load_settings(); s['model']='$MODEL'; c.save_settings(s)"
        echo "Model $MODEL ready."
      }
    fi
  fi
else
  echo "!! Ollama is not installed. Download it from https://ollama.com/download (Mac), open it once,"
  echo "   then run ./install.sh again to download the translation model."
fi

chmod +x start.sh make_app.sh update_ocr_models.sh "Offline Translator.command" 2>/dev/null || true
rm -f install_docling.sh
if ./.venv/bin/python -c "import docling" 2>/dev/null; then      # Docling is no longer used: free the space
  echo "==> Removing IBM Docling (no longer used by the app)…"
  ./.venv/bin/python -m pip uninstall -y -q docling docling-core docling-parse docling-ibm-models easyocr ocrmac \
    torch torchvision 2>/dev/null || true
fi
./make_app.sh
echo
echo "Done. Open 'Offline Translator' from Launchpad/Spotlight (or double-click 'Offline Translator.command')."
echo "Your work is stored in: ~/Library/Application Support/OfflineTranslator"
echo "Exported translations:   ~/Documents/Offline Translator"
