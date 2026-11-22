import { useState } from "react";
import { CheckIcon, XIcon, AlertIcon, ShieldIcon, EnterIcon } from "./Icons.jsx";

// Draws one chat message. Picks the right look based on message.type.
// The message shapes are documented at the top of src/api.js.
//
// SECURITY NOTE: all text here is shown with normal {curly braces}, which
// React always displays as plain text. Never use dangerouslySetInnerHTML —
// untrusted web content could then inject HTML/scripts into this page.
export default function Message({ message, onAnswer, onFill, onReview, onCancel }) {
  switch (message.type) {
    case "user":
      return <UserMessage message={message} />;
    case "clarify":
      if (message.fields && message.fields.length > 0) {
        return <ClarifyForm message={message} onFill={onFill} />;
      }
      return <ClarifyMessage message={message} onAnswer={onAnswer} />;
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
//  - without options: ? what is Ravi K.'s address?   (user types the answer below)
// Structured clarification: one input per field. A field with value === null is MISSING
// (empty box); fields with a value are what the model already understood (pre-filled, editable).
// Submitting calls onFill(message, {key: value}) -> POST /api/clarifications/{id}/answer.
const FIELD_PATTERNS = {
  address: /^0x[0-9a-fA-F]{40}$/,
  tx_hash: /^0x[0-9a-fA-F]{64}$/,
  eth_amount: /^(0|[1-9][0-9]*)(\.[0-9]{1,18})?$/,
};
const FIELD_HINTS = {
  address: "0x followed by 40 hex characters",
  tx_hash: "0x followed by 64 hex characters",
  eth_amount: "a plain number like 0.1 (no unit)",
};

function ClarifyForm({ message, onFill }) {
  const [values, setValues] = useState(() =>
    Object.fromEntries(message.fields.map((f) => [f.key, f.value ?? ""]))
  );
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const answered = message.status === "answered";
  const expired = message.status === "expired";
  const shown = answered && message.values ? message.values : values;

  function problem(field) {
    const v = (values[field.key] || "").trim();
    if (!v) return "required";
    const re = FIELD_PATTERNS[field.type];
    if (re && !re.test(v)) return FIELD_HINTS[field.type];
    if (field.type === "eth_amount" && Number(v) <= 0) return "must be more than 0";
    return null;
  }
  const allValid = message.fields.every((f) => problem(f) === null);

  async function submit(event) {
    event.preventDefault();
    if (!allValid || submitting || answered) return;
    setError(null);
    setSubmitting(true);
    try {
      const trimmed = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v.trim()]));
      await onFill(message, trimmed);
    } catch (e) {
      setError(e.message); // e.g. "Recipient address: Invalid Ethereum address" -> fix and resubmit
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={submit} className="rounded border border-line bg-panel p-4">
      <div className="text-amber">? {message.question}</div>
      <div className="mt-3 flex flex-col gap-3">
        {message.fields.map((field) => {
          const issue = !answered && values[field.key] !== "" ? problem(field) : null;
          return (
            <label key={field.key} className="flex flex-col gap-1">
              <span className="text-xs text-muted">
                {field.label}
                {field.missing && !answered && <span className="text-amber"> · missing</span>}
              </span>
              <input
                value={shown[field.key] ?? ""}
                onChange={(e) => setValues({ ...values, [field.key]: e.target.value })}
                placeholder={field.placeholder}
                disabled={answered || expired || submitting}
                autoFocus={field.missing && field === message.fields.find((f) => f.missing)}
                spellCheck={false}
                className={
                  "rounded border bg-bg px-3 py-2 outline-none " +
                  (issue ? "border-red" : "border-line focus:border-muted")
                }
              />
              {issue && <span className="text-xs text-red">{issue}</span>}
            </label>
          );
        })}
      </div>
      {error && <div className="mt-3 text-red">{error}</div>}
      <div className="mt-4">
        {answered && <span className="text-green">✓ answered</span>}
        {expired && <span className="text-muted">expired — please ask again</span>}
        {!answered && !expired && (
          <button
            type="submit"
            disabled={!allValid || submitting}
            className="rounded bg-green px-4 py-2 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
          >
            {submitting ? "checking…" : "continue"}
          </button>
        )}
      </div>
    </form>
  );
}

function ClarifyMessage({ message, onAnswer }) {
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

      {options.length === 0 && <div className="mt-1 text-xs text-muted">type your answer below</div>}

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
