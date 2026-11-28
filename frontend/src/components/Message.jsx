import { useState } from "react";
import { CheckIcon, XIcon, AlertIcon, ShieldIcon, EnterIcon, PaperclipIcon } from "./Icons.jsx";

// Draws one chat message. Picks the right look based on message.type.
// The message shapes are documented at the top of src/api.js.
//
// SECURITY NOTE: all text here is shown with normal {curly braces}, which
// React always displays as plain text. Never use dangerouslySetInnerHTML —
// untrusted web content could then inject HTML/scripts into this page.
export default function Message({ message, isLatest, superseded, onAnswer, onFill, onReview, onCancel }) {
  switch (message.type) {
    case "user":
      return <UserMessage message={message} />;
    case "clarify":
      return (
        <ClarifyMessage
          message={message}
          isLatest={isLatest}
          superseded={superseded}
          onAnswer={onAnswer}
          onFill={onFill}
        />
      );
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
      {message.attachment && (
        <div className="mt-1 text-xs text-muted">
          <PaperclipIcon /> {message.attachment.name} · {formatSize(message.attachment.size)} · read as untrusted,
          not stored
        </div>
      )}
    </div>
  );
}

export function formatSize(bytes) {
  if (bytes == null) return "";
  if (bytes < 1000) return bytes + " B";
  if (bytes < 1_000_000) return Math.round(bytes / 1000) + " KB";
  return (bytes / 1_000_000).toFixed(1) + " MB";
}

// Three kinds of clarification (shapes in src/api.js):
//
//  1. with "fields"  -> a small form, one input per value.
//     ? To send ETH, I need the recipient address.
//       Recipient address · missing   [ 0x…            ]
//       Amount (ETH)                  [ 1              ]   <- already known, editable
//       [continue]
//     With several steps (e.g. two transfers) each step gets its own block, all in one form
//     with one [continue]. Sent to POST /api/clarifications/{id}/answer — the model is NOT
//     asked again. Only the newest form can be answered: older ones show as closed.
//     A field with "contact" is a person the user named ("pay Alice"):
//       found -> a confirm box showing the contact's name AND full address; the user must
//                confirm it before continuing. "no, that's not the right address" opens a box
//                for the right address + [ ] replace Alice's saved address with this one.
//       new   -> "Alice's address · not in your contacts" + [x] save as contact "Alice".
//
//  2. with "options" -> numbered buttons; clicking N sends "N" as a chat message.
//
//  3. neither        -> one free-text box; the answer is sent as a chat message.
//
// `isLatest` = this is the newest message. Kinds 2 and 3 are only answerable
// then; once the conversation has moved on, old questions are just history.
// `superseded` = the user sent a newer message, so this form can no longer be answered
// (the backend closes it too).
function ClarifyMessage({ message, isLatest, superseded, onAnswer, onFill }) {
  const hasFields = message.fields && message.fields.length > 0;
  const hasOptions = message.options && message.options.length > 0;

  return (
    <div>
      <div className="text-amber">? {message.question}</div>
      {hasFields && <FieldsForm message={message} superseded={superseded} onFill={onFill} />}
      {!hasFields && hasOptions && <OptionButtons options={message.options} onAnswer={onAnswer} />}
      {!hasFields && !hasOptions && <AnswerBox active={isLatest} onAnswer={onAnswer} />}
    </div>
  );
}

// ---------------- 1. fields form ----------------

// What a valid value looks like for each field.type the backend sends.
// check(value) returns a short problem, or null if the value is fine.
// (The backend checks again; this just helps the user before they press continue.)
const FIELD_CHECKS = {
  address: (v) => (/^0x[0-9a-fA-F]{40}$/.test(v) ? null : "should be 0x followed by 40 characters (0-9, a-f)"),
  tx_hash: (v) => (/^0x[0-9a-fA-F]{64}$/.test(v) ? null : "should be 0x followed by 64 characters (0-9, a-f)"),
  eth_amount: (v) =>
    /^\d+(\.\d{1,18})?$/.test(v) && Number(v) > 0 ? null : "should be a plain number above 0, e.g. 0.1",
};

