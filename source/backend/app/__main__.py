"""Start SAWAL with one command:   make app   (or, without make:  cd source/backend && uv run python -m app)

Run `make setup` once first (Python packages, the built UI). Then this:
  1. checks the UI is built and the port is free
  2. Ollama: uses it if it answers; else starts `ollama serve` (with OLLAMA_NUM_PARALLEL=2, so the
     safety check and the assistant each keep their prompt cached); if a model isn't downloaded,
     asks before pulling it (several GB)
  3. the chain node: uses it if it answers; else, for a local RPC_URL, starts anvil with the saved
     chain state (.anvil/state.json, the same file as `make run-anvil`). On anvil, makes sure the
     test exchange and its tokens are deployed (app/exchange_setup.py), so swaps work; if that
     fails the app still starts, with a warning (only swaps are affected)
  4. starts the backend on 127.0.0.1 only, which also serves the UI, and opens the browser
     (NO_BROWSER=1: just print the address). The loading screen covers the model warm-up.
Ctrl+C stops the backend, then whatever this started (anvil gets SIGINT so it saves its state).
Nothing that was already running is stopped.

Environment: PORT (default 8000), NO_BROWSER=1, ANVIL_STATE, plus everything in config.py
(OLLAMA_URL, RPC_URL, AGENT_MODEL, JUDGE_MODEL, ...).
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import urlsplit

import requests

from .config import Config, move_old_data_dir
from .networks import safe_url

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BACKEND)
UI_INDEX = os.path.join(ROOT, "frontend", "dist", "index.html")
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8000"))
ANVIL_STATE = os.environ.get("ANVIL_STATE", os.path.join(ROOT, ".anvil", "state.json"))
# Helper logs (ollama.log, anvil.log) go next to the database in use (~/.sawal/ by default).
LOG_DIR = os.path.dirname(Config.data_db) if Config.data_db else os.path.expanduser("~/.sawal")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

started: list[tuple[str, subprocess.Popen, int]] = []  # (name, process, signal that stops it cleanly)


class Stop(Exception):
    """A check failed: the message says what, `fix` says what to do."""

    def __init__(self, message: str, fix: str | None = None):
        super().__init__(message)
        self.fix = fix


def say(message: str) -> None:
    print(f"sawal ▸ {message.replace(os.path.expanduser("~"), "~")}", flush=True)


def is_local(url: str) -> bool:
    return (urlsplit(url).hostname or "") in LOCAL_HOSTS


def _get(url: str, timeout: float = 2) -> requests.Response | None:
    try:
        r = requests.get(url, timeout=timeout)
        return r if r.ok else None
    except requests.RequestException:
        return None


def _wait(check, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.5)
    return False


def _start(name: str, args: list[str], log_name: str, stop_signal: int, env: dict | None = None) -> None:
    """Start a helper in its own process group: Ctrl+C in the terminal reaches only this launcher,
    which then stops the helpers in order (the backend first)."""
    os.makedirs(LOG_DIR, exist_ok=True)
    log = open(os.path.join(LOG_DIR, log_name), "ab")
    kwargs = {"start_new_session": True} if os.name != "nt" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env or os.environ.copy(), **kwargs)
    started.append((name, process, stop_signal))


def stop_started() -> None:
    for name, process, stop_signal in reversed(started):
        if process.poll() is not None:
            continue
        say(f"stopping {name} …")
        try:
            process.send_signal(stop_signal)
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
        except OSError:
            pass
    started.clear()


# ── checks ──────────────────────────────────────────────────────────────────

def check_ui() -> None:
    if not os.path.isfile(UI_INDEX):
        raise Stop("the UI isn't built yet", "make setup")


def check_port() -> None:
    """Is the port free? SO_REUSEADDR as uvicorn uses it: connections of a server that just stopped
    (TIME_WAIT, about a minute) don't count, only something actually listening there does."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, PORT))
        except OSError:
            url = f"http://{HOST}:{PORT}"
            health = _get(f"{url}/api/health")
            if health is not None and "models" in (health.json() if health.headers.get(
                    "content-type", "").startswith("application/json") else {}):
                raise Stop(f"SAWAL is already running at {url}",
                           f"open {url} — or stop that one first (Ctrl+C where it runs, or close `make run-server`)") from None
            raise Stop(f"port {PORT} is already in use by another program",
                       f"stop it (see: ss -ltnp | grep :{PORT}), or use another port: PORT={PORT + 1} make app") from None


def _full_name(model: str) -> str:
    return model if ":" in model else model + ":latest"


