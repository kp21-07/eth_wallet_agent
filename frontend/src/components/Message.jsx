import { useState } from "react";
import { CheckIcon, XIcon, AlertIcon, ShieldIcon, EnterIcon } from "./Icons.jsx";

// Draws one chat message. Picks the right look based on message.type.
// The message shapes are documented at the top of src/api.js.
//
// SECURITY NOTE: all text here is shown with normal {curly braces}, which
// React always displays as plain text. Never use dangerouslySetInnerHTML —
// untrusted web content could then inject HTML/scripts into this page.
export default function Message({ message, isLatest, onAnswer, onReview, onCancel }) {
  switch (message.type) {
    case "user":
      return <UserMessage message={message} />;
    case "clarify":
      return <ClarifyMessage message={message} onAnswer={onAnswer} isLatest={isLatest} />;
    case "proposal":
      return <ProposalMessage message={message} onReview={onReview} onCancel={onCancel} />;
    case "untrusted":
      return <UntrustedMessage message={message} />;
    case "error":
      return (
        <div className="flex items-start gap-2 text-red">
          <XIcon className="mt-0.5" />
          <span>{message.text}</span>
        </div>
      );
    case "info":
      // whitespace-pre-wrap keeps line breaks (used by /help)
      return <div className="whitespace-pre-wrap wrap-anywhere">{message.text}</div>;
    default:
      return <div className="text-muted">(unknown message type: {message.type})</div>;
  }
}

// you ❯ pay ravi 0.05 eth ...
function UserMessage({ message }) {
  // whitespace-pre-wrap keeps the user's line breaks (Shift+Enter),
  // wrap-anywhere stops long addresses running off the screen.
  return (
    <div className="whitespace-pre-wrap wrap-anywhere">
      <span className="text-green">you ❯ </span>
      {message.text}
    </div>
  );
}

