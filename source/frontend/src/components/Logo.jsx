// =====================================================================
//  Logo.jsx  —  the "sawal" logo
// =====================================================================
//
//  Hover (or focus) it for the full name:
//    Secure AI Wallet Access Layer   (initials highlighted)
//  sawāl (सवाल) means "question": it asks before it acts.
// =====================================================================

import { LogoBar } from "./Icons.jsx";

const WORDS = ["Secure", "AI", "Wallet", "Access", "Layer"];

export default function Logo({ muted = false }) {
  return (
    <span
      tabIndex={0}
      aria-label="SAWAL: Secure AI Wallet Access Layer"
      className={"group relative flex items-center gap-2 font-bold outline-none " + (muted ? "text-muted" : "text-green")}
    >
      <LogoBar className={muted ? "bg-muted" : "bg-green"} /> sawal
      <span
        role="tooltip"
        className="pointer-events-none absolute top-full left-0 z-30 mt-2 hidden flex-col gap-1 rounded-md border border-line bg-panel px-3 py-2 text-xs font-normal whitespace-nowrap text-muted shadow-lg group-hover:flex group-focus:flex"
      >
        <span>
          {WORDS.map((word, i) => (
            <span key={word}>
              {i > 0 && " "}
              <span className="font-bold text-green">{word[0]}</span>
              <span className="text-text">{word.slice(1)}</span>
            </span>
          ))}
        </span>
        <span>sawāl (सवाल) = "question": it asks before it acts</span>
      </span>
    </span>
  );
}
