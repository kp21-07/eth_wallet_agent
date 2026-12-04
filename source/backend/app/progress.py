"""Live progress of what each chat is doing right now, for the UI (GET /api/sessions/{sid}/progress).

pipeline.StepLog reports every step of a request here as well as to the terminal log, and
server.py reports the steps of a payment after review (wallet, on-chain check, mining). One run
per chat: the newest request or payment. In memory only; a finished request's steps are also
kept on its last reply ("how this was handled"), so they are saved and deleted with the chat.
Each signing attempt's steps are added to that same trail on the payment card (server.py,
_merge_payment_trail): one trail per request.

Details are the StepLog texts: counts, function names, verdicts and timings, never the request
text or real addresses (redact_for_log runs again as a safety net). Quotes of the input that the
judge marked as unsafe are left out: the chat shows them in the untrusted-content box.
"""

from __future__ import annotations

import copy
import threading
import time

from .privacy import redact_for_log

# Step name (as used by StepLog / server.py) -> what the user reads.
LABELS = {
    "queue": "Waiting: another request is using the local model",
    "request": "Request received",
    "secrets": "Checking your message for keys or seed phrases",
    "fetch": "Reading the page you linked (untrusted)",
    "external": "Looking for linked pages and files",
    "redact": "Hiding addresses behind placeholders",
    "judge": "Safety check",
    "explain": "Marking the unsafe part",
    "explaining": "Answering your question",
    "agent": "Model is working out what you want",
    "validate": "Checking the model's plan",
    "clarify": "Asking you for missing details",
    "execute": "Reading from the node / preparing the transaction",
    "approval": "Ready for your review",
    "fill": "Applying your answers",
    "contacts": "Checking contacts",
    "accounts": "Adding your account",
    "checks": "Approval layer re-checked the payment",
    "wallet": "Waiting for you to sign in MetaMask",
    "verify": "Checking the sent transaction matches what you authorised",
    "mine": "Waiting for the transaction to be mined",
    "error": "Stopped",
}
HIDDEN = {"unsafe"}  # quotes of the input; shown in the untrusted-content box instead

# running = in progress · done · failed · waiting = stopped without a result yet (e.g. not mined in time)
STATES = {"running", "done", "failed", "waiting"}


class ProgressBoard:
    def __init__(self):
        self._lock = threading.Lock()
        self._runs: dict[str, dict] = {}

    def start(self, sid: str, kind: str, **info) -> None:
        """A new run for this chat ("request" or "payment"); replaces the previous one."""
        with self._lock:
            self._runs[sid] = {"kind": kind, "state": "running", "started": time.time(), "ended": None,
                               "steps": [], **info}

    def step(self, sid: str, name: str, state: str, detail: str = "") -> None:
        """Report a step: "running" starts it, "done" / "failed" / "waiting" ends it,
        "note" adds a line to it. Ignored when no run is going on for this chat (e.g. the CLI)."""
        if name in HIDDEN:
            return
        detail = redact_for_log(detail)[:200]
        with self._lock:
            run = self._runs.get(sid)
            if run is None or run["state"] != "running":
                return
            now, steps = time.time(), run["steps"]
            current = next((s for s in reversed(steps) if s["name"] == name and s["state"] == "running"), None)
            if state == "note":
                target = current or (steps[-1] if steps else None)
                if target is not None and detail:
                    target["notes"].append(detail)
                return
            if current is None:
                # A new step ends the one still running, e.g. "request received" or "queue".
                for s in steps:
                    if s["state"] == "running":
                        s["state"], s["seconds"] = "done", round(now - s["t"], 1)
                current = {"name": name, "label": LABELS.get(name, name), "state": "running",
                           "detail": "", "notes": [], "t": now, "seconds": None}
                steps.append(current)
            current["detail"] = detail or current["detail"]
            if state != "running":
                current["state"], current["seconds"] = state, round(now - current["t"], 1)

    def fail(self, sid: str, reason: str) -> None:
        """The step in progress failed for this reason (the error the user is shown)."""
        with self._lock:
            run = self._runs.get(sid)
            running = run and next((s["name"] for s in reversed(run["steps"]) if s["state"] == "running"), None)
        self.step(sid, running or "error", "failed", reason)

    def finish(self, sid: str, state: str) -> None:
        """End the run ("done" or "failed"); a step still running ends the same way."""
        with self._lock:
            run = self._runs.get(sid)
            if run is None or run["state"] != "running":
                return
            now = time.time()
            for s in run["steps"]:
                if s["state"] == "running":
                    s["state"], s["seconds"] = ("failed" if state == "failed" else "done"), round(now - s["t"], 1)
            run["state"], run["ended"] = state, now

    def get(self, sid: str) -> dict | None:
        """The run as the UI sees it: running steps and the run carry their time so far."""
        with self._lock:
            run = copy.deepcopy(self._runs.get(sid))
        if run is None:
            return None
        now = time.time()
        for s in run["steps"]:
            if s["seconds"] is None:
                s["seconds"] = round(now - s["t"], 1)
            del s["t"]
        run["seconds"] = round((run["ended"] or now) - run["started"], 1)
        return run

    def trail(self, sid: str) -> dict | None:
        """A finished run, compact, to keep on the chat message it produced."""
        run = self.get(sid)
        if run is None or run["state"] == "running":
            return None
        return {"state": run["state"], "seconds": run["seconds"], "steps": run["steps"]}

    def take_trail(self, sid: str, proposal: str) -> dict | None:
        """A finished signing attempt for this proposal, handed out once: its steps are added to
        the payment card's trail, and a repeated call must not add them a second time."""
        with self._lock:
            run = self._runs.get(sid)
            if (run is None or run["kind"] != "payment" or run.get("proposal") != proposal
                    or run["state"] == "running" or run.get("taken")):
                return None
            run["taken"] = True
        return self.trail(sid)

    def clear(self, sid: str) -> None:
        with self._lock:
            self._runs.pop(sid, None)


board = ProgressBoard()