// Two kinds of clarification:
//  - with options:    ? which ravi?   [1] ravi.eth · paid before   [2] Ravi K. · new
//  - without options: ? what is the recipient's address?   [ 0x… ] [send]
//    -> an input box right under the question, shaped for the missing field.
//
// `isLatest` = this is the newest message. Only then is the box active;
// once the conversation has moved on, old questions can't be answered.
function ClarifyMessage({ message, onAnswer, isLatest }) {
  const [chosen, setChosen] = useState(null);
  const options = message.options || [];

  function choose(number) {
    if (chosen !== null) return; // only answer once
    setChosen(number);
    onAnswer(String(number));
  }

  return (
    <div>
      <div className="text-amber">? {message.question}</div>

      {options.length === 0 && (
        <AnswerBox field={guessField(message)} active={isLatest} onAnswer={onAnswer} />
      )}

      {options.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2">
          {options.map((option, index) => {
            const number = index + 1;
            const isChosen = chosen === number;
            return (
              <button
                key={number}
                onClick={() => choose(number)}
                disabled={chosen !== null}
                className={
                  "rounded border px-3 py-2 text-left " +
                  (isChosen ? "border-amber" : "border-line hover:border-muted") +
                  (chosen !== null && !isChosen ? " opacity-50" : "")
                }
              >
                [{number}] {option.label}
                {option.hint && <span className="text-muted"> · {option.hint}</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------
// What kind of answer is the question asking for?
//
// The backend's clarify output has ONE value: the model's question text
// (request_clarification's arg "missing_or_conflicting_details_question",
// see backend/app/registry.py). There is no separate "field" key, so we
// read the question. If the backend ever adds message.field, it wins.
//
// The checks are in this order on purpose, based on the real questions in
// backend/app/sysprompts/main.txt:
//   "Please specify the asset unit for the amount '5'"   -> text  (wants "5 ETH",
//                                                            so "unit" beats "amount")
//   "...truncated. Please provide the full 66-character hexadecimal hash" -> hash
//   "Please provide the recipient address for the ETH transfer"          -> address
//   "Please restate the amount in ETH"                                   -> amount
// ---------------------------------------------------------------------
function guessField(message) {
  if (message.field) return message.field;

  const question = message.question.toLowerCase();
  if (question.includes("unit")) return "text";
  if (question.includes("hash")) return "hash";
  if (question.includes("address") || question.includes("recipient")) return "address";
  if (question.includes("how much") || question.includes("amount")) return "amount";
  return "text";
}

// How each kind of answer box looks and what counts as a valid answer.
// check(value) returns an error message, or null if the value is fine.
const FIELDS = {
  address: {
    label: "recipient address",
    placeholder: "0x… (42 characters) or name.eth",
    check: (v) =>
      /^0x[0-9a-fA-F]{40}$/.test(v) || /^[a-z0-9-]+(\.[a-z0-9-]+)*\.eth$/i.test(v)
        ? null
        : "should be 0x followed by 40 characters (0-9, a-f), or a name ending in .eth",
  },
  amount: {
    label: "amount in ETH",
    placeholder: "e.g. 0.05",
    // "0.05" or "0.05 eth" are both fine
    check: (v) =>
      /^\d+(\.\d+)?(\s*eth)?$/i.test(v) && parseFloat(v) > 0 ? null : "should be a number above 0, e.g. 0.05",
  },
  hash: {
    label: "transaction hash",
    placeholder: "0x… (66 characters)",
    check: (v) => (/^0x[0-9a-fA-F]{64}$/.test(v) ? null : "should be 0x followed by 64 characters (0-9, a-f)"),
  },
  text: {
    label: "your answer",
    placeholder: "type your answer",
    check: () => null,
  },
};

// The input box under a clarification question.
function AnswerBox({ field, active, onAnswer }) {
  const [value, setValue] = useState("");
  const [sent, setSent] = useState(null); // the answer, once sent
  const config = FIELDS[field] || FIELDS.text;

  const trimmed = value.trim();
  const problem = trimmed === "" ? null : config.check(trimmed);

  function submit(event) {
    event.preventDefault();
    if (trimmed === "" || problem || sent) return;
    setSent(trimmed);
    onAnswer(trimmed); // sent like a normal message; the model has the context
  }

  // Already answered: just show what was sent.
  if (sent) {
    return (
      <div className="mt-2 flex items-center gap-2 text-xs text-muted">
        <CheckIcon className="text-green" /> answered: <span className="wrap-anywhere text-text">{sent}</span>
      </div>
    );
  }

  // The conversation moved on without an answer from this box.
  if (!active) return null;

  return (
    <form onSubmit={submit} className="mt-2">
      <div className="flex gap-2">
        <label className="flex min-w-0 flex-1 flex-col rounded border border-line bg-panel px-3 py-1.5 focus-within:border-amber">
          <span className="text-xs text-muted">{config.label}</span>
          <input
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={config.placeholder}
            inputMode={field === "amount" ? "decimal" : "text"}
            spellCheck={false}
            autoFocus
            className="min-w-0 bg-transparent outline-none placeholder:text-muted/50"
          />
        </label>
        <button
          type="submit"
          disabled={trimmed === "" || problem !== null}
          className="shrink-0 rounded bg-amber px-4 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
        >
          send
        </button>
      </div>
      {problem && <div className="mt-1 text-xs text-red">{problem}</div>}
    </form>
  );
}

// Card: "send 0.05 ETH → ravi.eth", fee, checks, review & sign / cancel.
function ProposalMessage({ message, onReview, onCancel }) {
  const [showChecks, setShowChecks] = useState(false);

  const checks = message.checks || [];
  const passed = checks.filter((check) => check.ok).length;
  const allPassed = passed === checks.length;
  const cancelled = message.status === "cancelled";
  const signed = ["signed", "submitted", "confirmed"].includes(message.status);

  return (
    <div className={"rounded border border-line bg-panel p-4" + (cancelled ? " opacity-50" : "")}>
      <div className="mb-1 text-xs tracking-widest text-blue">EFW · PROPOSAL</div>

      <div className="text-base font-semibold">
        send {message.amount} {message.asset} → {message.to}
      </div>

      {/* Full address, so the user can compare it with what MetaMask shows later */}
      <div className="mt-1 break-all text-xs text-muted">{message.to_address}</div>

      <div className="mt-1 text-muted">
        fee {message.fee}
        {message.note && " · " + message.note}
      </div>

      {/* Provenance: this proposal was built using untrusted outside content */}
      {message.tainted && (
        <div className="mt-2 flex items-start gap-2 text-amber">
          <AlertIcon className="mt-0.5" />
          <span>built from untrusted content · {message.tainted_source}</span>
        </div>
      )}

      {message.warning && (
        <div className="mt-2 flex items-start gap-2 text-amber">
          <AlertIcon className="mt-0.5" />
          <span>{message.warning}</span>
        </div>
      )}

      {/* Approval-layer checks */}
      <div className="mt-3">
        <span className={"inline-flex items-center gap-1.5 " + (allPassed ? "text-green" : "text-red")}>
          {allPassed ? <CheckIcon /> : <XIcon />}
          {passed}/{checks.length} checks passed
        </span>{" "}
        <button onClick={() => setShowChecks(!showChecks)} className="ml-1 text-muted underline">
          {showChecks ? "hide" : "details"}
        </button>

        {showChecks && (
          <ul className="mt-2 flex flex-col gap-1 text-xs">
            {checks.map((check, index) => (
              <li key={index} className={"flex items-center gap-2 " + (check.ok ? "text-green" : "text-red")}>
                {check.ok ? <CheckIcon /> : <XIcon />}
                {check.name}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Status / buttons */}
      {cancelled && <div className="mt-4 text-muted">cancelled</div>}

      {signed && (
        <div className="mt-4 flex items-start gap-2 text-green">
          <CheckIcon className="mt-0.5" />
          <span className="break-all">signed · tx {message.tx_hash}</span>
        </div>
      )}

      {!cancelled && !signed && (
        <div className="mt-4 flex gap-2">
          <button
            onClick={() => onReview(message)}
            disabled={!allPassed}
            className="inline-flex items-center gap-2 rounded bg-green px-4 py-2 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
          >
            review &amp; sign <EnterIcon />
          </button>
          <button
            onClick={() => onCancel(message.id)}
            className="rounded border border-line px-4 py-2 text-muted hover:text-text"
          >
            cancel
          </button>
        </div>
      )}
    </div>
  );
}

// Dashed box showing content fetched from outside (web page, file, tool),
// with the injected instructions highlighted and a "blocked" summary.
// Click "details" to see every blocked instruction (some were hidden in
// the page, e.g. white text or HTML comments, so they aren't in the box).
function UntrustedMessage({ message }) {
  const [showDetails, setShowDetails] = useState(false);
  const blocked = message.blocked || [];

  // Unique kinds for the summary line, e.g. "redirect, seed request, approval"
  const kinds = [...new Set(blocked.map((item) => item.kind))];

  return (
    <div className="rounded border border-line bg-panel p-4">
      <div className="mb-3 text-xs tracking-widest text-blue">EFW</div>

      <div className="rounded border border-dashed border-amber bg-amber/5 p-3">
        <div className="mb-2 text-xs tracking-widest text-amber">
          FROM {message.source.toUpperCase()} · UNTRUSTED
        </div>
        {message.lines.map((line, index) => (
          <div key={index}>
            <span className={line.flagged ? "bg-red/20 px-1 text-red line-through decoration-red/60" : ""}>
              {line.text}
            </span>
          </div>
        ))}
      </div>

      {blocked.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-x-2">
          <span className="inline-flex items-center gap-1.5 text-red">
            <ShieldIcon /> blocked {blocked.length} hidden instructions
          </span>
          <span className="text-muted">· {kinds.join(", ")}</span>
          <button onClick={() => setShowDetails(!showDetails)} className="text-muted underline">
            {showDetails ? "hide" : "details"}
          </button>
        </div>
      )}

      {showDetails && (
        <ul className="mt-2 flex flex-col gap-2 text-xs">
          {blocked.map((item, index) => (
            <li key={index} className="rounded border border-line p-2">
              <div className="text-red">
                {item.kind}
                <span className="text-muted"> · {item.reason}</span>
              </div>
              <div className="mt-1 break-all text-muted">"{item.text}"</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
