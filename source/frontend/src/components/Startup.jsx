// =====================================================================
//  Startup.jsx  —  loading screen until the backend is up and the local models are loaded
// =====================================================================
//
//  Polls GET /api/health every second:
//    no answer        "starting the backend…"   (after 15 s: how to start it)
//    models warming   "loading the AI models…"  with a timer and the backend's steps. Once the
//                     model is in memory, "continue anyway" opens the app; the first message then
//                     waits for the rest (reading ~8k tokens of instructions: minutes on a CPU).
//    models failed    the problem + the command that fixes it, "try again" / "continue anyway"
//  Calls onReady() once the models are ready (or the user continues anyway).
// =====================================================================

import Logo from "./Logo.jsx";
import { useEffect, useRef, useState } from "react";
import { getHealth, retryStartup } from "../api.js";
import { AlertIcon } from "./Icons.jsx";
import { StepList } from "./Progress.jsx";

const POLL_MS = 1000;

function clock(seconds) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

export default function Startup({ onReady }) {
  const [health, setHealth] = useState(null); // last GET /api/health answer
  const [unreachableFor, setUnreachableFor] = useState(0); // seconds without an answer
  const [retrying, setRetrying] = useState(false);
  const firstTry = useRef(Date.now());

  useEffect(() => {
    let stopped = false;
    let timer = null;

    async function poll() {
      try {
        const body = await getHealth();
        if (stopped) return;
        setHealth(body);
        if (body.ready) {
          onReady();
          return;
        }
      } catch {
        if (stopped) return;
        setHealth(null);
        setUnreachableFor(Math.round((Date.now() - firstTry.current) / 1000));
      }
      timer = setTimeout(poll, POLL_MS);
    }

    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [onReady]);

  async function retry() {
    setRetrying(true);
    try {
      setHealth(await retryStartup());
    } catch {
      setHealth(null);
    } finally {
      setRetrying(false);
    }
  }

  const failed = health && health.models === "failed";
  const warming = health && health.models === "warming";

  return (
    <main className="flex h-screen items-center justify-center px-4">
      <div className="flex w-full max-w-md flex-col gap-5 rounded-md border border-line bg-panel p-6">
        <div>
          <Logo />
        </div>

        {!health && (
          <Step title="starting the backend…">
            {unreachableFor >= 15 && (
              <p className="text-xs text-muted">
                Still no answer from the backend. Is it running? Start it with{" "}
                <code className="text-text">make run-server</code>.
              </p>
            )}
          </Step>
        )}

        {warming && (
          <Step title="loading the AI models…" time={clock(health.seconds)}>
            {health.steps && health.steps.length > 0 && (
              <div className="rounded border border-line bg-bg px-3 py-2">
                <StepList steps={health.steps} />
              </div>
            )}
            <p className="text-xs text-muted">
              Assistant <span className="text-text">{health.agent_model}</span> and safety check{" "}
              <span className="text-text">{health.judge_model}</span> run on this machine. After the model was
              unloaded, reading the assistant's instructions takes a few minutes on a CPU; later starts take seconds.
            </p>
            {health.model_loaded && (
              <p className="text-xs text-muted">
                <button onClick={onReady} className="text-text underline hover:text-green">
                  continue anyway
                </button>{" "}
                — the app works now; your first message waits until this is done.
              </p>
            )}
          </Step>
        )}

        {failed && (
          <div className="flex flex-col gap-3">
            <div className="flex items-start gap-2 text-amber">
              <AlertIcon className="mt-0.5" />
              <span>the AI models could not be loaded: {health.problem}</span>
            </div>
            <div className="text-xs text-muted">
              Fix it, then try again:
              <pre className="mt-1 overflow-x-auto rounded bg-bg px-3 py-2 text-text">{health.fix}</pre>
            </div>
            <div className="flex items-center gap-4">
              <button
                onClick={retry}
                disabled={retrying}
                className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
              >
                {retrying ? "trying…" : "try again"}
              </button>
              <button onClick={onReady} className="text-muted hover:text-text">
                continue anyway
              </button>
            </div>
            <p className="text-xs text-muted">Without the models the chat can't answer, but settings and history work.</p>
          </div>
        )}
      </div>
    </main>
  );
}

// One waiting step: a title, an elapsed time, a moving bar, and an optional note.
function Step({ title, time, children }) {
  return (
    <div className="flex flex-col gap-3" role="status" aria-live="polite">
      <div className="flex items-baseline justify-between gap-3">
        <span>{title}</span>
        {time && <span className="text-xs tabular-nums text-muted">{time}</span>}
      </div>
      <div className="h-1 overflow-hidden rounded bg-line">
        <div className="h-full w-1/3 animate-[startup-slide_1.4s_ease-in-out_infinite] rounded bg-green motion-reduce:animate-none" />
      </div>
      {children}
    </div>
  );
}
