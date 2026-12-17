"""Desktop app: runs the translator in its own window (no Terminal, no browser tab).

- Only one copy runs: opening the app again just shows the window.
- Starts the local Ollama server if it is not running.
- Resumes any document that was being read or translated when the app or computer was shut down.
- Closing the window stops the app; your work is already saved and continues next time."""
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import config

PORT = 8765
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never via a proxy


def _url(port):
    return f"http://127.0.0.1:{port}"


def _ours_running(port):
    try:
        with LOCAL.open(_url(port) + "/api/ping", timeout=1.5) as r:
            return json.loads(r.read().decode()).get("app") == "offline-translator"
    except Exception:
        return False


def _port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _ollama_up(url):
    try:
        LOCAL.open(url.rstrip("/") + "/api/tags", timeout=2)
        return True
    except Exception:
        return False


def ensure_ollama():
    """Start the local model server in the background if needed (never waits on the UI)."""
    url = config.load_settings()["ollama_url"]
    if _ollama_up(url):
        return
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434")
    try:
        if sys.platform == "darwin":
            for app in ("/Applications/Ollama.app", os.path.expanduser("~/Applications/Ollama.app")):
                if os.path.isdir(app):
                    subprocess.Popen(["open", "-g", "-a", app])
                    break
            else:
                exe = shutil.which("ollama") or next((p for p in ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama")
                                                     if os.path.exists(p)), None)
                if exe:
                    subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
        elif sys.platform.startswith("win"):
            local = os.environ.get("LOCALAPPDATA", "")
            app = os.path.join(local, "Programs", "Ollama", "ollama app.exe")
            exe = os.path.join(local, "Programs", "Ollama", "ollama.exe")
            if os.path.exists(app):
                subprocess.Popen([app], creationflags=0x08000000)          # CREATE_NO_WINDOW
            elif os.path.exists(exe) or shutil.which("ollama"):
                subprocess.Popen([exe if os.path.exists(exe) else "ollama", "serve"], env=env,
                                 creationflags=0x08000000)
        else:
            if shutil.which("ollama"):
                subprocess.Popen(["ollama", "serve"], env=env, start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        logging.warning("Could not start Ollama: %s", e)


def _serve(port):
    from werkzeug.serving import make_server
    from .app import app
    srv = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _log_to_file():
    """Everything goes to app.log in the data folder (as well as the console window), including
    errors in background work and hard crashes, so a stopped app can always be explained."""
    import faulthandler
    import threading
    config.ensure_dirs()
    try:                                             # keep the log small: start over past 5 MB
        if config.LOG_PATH.exists() and config.LOG_PATH.stat().st_size > 5_000_000:
            config.LOG_PATH.replace(config.LOG_PATH.with_suffix(".old.log"))
    except OSError:
        pass
    f = open(config.LOG_PATH, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None or not sys.stdout.isatty():
        sys.stdout = sys.stderr = f
    handlers = [logging.StreamHandler(f)]
    if sys.stderr is not f and sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    faulthandler.enable(file=f)                      # a crash inside OCR/PDF libraries is written down
    threading.excepthook = lambda a: logging.error("Error in background work (%s)", a.thread.name if a.thread else "",
                                                   exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    logging.info("Offline Translator starting")


def _no_proxy_for_local():
    for k in ("NO_PROXY", "no_proxy"):
        cur = os.environ.get(k, "")
        add = [h for h in ("127.0.0.1", "localhost", "::1") if h not in cur]
        os.environ[k] = ",".join([c for c in [cur] + add if c])


def main():
    _no_proxy_for_local()
    _log_to_file()
    port = PORT
    if _ours_running(port):
        # Already running: just show it.
        _show(_url(port), already_running=True)
        return
    while not _port_free(port):
        port += 1
    threading.Thread(target=ensure_ollama, daemon=True).start()
    srv = _serve(port)
    for _ in range(50):
        if _ours_running(port):
            break
        time.sleep(0.1)
    from . import project
    resumed = project.resume_interrupted()
    if resumed:
        logging.info("Resumed %d interrupted job(s)", len(resumed))
    print(f"Offline Translator running at {_url(port)}", flush=True)
    _show(_url(port))
    srv.shutdown()


def _show(url, already_running=False):
    try:
        import webview
    except Exception:
        webview = None
    if webview is None:
        webbrowser.open(url)
        if not already_running:
            # No app window available: keep serving until the process is stopped.
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
        return
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception:
        pass
    webview.create_window("Offline Translator", url, width=1440, height=920, min_size=(900, 600),
                          confirm_close=not already_running, text_select=True)
    webview.start()


if __name__ == "__main__":
    main()
