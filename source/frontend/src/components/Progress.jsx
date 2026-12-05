// =====================================================================
//  Progress.jsx  —  live steps of a request or payment (GET /progress, see api.js)
// =====================================================================
//
//    LiveProgress  — while the chat waits: one line, "<current step> · 5 steps · 12s", gently
//                    changing colour; click it for every step so far
//    Handled       — the same line once finished: "how this was handled · 9 steps · 31s"; while
//                    the request still continues from that card, where it stands (trailStage)
//    StepList      — the steps themselves (also used on the review & sign screen)
//  Colours as elsewhere: green done, amber in progress / waiting, red failed.
//  Times are whole seconds; with the 0.5 s polling the live one ticks once a second.
// =====================================================================

import { useState } from "react";
import { AlertIcon, CheckIcon, ChevronIcon, Dot, XIcon } from "./Icons.jsx";

function time(value) {
  return value < 1 ? "<1s" : Math.floor(value) + "s";
}

function stepCount(steps) {
  return steps.length + (steps.length === 1 ? " step" : " steps");
}

function StateIcon({ state }) {
  if (state === "done") return <CheckIcon className="text-green" />;
  if (state === "failed") return <XIcon className="text-red" />;
  if (state === "waiting") return <AlertIcon className="text-amber" />;
  return (
    <span className="flex w-[1em] justify-center">
      <Dot className="bg-amber" />
    </span>
  );
}

export function StepList({ steps }) {
  return (
    <ul className="flex flex-col gap-1.5 text-[13px]">
      {steps.map((step, i) => (
        <li key={i} className="flex items-start gap-2">
          <span className="mt-0.5 flex items-center self-stretch">
            <StateIcon state={step.state} />
          </span>
          <span className="min-w-0 flex-1 wrap-anywhere">
            <span className={step.state === "running" ? "animate-glow" : "text-muted"}>{step.label}</span>
            {step.detail && <span className="text-muted"> · {step.detail}</span>}
            {step.notes.map((note, j) => (
              <span key={j} className="block text-xs text-amber">
                {note}
              </span>
            ))}
          </span>
          <span className="shrink-0 text-xs text-muted">{time(step.seconds)}</span>
        </li>
      ))}
    </ul>
  );
}

// One expandable line under a message; `text` is the line, `glow` while work is going on.
function TrailLine({ text, steps, glow = false, children }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="-mt-3 text-xs text-muted">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className={"flex items-center gap-1 text-left " + (glow ? "animate-glow" : "hover:text-text")}
      >
        <ChevronIcon className={"transition-transform " + (open ? "rotate-90" : "")} />
        {text}
        {children}
      </button>
      {open && steps.length > 0 && (
        <div className="mt-2 rounded-md border border-line bg-panel px-4 py-2.5 text-sm">
          <StepList steps={steps} />
        </div>
      )}
    </div>
  );
}

// `run` = the latest GET /progress answer for this request (null until the first one arrives).
export function LiveProgress({ run }) {
  const steps = run ? run.steps : [];
  const current = [...steps].reverse().find((s) => s.state === "running") || steps[steps.length - 1];
  const text = (current ? current.label : "starting") + " · " + stepCount(steps) + " · " + time(run?.seconds || 0);
  return <TrailLine text={text} steps={steps} glow />;
}

// Where a request stands on the card it ended on. "how this was handled" only once it has
// really finished; a card the request still continues from gets its own label:
//   payment not signed yet          -> "yet to be signed" (a rejected attempt doesn't stop it)
//   payment broadcast, not mined    -> "waiting for the chain"
//   form waiting for your answer    -> "waiting for your answer"
//   form answered                   -> "continued below" (its steps carry on in the next card)
export function trailStage(message) {
  if (message.type === "proposal") {
    if ([undefined, "pending", "authorised"].includes(message.status)) return "yet to be signed";
    if (message.status === "submitted") return "waiting for the chain";
  }
  if (message.type === "clarify") {
    if ([undefined, "open", "answering"].includes(message.status)) return "waiting for your answer";
    if (message.status === "answered") return "continued below";
  }
  return null; // finished: confirmed, failed, cancelled, blocked, a reply, an expired form
}

// `trail` = message.handled: { state, seconds, steps }. `stage` = trailStage(message).
export function Handled({ trail, stage = null }) {
  const label = stage || "how this was handled";
  return (
    <TrailLine text={label + " · " + stepCount(trail.steps) + " · " + time(trail.seconds)} steps={trail.steps}>
      {!stage && trail.state === "failed" && <span className="text-red"> · stopped</span>}
    </TrailLine>
  );
}