function FieldsForm({ message, superseded, onFill }) {
  // One value per field key. Known values start filled in; missing ones start empty.
  const [values, setValues] = useState(() => {
    const start = {};
    for (const field of message.fields) start[field.key] = field.value ?? "";
    return start;
  });
  // Contacts (see the comment above ClarifyMessage). Keyed by field key.
  const [confirmed, setConfirmed] = useState({}); // found contact confirmed by the user
  const [override, setOverride] = useState({}); // found contact, but the user types another address
  const [replace, setReplace] = useState({}); // ...and wants it saved over the contact's address
  const [save, setSave] = useState(() => {
    const start = {};
    for (const field of message.fields) if (field.contact?.status === "new") start[field.key] = true;
    return start;
  });
  const [error, setError] = useState(null); // backend's answer if it rejected the values
  const [busy, setBusy] = useState(false);

  const answered = message.status === "answered";
  const expired = message.status === "expired";
  const closed = superseded && !answered && !expired;
  const locked = answered || expired || closed || busy;

  // After answering, show what was sent (the backend stores it as message.values).
  const shown = answered && message.values ? message.values : values;

  // A saved contact shown in the confirm box (not replaced by a typed address).
  // After answering (e.g. a reloaded chat), a different typed address means it was overridden.
  const isSavedContact = (field) =>
    field.contact?.status === "found" &&
    !override[field.key] &&
    !(answered && message.values && (message.values[field.key] || "").toLowerCase() !== field.contact.address.toLowerCase());

  function problemWith(field) {
    if (isSavedContact(field)) return confirmed[field.key] ? null : "confirm the contact";
    const value = (values[field.key] || "").trim();
    if (value === "") return "required";
    const check = FIELD_CHECKS[field.type];
    return check ? check(value) : null;
  }
  const allOk = message.fields.every((field) => problemWith(field) === null);

  async function submit(event) {
    event.preventDefault();
    if (!allOk || locked) return;
    setError(null);
    setBusy(true);
    try {
      const trimmed = {};
      for (const key in values) trimmed[key] = values[key].trim();
      const contactFields = message.fields.filter((field) => field.contact);
      await onFill(message, trimmed, {
        confirmed_contacts: contactFields.filter((f) => isSavedContact(f) && confirmed[f.key]).map((f) => f.key),
        save_contacts: contactFields.filter((f) => f.contact.status === "new" && save[f.key]).map((f) => f.key),
        replace_contacts: contactFields
          .filter((f) => f.contact.status === "found" && override[f.key] && replace[f.key])
          .map((f) => f.key),
      });
    } catch (e) {
      setError(e.message); // e.g. "Recipient address: Invalid Ethereum address" — fix and retry
    } finally {
      setBusy(false);
    }
  }

  const firstMissing = message.fields.find((field) => field.missing);

  function renderField(field) {
    if (isSavedContact(field)) {
      const wasConfirmed = answered ? (message.confirmed_contacts || []).includes(field.key) : confirmed[field.key];
      return (
        <ContactConfirm
          key={field.key}
          field={field}
          confirmed={wasConfirmed}
          locked={locked}
          onConfirm={(yes) => setConfirmed({ ...confirmed, [field.key]: yes })}
          onOverride={() => {
            setOverride({ ...override, [field.key]: true });
            setConfirmed({ ...confirmed, [field.key]: false });
            setValues({ ...values, [field.key]: "" });
          }}
        />
      );
    }
    const typed = (values[field.key] || "").trim() !== "";
    const problem = !locked && typed ? problemWith(field) : null; // don't nag on empty boxes
    const contact = field.contact;
    const isNew = contact?.status === "new";
    const isWrong = contact?.status === "found"; // the user said the saved address is wrong
    const label = isNew
      ? contact.name + "'s address"
      : isWrong
        ? contact.name + "'s correct address"
        : field.label;
    const wasSaved = answered && (message.saved_contacts || []).includes(contact?.name);
    const wasReplaced = answered && (message.replaced_contacts || []).includes(contact?.name);
    return (
      <label key={field.key} className="flex flex-col gap-1">
        <span className="text-xs text-muted">
          {label}
          {field.missing && !answered && <span className="text-amber"> · missing</span>}
          {isNew && !answered && <span className="text-muted"> · not in your contacts</span>}
        </span>
        <input
          value={shown[field.key] ?? ""}
          onChange={(event) => setValues({ ...values, [field.key]: event.target.value })}
          placeholder={field.placeholder}
          inputMode={field.type === "eth_amount" ? "decimal" : "text"}
          disabled={locked}
          autoFocus={!locked && field === firstMissing}
          spellCheck={false}
          className={
            "min-w-0 rounded border bg-bg px-3 py-2 outline-none wrap-anywhere disabled:text-muted " +
            (problem ? "border-red" : "border-line focus:border-amber")
          }
        />
        {field.note && !answered && <span className="text-xs text-amber wrap-anywhere">{field.note}</span>}
        {problem && <span className="text-xs text-red">{problem}</span>}
        {isNew && !answered && (
          <span className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={!!save[field.key]}
              onChange={(event) => setSave({ ...save, [field.key]: event.target.checked })}
              disabled={locked}
            />
            save as contact “{contact.name}”
          </span>
        )}
        {isWrong && !answered && (
          <span className="text-xs text-muted wrap-anywhere">saved address: {contact.address}</span>
        )}
        {isWrong && !answered && (
          <span className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={!!replace[field.key]}
              onChange={(event) => setReplace({ ...replace, [field.key]: event.target.checked })}
              disabled={locked}
            />
            replace {contact.name}'s saved address with this one
          </span>
        )}
        {wasSaved && (
          <span className="flex items-center gap-2 text-xs text-green">
            <CheckIcon /> saved as contact “{contact.name}”
          </span>
        )}
        {wasReplaced && (
          <span className="flex items-center gap-2 text-xs text-green">
            <CheckIcon /> {contact.name}'s saved address replaced
          </span>
        )}
      </label>
    );
  }

  // More than one step (e.g. two transfers): one block per step, all in this one form.
  const steps = message.steps && message.steps.length > 1 ? message.steps : null;

  return (
    <form onSubmit={submit} className="mt-2 flex flex-col gap-3 rounded border border-line bg-panel p-4">
      {steps
        ? steps.map((step) => {
            const stepFields = message.fields.filter((field) => field.step === step.step);
            const uses = step.uses && step.uses.length ? " (for step " + step.uses.map((n) => n + 1).join(", ") + ")" : "";
            return (
              <fieldset key={step.step} className="flex flex-col gap-3 rounded border border-line p-3">
                <legend className="px-1 text-xs tracking-widest text-blue">
                  {step.step + 1} · {step.title}
                  {uses}
                </legend>
                {stepFields.length > 0 ? (
                  stepFields.map(renderField)
                ) : (
                  <span className="text-xs text-muted">nothing to fill in</span>
                )}
              </fieldset>
            );
          })
        : message.fields.map(renderField)}

      {error && (
        <div className="flex items-start gap-2 text-red">
          <XIcon className="mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      <div>
        {answered && (
          <span className="flex items-center gap-2 text-green">
            <CheckIcon /> answered
          </span>
        )}
        {expired && <span className="text-muted">this question expired — please ask again</span>}
        {closed && <span className="text-muted">closed — a newer message replaced this question</span>}
        {!answered && !expired && !closed && (
          <button
            type="submit"
            disabled={!allOk || busy}
            className="rounded bg-amber px-4 py-2 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
          >
            {busy ? "checking…" : "continue"}
          </button>
        )}
      </div>
    </form>
  );
}

// A contact from the address book, shown for confirmation before it is used:
//   ┌ confirm contact ─────────────────────────────┐
//   │ Alice                                        │
//   │ 0x70997970C51812dc3A010C7d01b50e0d17dc79C8   │
//   │ [yes, this is Alice]  [no, that's not the right address] │
//   └──────────────────────────────────────────────┘
// The FULL address is shown (never shortened) so the user can compare it character by character.
function ContactConfirm({ field, confirmed, locked, onConfirm, onOverride }) {
  const { name, address } = field.contact;
  return (
    <div
      role="group"
      aria-label={"confirm contact " + name}
      className={"flex flex-col gap-2 rounded border p-3 " + (confirmed ? "border-green" : "border-amber")}
    >
      <span className="text-xs tracking-widest text-amber">
        {field.label.toLowerCase()} · from your contacts — confirm
      </span>
      <span className="font-semibold">{name}</span>
      <span className="font-mono text-sm wrap-anywhere">{address}</span>
      {field.note && <span className="text-xs text-amber wrap-anywhere">{field.note}</span>}
      {confirmed ? (
        <span className="flex items-center gap-2 text-green">
          <CheckIcon /> confirmed: {name}
          {!locked && (
            <button type="button" onClick={() => onConfirm(false)} className="text-xs text-muted underline">
              undo
            </button>
          )}
        </span>
      ) : (
        !locked && (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => onConfirm(true)}
              className="rounded border border-amber px-3 py-1 hover:bg-amber hover:text-bg"
            >
              yes, this is {name}
            </button>
            <button type="button" onClick={onOverride} className="rounded border border-line px-3 py-1 hover:border-muted">
              no, that's not the right address
            </button>
          </div>
        )
      )}
    </div>
  );
}

// ---------------- 2. option buttons ----------------

// [1] ravi.eth · paid before   [2] Ravi K. · new
function OptionButtons({ options, onAnswer }) {
  const [chosen, setChosen] = useState(null);

  function choose(number) {
    if (chosen !== null) return; // only answer once
    setChosen(number);
    onAnswer(String(number));
  }

  return (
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
  );
}

// ---------------- 3. free-text box ----------------

function AnswerBox({ active, onAnswer }) {
  const [value, setValue] = useState("");
  const [sent, setSent] = useState(null); // the answer, once sent
  const trimmed = value.trim();

  function submit(event) {
    event.preventDefault();
    if (trimmed === "" || sent) return;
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
    <form onSubmit={submit} className="mt-2 flex gap-2">
      <input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        placeholder="type your answer"
        spellCheck={false}
        autoFocus
        className="min-w-0 flex-1 rounded border border-line bg-panel px-3 py-2 outline-none placeholder:text-muted/50 focus:border-amber"
      />
      <button
        type="submit"
        disabled={trimmed === ""}
        className="shrink-0 rounded bg-amber px-4 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
      >
        send
      </button>
    </form>
  );
}

// Card: "send 0.05 ETH → ravi.eth", fee, checks, review & sign / cancel.
function ProposalMessage({ message, onReview, onCancel }) {
  const [showChecks, setShowChecks] = useState(false);

  const checks = message.checks || [];
  const passed = checks.filter((check) => check.ok).length;
  const allPassed = passed === checks.length;
  // Proposal status from the backend (see api.js):
  //   pending / authorised      -> still open: show review & sign
  //   submitted / confirmed     -> done: show the tx hash
  //   failed / mismatch / stuck -> show what went wrong; the user may review & sign again
  //   cancelled                 -> greyed out
  const status = message.status || "pending";
  const cancelled = status === "cancelled";
  const done = status === "submitted" || status === "confirmed";
  const problem = status === "failed" || status === "mismatch" || status === "stuck";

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

      {done && (
        <div className="mt-4 flex items-start gap-2 text-green">
          <CheckIcon className="mt-0.5" />
          <span className="break-all">
            {status === "confirmed" ? "confirmed" : "sent, waiting to be mined"}
            {message.tx_hash && " · tx " + message.tx_hash}
          </span>
        </div>
      )}

      {problem && (
        <div className="mt-4 flex items-start gap-2 text-red">
          <XIcon className="mt-0.5" />
          <span>
            {status === "failed" && "the transaction failed on-chain"}
            {status === "mismatch" && "the signed transaction did not match what you authorised"}
            {status === "stuck" && "the transaction is stuck — check MetaMask"}
          </span>
        </div>
      )}

      {status === "pending" && (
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
        {message.not_kept && (
          <div className="mt-1 text-xs text-muted">
            content not kept after the request{message.lines.length > 0 ? " (only the flagged lines)" : ""}
          </div>
        )}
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
