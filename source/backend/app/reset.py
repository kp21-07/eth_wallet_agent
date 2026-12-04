"""Delete SAWAL's saved data and start fresh:   make reset-data   (= uv run python -m app.reset)

Deletes, after you type "delete":
  the database (Config.data_db, ~/.sawal/sawal.db, and its -wal / -shm files): chats, payments and
  the spending history behind the daily limits, your accounts, contacts, the audit log, settings
  the signed limits (Config.policy_file, ~/.sawal/policy.json)
Not touched: the local chain (make reset-anvil), MetaMask, Ollama and its models, the helper logs.
Refused while a SAWAL backend is running (it has the database open). `--yes` skips the question
(for scripts); nothing is deleted when not run from a terminal without it.
"""

from __future__ import annotations

import os
import sys

import requests

from .config import Config

PORT = int(os.environ.get("PORT", "8000"))


def files_to_delete() -> list[str]:
    paths = []
    if Config.data_db:
        paths += [Config.data_db + suffix for suffix in ("", "-wal", "-shm")]
    if Config.policy_file:
        paths.append(Config.policy_file)
    return [p for p in paths if os.path.isfile(p)]


def backend_running(port: int = PORT) -> bool:
    try:
        return requests.get(f"http://127.0.0.1:{port}/api/health", timeout=1).ok
    except requests.RequestException:
        return False


def _size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{n / 1000:.0f} KB" if n >= 1000 else f"{n} B"


def main(argv: list[str] | None = None, ask=input) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not Config.data_db and not Config.policy_file:
        print("sawal ▸ nothing to reset: DATA_DB and POLICY_FILE are empty (everything is kept in memory)")
        return 0
    if backend_running():
        print(f"sawal ▸ a SAWAL backend is running on port {PORT}: stop it first (Ctrl+C where `make app` or "
              "`make run-server` runs), then run this again")
        return 1
    paths = files_to_delete()
    if not paths:
        print("sawal ▸ nothing to reset: no saved data found")
        return 0
    print("sawal ▸ this deletes SAWAL's saved data:")
    for p in paths:
        print(f"           {p.replace(os.path.expanduser("~"), "~")}  ({_size(os.path.getsize(p))})")
    print("         = all chats, payments and the spending history behind the daily limits, your accounts,\n"
          "           contacts, the audit log, settings and the signed limits. The app starts on its\n"
          "           first-run screen again. Not touched: the local chain (make reset-anvil) and MetaMask.")
    if "--yes" not in argv:
        if not sys.stdin.isatty() and ask is input:
            print("sawal ▸ not a terminal: nothing deleted (run it yourself, or add --yes)")
            return 1
        if ask("sawal ▸ type delete to confirm: ").strip().lower() != "delete":
            print("sawal ▸ cancelled: nothing deleted")
            return 1
    for p in paths:
        os.remove(p)
    print(f"sawal ▸ deleted {len(paths)} file(s). Next start: a fresh database and the first-run screen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