def ensure_ollama() -> None:
    url = Config.ollama_url.rstrip("/")
    if _get(f"{url}/api/version"):
        say(f"Ollama is running at {url}")
    elif is_local(url) and shutil.which("ollama"):
        say("Ollama isn't running: starting `ollama serve` (OLLAMA_NUM_PARALLEL=2) …")
        env = {**os.environ, "OLLAMA_NUM_PARALLEL": "2", "OLLAMA_HOST": urlsplit(url).netloc or "127.0.0.1:11434"}
        _start("Ollama", ["ollama", "serve"], "ollama.log", signal.SIGTERM, env)
        if not _wait(lambda: _get(f"{url}/api/version"), 30):
            raise Stop(f"Ollama didn't start (see {os.path.join(LOG_DIR, 'ollama.log')})", "start it yourself: ollama serve")
        say("Ollama started")
    elif is_local(url):
        raise Stop(f"Ollama isn't installed or running at {url}", "install it from https://ollama.com, then: ollama serve")
    else:
        raise Stop(f"Ollama isn't answering at {url} (OLLAMA_URL)", "check that machine, or unset OLLAMA_URL")

    tags = _get(f"{url}/api/tags", timeout=5)
    installed = {_full_name(m.get("name", "")) for m in (tags.json().get("models", []) if tags else [])}
    for model in dict.fromkeys([Config.agent_model, Config.judge_model]):
        if _full_name(model) in installed:
            continue
        if not sys.stdin.isatty():
            raise Stop(f"the model {model} isn't downloaded", f"ollama pull {model}")
        answer = input(f"sawal ▸ the model {model} isn't downloaded. Download it now (several GB)? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            raise Stop(f"the model {model} is needed", f"ollama pull {model}")
        if subprocess.run(["ollama", "pull", model]).returncode != 0:
            raise Stop(f"downloading {model} failed", f"ollama pull {model}")


def _shown(path: str) -> str:
    """A path inside the repo relative to it (.anvil/state.json), anything else as given."""
    rel = os.path.relpath(path, ROOT)
    return path if rel.startswith("..") else rel


def _chain_id(rpc: str) -> int | None:
    try:
        r = requests.post(rpc, json={"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}, timeout=2)
        return int(r.json()["result"], 16)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def ensure_node() -> None:
    rpc = Config.rpc_url
    shown = safe_url(rpc)  # host only: a provider URL can carry an API key
    chain = _chain_id(rpc)
    if chain is not None:
        say(f"chain node at {shown} (chain id {chain})")
        return
    if is_local(rpc) and shutil.which("anvil"):
        port = str(urlsplit(rpc).port or 8545)
        os.makedirs(os.path.dirname(ANVIL_STATE), exist_ok=True)
        resuming = os.path.isfile(ANVIL_STATE)
        say(("resuming the local chain from " if resuming else "starting a NEW local chain, saved to ")
            + _shown(ANVIL_STATE) + " …")
        # SIGINT: anvil saves its state on Ctrl+C (MetaMask's nonces stay valid next time)
        _start("anvil", ["anvil", "--port", port, "--state", ANVIL_STATE], "anvil.log", signal.SIGINT)
        if not _wait(lambda: _chain_id(rpc) is not None, 20):
            raise Stop(f"anvil didn't start (see {os.path.join(LOG_DIR, 'anvil.log')})", "make run-anvil")
        say(f"local chain running at {shown}")
    elif is_local(rpc):
        raise Stop(f"no chain node at {shown}", "install Foundry (anvil): https://getfoundry.sh, or set RPC_URL")
    else:
        say(f"warning: the node at {shown} isn't answering: the app starts, but balances and payments "
            "won't work until it does")


def ensure_exchange() -> None:
    """On anvil: deploy the test exchange if it isn't there yet. Never stops the app: plain ETH
    payments work without it, so a problem is only a warning with its fix."""
    rpc = Config.rpc_url
    if _chain_id(rpc) != 31337:
        return  # another chain: swaps use its own token list (app/chains/<chain id>.json), if any
    from .exchange_setup import SetupError, ensure  # noqa: PLC0415  (imports web3)
    try:
        say(ensure(rpc))
    except SetupError as e:
        say(f"warning: token swaps won't work: {e}" + (f" (fix: {e.fix})" if e.fix else ""))
    except Exception as e:  # noqa: BLE001  (node hiccup, ...)
        say(f"warning: token swaps won't work: {type(e).__name__}: {e} (fix: make deploy-exchange)")


def open_when_ready(url: str) -> None:
    """Once the backend answers, print the address and open it (the loading screen covers the
    model warm-up, which can take minutes on a cold start)."""
    if not _wait(lambda: _get(f"{url}/api/health"), 60):
        return
    say(f"open {url}   (Ctrl+C here stops everything)")
    if os.environ.get("NO_BROWSER") not in ("1", "true", "yes"):
        webbrowser.open(url)


# ── main ────────────────────────────────────────────────────────────────────

def main() -> int:
    say("starting SAWAL (Secure AI Wallet Access Layer)")
    moved = move_old_data_dir()  # before anything is written to ~/.sawal (see config.py)
    if moved:
        say(moved)
    try:
        check_ui()
        check_port()
        ensure_ollama()
        ensure_node()
        ensure_exchange()
        url = f"http://{HOST}:{PORT}"
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()

        import uvicorn  # noqa: PLC0415  (after the checks: importing the server opens the database)

        uvicorn.Server(uvicorn.Config("app.server:app", host=HOST, port=PORT, log_level="info")).run()
        return 0
    except Stop as e:
        say(f"can't start: {e}")
        if e.fix:
            say(f"fix: {e.fix}")
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        stop_started()
        say("stopped")


if __name__ == "__main__":
    sys.exit(main())
