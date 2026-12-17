#!/bin/bash
# Starts the translator on http://127.0.0.1:8765 and opens it in the browser.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Run ./install.sh first."; exit 1
fi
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
# Make sure the local model server is running (it only listens on this Mac).
ensure_ollama || true
exec ./.venv/bin/python -m otranslate.desktop "$@"
