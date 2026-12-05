// =====================================================================
//  Fields.jsx  —  small form pieces shared by the settings page (Settings.jsx, Accounts.jsx, …)
// =====================================================================

import { useState } from "react";
import { CheckIcon, XIcon, TrashIcon, ChevronIcon, InfoIcon } from "./Icons.jsx";

export function Status({ status }) {
  return (
    <span className={"flex items-center gap-2 " + (status.ok ? "text-green" : "text-red")}>
      {status.ok ? <CheckIcon /> : <XIcon />} {status.text}
    </span>
  );
}

// Every entry box on the settings page has this width and keeps its unit INSIDE the box, so the
// boxes line up on the right whether or not a row has a unit.
//   [ 0.10        ETH ]   [ 8k            ▾ ]   [ 6000      chars ]
export function Box({ unit, children }) {
  return (
    <span className="flex w-48 shrink-0 items-center gap-2 rounded border border-line bg-bg px-3 py-1.5 focus-within:border-muted">
      {children}
      {unit && <span className="shrink-0 text-xs text-muted">{unit}</span>}
    </span>
  );
}

// Classes for an <input> / <select> inside a Box (the Box draws the border).
export const boxed = "w-full min-w-0 bg-transparent outline-none";

// "label ........ [ 0.10 ETH ]"
export function EthField({ label, value, onChange }) {
  return (
    <label className="flex items-center justify-between gap-4">
      <span>{label}</span>
      <Box unit="ETH">
        <input value={value} onChange={(event) => onChange(event.target.value)} inputMode="decimal" className={boxed} />
      </Box>
    </label>
  );
}

// A small ⓘ next to a label; its text shows on hover or keyboard focus, so the page isn't a wall
// of explanations. Several lines can be passed as an array (empty ones are skipped).
export function Hint({ text }) {
  const lines = (Array.isArray(text) ? text : [text]).filter(Boolean);
  if (lines.length === 0) return null;
  return (
    <span
      tabIndex={0}
      aria-label={lines.join(". ")}
      onClick={(event) => event.preventDefault()} // inside a <label>: don't toggle the checkbox
      className="group relative ml-1.5 inline-flex cursor-help align-middle text-muted outline-none hover:text-text focus:text-text"
    >
      <InfoIcon />
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-0 z-20 mb-1.5 hidden w-max max-w-72 flex-col gap-0.5 rounded border border-line bg-panel px-2.5 py-1.5 text-xs font-normal tracking-normal text-text normal-case shadow-lg group-hover:flex group-focus:flex"
      >
        {lines.map((line) => (
          <span key={line}>{line}</span>
        ))}
      </span>
    </span>
  );
}

// "label ⓘ .............. [✓]"   (the hint shows on hover)
export function Toggle({ label, hint, checked, onChange, disabled }) {
  return (
    <label
      className={
        "flex items-center justify-between gap-4 " + (disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer")
      }
    >
      <span>
        {label}
        <Hint text={hint} />
      </span>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange && onChange(event.target.checked)}
        className={"h-4 w-4 accent-green " + (disabled ? "cursor-not-allowed" : "cursor-pointer")}
      />
    </label>
  );
}

// Trash icon that asks once more ("remove? yes no") before calling onRemove.
// Stops the click so a clickable row behind it doesn't open.
export function RemoveButton({ onRemove, what = "remove" }) {
  const [confirming, setConfirming] = useState(false);
  const stop = (fn) => (event) => {
    event.stopPropagation();
    fn();
  };
  if (confirming) {
    return (
      <span className="flex shrink-0 items-center gap-3" onClick={(event) => event.stopPropagation()}>
        <span className="text-red">remove?</span>
        <button type="button" onClick={stop(onRemove)} className="text-red hover:brightness-125">
          yes
        </button>
        <button type="button" onClick={stop(() => setConfirming(false))} className="text-muted hover:text-text">
          no
        </button>
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={stop(() => setConfirming(true))}
      title={what}
      aria-label={what}
      className="shrink-0 p-1 text-muted hover:text-red"
    >
      <TrashIcon />
    </button>
  );
}

// A collapsible settings section:  ▸ YOUR ACCOUNTS ............... 2 · primary main
// Open / closed is remembered per section in this browser (a convenience only: if storage is
// blocked it just starts from `defaultOpen`). `open` forces it open (the first-run screen).
// `count` goes after the title ("HISTORY (12)"); `extra` = controls on the right of the header
// (filters, export…), shown only while the section is open.
export function Section({ id, title, summary, count, extra, defaultOpen = false, open: forced, children }) {
  const key = "settings.open." + id;
  const [open, setOpen] = useState(() => {
    try {
      const saved = localStorage.getItem(key);
      return saved === null ? defaultOpen : saved === "1";
    } catch {
      return defaultOpen;
    }
  });
  const shown = forced || open;
  const [settled, setSettled] = useState(true); // false while the open/close animation runs

  function toggle() {
    setSettled(false);
    setOpen(!shown);
    try {
      localStorage.setItem(key, shown ? "0" : "1");
    } catch {
      // storage blocked: still works for this visit
    }
  }

  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-2">
        <button
          type="button"
          onClick={toggle}
          aria-expanded={shown}
          className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs tracking-widest text-muted hover:text-text"
        >
          <ChevronIcon className={"transition-transform " + (shown ? "rotate-90" : "")} />
          <span className="whitespace-nowrap">{title}</span>
          {count !== undefined && <span className="tracking-normal">({count})</span>}
          <span
            className={
              "ml-auto tracking-normal whitespace-nowrap normal-case transition-opacity duration-200 motion-reduce:transition-none " +
              // closed: fades in; open: takes no room (so the title and `extra` don't wrap)
              (summary && !shown ? "opacity-100" : "w-0 overflow-hidden opacity-0")
            }
          >
            {summary}
          </span>
        </button>
        {extra && shown && <div className="flex flex-wrap items-center gap-2">{extra}</div>}
      </div>
      {/* Smooth open / close: the row height animates 0fr <-> 1fr. The content stays mounted
          (inert while closed, so it can't be tabbed into). It clips only while moving or closed,
          so hover hints aren't cut off once it is open. */}
      <div
        onTransitionEnd={(event) => event.target === event.currentTarget && setSettled(true)}
        className={
          "grid transition-[grid-template-rows,opacity] duration-300 ease-out motion-reduce:transition-none " +
          (shown ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0")
        }
      >
        <div inert={!shown} className={"min-h-0 " + (shown && settled ? "overflow-visible" : "overflow-hidden")}>
          {children}
        </div>
      </div>
    </section>
  );
}

