// =====================================================================
//  Message.jsx  —  draws one chat message, picking its look from message.type
// =====================================================================
//
//  The message shapes are documented at the top of src/api.js.
//
//  SECURITY NOTE: all text here is shown with normal {curly braces}, which
//  React always displays as plain text. Never use dangerouslySetInnerHTML —
//  untrusted web content could then inject HTML/scripts into this page.
// =====================================================================

import { Fragment, useEffect, useState } from "react";
import { buildOwnershipMessage, getContacts, getExplanation } from "../api.js";
import { signMessage } from "../wallet.js";
import { CheckIcon, XIcon, AlertIcon, ShieldIcon, EnterIcon, PaperclipIcon } from "./Icons.jsx";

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
      if (message.rows) return <ReadResult message={message} />;
      // whitespace-pre-wrap keeps line breaks (used by /help)
      return <div className="whitespace-pre-wrap wrap-anywhere">{message.text}</div>;
    default:
      return <div className="text-muted">(unknown message type: {message.type})</div>;
  }
}

// A read from the node (balance, gas, a transaction) as label / value rows, already formatted by
// the backend. A transaction status is coloured.
const STATUS_COLOURS = { SUCCESS: "text-green", FAILED: "text-red", PENDING: "text-amber" };

function ReadResult({ message }) {
  return (
    <div className="flex flex-col gap-1">
      <div className="text-xs text-muted">{message.title}</div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5">
        {message.rows.map(([label, value], i) => (
          <Fragment key={i}>
            <dt className="text-muted">{label}</dt>
            <dd className={"wrap-anywhere " + (STATUS_COLOURS[value] || "")}>{value}</dd>
          </Fragment>
        ))}
      </dl>
    </div>
  );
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

// The model's question, in small yellow text under the user's message; answered in the chat box.
function AssistantMessage({ text }) {
  return <div className="text-sm whitespace-pre-wrap wrap-anywhere text-amber">{text}</div>;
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
//  3. neither        -> the model's question as small yellow text (no box); the user answers in
//                       the normal chat box (the model has the context).
//
// The backend sends only kinds 1 and 3 (its "options" are always empty).
// `superseded` = the user sent a newer message, so this form can no longer be answered
// (the backend closes it too).
function ClarifyMessage({ message, isLatest, superseded, onAnswer, onFill }) {
  const hasFields = message.fields && message.fields.length > 0;
  const hasOptions = message.options && message.options.length > 0;

  if (!hasFields && !hasOptions) return <AssistantMessage text={message.question} />;

  return (
    <div>
      <div className="text-amber">? {message.question}</div>
      {hasFields && <FieldsForm message={message} superseded={superseded} onFill={onFill} />}
      {!hasFields && hasOptions && <OptionButtons options={message.options} onAnswer={onAnswer} />}
    </div>
  );
}

// ---------------------------------------------------------------------
// 1. fields form
// ---------------------------------------------------------------------

// What a valid value looks like for each field.type the backend sends.
// check(value) returns a short problem, or null if the value is fine.
// (The backend checks again; this just helps the user before they press continue.)
const FIELD_CHECKS = {
  address: (v) => (/^0x[0-9a-fA-F]{40}$/.test(v) ? null : "should be 0x followed by 40 characters (0-9, a-f)"),
  tx_hash: (v) => (/^0x[0-9a-fA-F]{64}$/.test(v) ? null : "should be 0x followed by 64 characters (0-9, a-f)"),
  // No unit = ETH; other Ether units are converted by the backend (which also rejects < 1 wei).
  eth_amount: (v) =>
    /^\d+(\.\d{1,18})?(\s*(eth|ether|wei|kwei|mwei|gwei|szabo|finney))?$/i.test(v) && /[1-9]/.test(v.replace(/\D+$/, ""))
      ? null
      : "should be a number above 0 in ETH, e.g. 0.1 (or with a unit: 50000 gwei)",
  token_amount: (v) =>
    /^\d+(\.\d{1,18})?$/.test(v) && Number(v) > 0 ? null : "should be a plain number above 0, e.g. 100",
  // A symbol, never an address: the backend looks it up in the reviewed token list.
  token: (v) => (/^[A-Za-z][A-Za-z0-9]{1,10}$/.test(v.trim()) ? null : "a token symbol, e.g. ETH or USDC"),
};

// An address box where "@" lists your saved contacts: keep typing to filter by name, then
// Enter / click puts that contact's full address in the box (so the usual checks still apply).
function AddressInput({ value, onChange, inputProps }) {
  const [contacts, setContacts] = useState(null); // null = not loaded yet
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const query = value.startsWith("@") ? value.slice(1).trim().toLowerCase() : null;
  const wanted = query !== null;

  useEffect(() => {
    if (wanted && contacts === null)
      getContacts().then((r) => setContacts(r.contacts || []), () => setContacts([]));
  }, [wanted, contacts]);

  const matches = wanted && contacts ? contacts.filter((c) => c.name.toLowerCase().includes(query)).slice(0, 8) : [];
  const open = wanted && !dismissed && !inputProps.disabled;
  const current = Math.min(active, Math.max(matches.length - 1, 0));

  function onKeyDown(event) {
    if (!open || matches.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((current + step + matches.length) % matches.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      onChange(matches[current].address);
    } else if (event.key === "Escape") {
      setDismissed(true);
    }
  }

  return (
    <div className="relative flex flex-col">
      <input
        {...inputProps}
        value={value}
        onChange={(event) => {
          setActive(0);
          setDismissed(false);
          onChange(event.target.value);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setDismissed(true)}
        onFocus={() => setDismissed(false)}
        role="combobox"
        aria-expanded={open}
        aria-autocomplete="list"
      />
      {open && (
        <ul role="listbox" className="absolute top-full z-10 mt-1 max-h-56 w-full overflow-auto rounded border border-line bg-bg text-sm">
          {contacts === null ? (
            <li className="px-3 py-2 text-muted">loading contacts…</li>
          ) : matches.length === 0 ? (
            <li className="px-3 py-2 text-muted">{contacts.length ? "no contact matches" : "no saved contacts yet"}</li>
          ) : (
            matches.map((c, i) => (
              <li
                key={c.name}
                role="option"
                aria-selected={i === current}
                onMouseDown={(event) => {
                  event.preventDefault(); // keep focus in the box
                  onChange(c.address);
                }}
                onMouseEnter={() => setActive(i)}
                className={"flex cursor-pointer justify-between gap-3 px-3 py-2 " + (i === current ? "bg-line" : "")}
              >
                <span className="wrap-anywhere">{c.name}</span>
                <span className="shrink-0 text-muted">
                  {c.address.slice(0, 6)}…{c.address.slice(-4)}
                </span>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}

function FieldsForm({ message, superseded, onFill }) {
  // One value per field key. Known values start filled in; missing ones start empty.
  const [values, setValues] = useState(() => {
    const start = {};
    // A sender field (field.account) starts empty: the user must choose who it is sent from.
    for (const field of message.fields) start[field.key] = field.account ? "" : (field.value ?? "");
    return start;
  });
  // Sender fields: add the address as one of your accounts? { key: { on, name } }
  const [addAccount, setAddAccount] = useState(() => {
    const start = {};
    for (const field of message.fields)
      if (field.account) start[field.key] = { on: false, name: field.account.status === "configured" ? "main" : "" };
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
    if (field.account) {
      if (!values[field.key]) return "choose the account to send from";
      const add = addAccount[field.key];
      if (add?.on && !add.name.trim()) return "give the account a name";
      return null;
    }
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
      // A sender the user says is theirs: MetaMask signs "this account is mine" from it first.
      const add_accounts = [];
      for (const field of message.fields.filter((f) => f.account)) {
        const add = addAccount[field.key];
        if (!add?.on || trimmed[field.key].toLowerCase() !== field.account.address?.toLowerCase()) continue;
        const ownership = buildOwnershipMessage(add.name.trim(), field.account.address);
        const signature = await signMessage(ownership, field.account.address);
        add_accounts.push({ key: field.key, name: add.name.trim(), message: ownership, signature: signature });
      }
      await onFill(message, trimmed, {
        add_accounts: add_accounts,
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

  // Focus the first empty field, or else the first value to check (an amount you didn't write).
  const firstMissing = message.fields.find((field) => field.missing) || message.fields.find((field) => field.check);

  function renderField(field) {
    if (field.account) {
      return (
        <SenderChoice
          key={field.key}
          field={field}
          value={shown[field.key] || ""}
          add={addAccount[field.key]}
          locked={locked}
          added={answered && (message.added_accounts || []).length > 0}
          onChoose={(address, add) => {
            setValues({ ...values, [field.key]: address });
            setAddAccount({ ...addAccount, [field.key]: { ...addAccount[field.key], ...add } });
          }}
        />
      );
    }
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
    const searching = field.type === "address" && (values[field.key] || "").startsWith("@"); // picking a contact
    const problem = !locked && typed && !searching ? problemWith(field) : null; // don't nag on empty boxes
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
          {field.check && !answered && <span className="text-amber"> · check this</span>}
          {isNew && !answered && <span className="text-muted"> · not in your contacts</span>}
        </span>
        {(() => {
          const inputProps = {
            placeholder: field.type === "address" && !locked ? (field.placeholder || "0x…") + "  ·  or type @ for a contact" : field.placeholder,
            inputMode: field.type === "eth_amount" || field.type === "token_amount" ? "decimal" : "text",
            disabled: locked,
            autoFocus: !locked && field === firstMissing,
            spellCheck: false,
            className:
              "min-w-0 rounded border bg-bg px-3 py-2 outline-none wrap-anywhere disabled:text-muted " +
              (problem ? "border-red" : field.check && !answered ? "border-amber" : "border-line focus:border-amber"),
          };
          const set = (value) => setValues({ ...values, [field.key]: value });
          return field.type === "address" ? (
            <AddressInput value={shown[field.key] ?? ""} onChange={set} inputProps={inputProps} />
          ) : (
            <input {...inputProps} value={shown[field.key] ?? ""} onChange={(event) => set(event.target.value)} />
          );
        })()}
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

// Who a payment is sent from, when the sender isn't simply one of your accounts:
//   configured   -> you have no accounts yet: "send from the wallet MetaMask is set up with?"
//                   [yes, use this wallet]  [ ] also add it to my accounts as [main]
//   new          -> "0xABC… is not one of your accounts":
//                   (•) it's mine — add it as [name]   ( ) send from main (0x…)  …
//   unknown_name -> "“holiday” is not one of your accounts": ( ) send from main …
// Adding an account asks MetaMask to sign from it (proof you hold it) when you press continue.
function SenderChoice({ field, value, add, locked, added, onChoose }) {
  const info = field.account;
  const short = (a) => a.slice(0, 6) + "…" + a.slice(-4);
  const chosen = (a) => value.toLowerCase() === (a || "").toLowerCase();
  const radio = "flex items-center gap-2 " + (locked ? "" : "cursor-pointer");
  return (
    <div className="flex flex-col gap-2 rounded border border-amber/50 bg-amber/5 p-3">
      <span className="text-xs text-muted">send from</span>
      {info.status === "configured" && (
        <>
          <span className="wrap-anywhere">
            You haven't added any accounts yet. Send from the wallet MetaMask is set up with?
            <span className="block text-muted select-all">{info.address}</span>
          </span>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={locked}
              onClick={() => onChoose(info.address, {})}
              className={
                "rounded border px-3 py-1 " +
                (chosen(info.address) ? "border-green text-green" : "border-line hover:border-muted")
              }
            >
              {chosen(info.address) ? "✓ this wallet" : "yes, use this wallet"}
            </button>
            {chosen(info.address) && (
              <AddAsAccount add={add} locked={locked} onChange={(a) => onChoose(info.address, a)} label="also add it to my accounts as" />
            )}
          </div>
        </>
      )}
      {info.status === "new" && (
        <>
          <span className="wrap-anywhere">
            <span className="select-all">{info.address}</span> is not one of your accounts.
          </span>
          <label className={radio}>
            <input type="radio" disabled={locked} checked={chosen(info.address)} onChange={() => onChoose(info.address, { on: true })} />
            it's mine —
            <AddAsAccount add={{ ...add, on: true }} locked={locked || !chosen(info.address)} onChange={(a) => onChoose(info.address, { ...a, on: true })} label="add it as" noBox />
          </label>
        </>
      )}
      {info.status === "unknown_name" && (
        <span className="wrap-anywhere">“{info.name}” is not one of your accounts. Send it from:</span>
      )}
      {(info.options || []).map((o) => (
        <label key={o.address} className={radio}>
          <input type="radio" disabled={locked} checked={chosen(o.address)} onChange={() => onChoose(o.address, { on: false })} />
          {info.status === "new" ? "no — send from " : ""}
          <span className="font-semibold">{o.name}</span>
          <span className="text-muted">{short(o.address)}</span>
          {o.primary && <span className="text-xs text-green">primary</span>}
        </label>
      ))}
      {info.status === "unknown_name" && (info.options || []).length === 0 && (
        <span className="text-xs text-red">you have no accounts yet — add one in settings</span>
      )}
      {added && (
        <span className="flex items-center gap-2 text-xs text-green">
          <CheckIcon /> added to your accounts
        </span>
      )}
    </div>
  );
}

function AddAsAccount({ add, locked, onChange, label, noBox }) {
  return (
    <span className="flex flex-wrap items-center gap-2 text-xs">
      {!noBox && (
        <input type="checkbox" checked={!!add?.on} disabled={locked} onChange={(e) => onChange({ on: e.target.checked })} />
      )}
      {label}
      <input
        value={add?.name || ""}
        onChange={(e) => onChange({ name: e.target.value })}
        disabled={locked || (!noBox && !add?.on)}
        placeholder="name"
        maxLength={40}
        className="w-28 rounded border border-line bg-bg px-2 py-0.5 outline-none focus:border-muted"
      />
      <span className="text-muted">(MetaMask signs from it)</span>
    </span>
  );
}

// A contact from the address book, shown for confirmation before it is used:
//   ┌ recipient address · from your contacts — confirm ────────┐
//   │ Alice                                                    │
//   │ 0x70997970C51812dc3A010C7d01b50e0d17dc79C8               │
//   │ [yes, this is Alice]  [no, that's not the right address] │
//   └──────────────────────────────────────────────────────────┘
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

// ---------------------------------------------------------------------
// 2. option buttons
// ---------------------------------------------------------------------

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

// Card: "send 0.05 ETH → ravi.eth", fee, checks, review & sign / cancel.
// message.kind (none = ETH payment) picks the headline: "send 100 USDC → …" via the token
// contract, "swap 1 ETH → ≥ 2958 USDC", or "approve 100 USDC for the exchange" (step 1 of 2,
// before a swap that sells a token). The swap can't be signed while message.waiting_for is
// set, i.e. until its approval is confirmed.
function ProposalMessage({ message, onReview, onCancel }) {
  const [showChecks, setShowChecks] = useState(false);
  // "explain": what signing would do, in plain words. Fetched on the first click (built by the
  // backend from the stored tx with a fixed template, no model); explaining changes nothing.
  const [explain, setExplain] = useState({ open: false, lines: null, error: null });

  async function toggleExplain() {
    if (explain.open) {
      setExplain({ ...explain, open: false });
      return;
    }
    setExplain({ ...explain, open: true, error: null });
    if (explain.lines) return;
    try {
      const body = await getExplanation(message.id);
      setExplain({ open: true, lines: body.explanation, error: null });
    } catch (e) {
      setExplain({ open: true, lines: null, error: e.message });
    }
  }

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
  const kind = message.kind || "transfer";
  const waiting = kind === "swap" && !!message.waiting_for;

  return (
    <div className={"rounded border border-line bg-panel p-4" + (cancelled ? " opacity-50" : "")}>
      {/* Header row: "explain" in the top-right corner */}
      <div className="mb-1 flex items-baseline gap-3">
        <span className="text-xs tracking-widest text-blue">SAWAL · PROPOSAL</span>
        <button onClick={toggleExplain} aria-expanded={explain.open} className="ml-auto text-muted underline hover:text-text">
          {explain.open ? "hide explanation" : "explain"}
        </button>
      </div>

      {/* Left: the proposal. Right (half the card, once "explain" is open): what signing does.
          Narrow screens: the explanation goes below instead. */}
      <div className="flex flex-col gap-4 sm:flex-row">
        <div className="min-w-0 flex-1">

      {(kind === "transfer" || kind === "token_transfer") && (
        <div className="text-base font-semibold">
          send {message.amount} {message.asset} → {message.to}
        </div>
      )}
      {kind === "token_transfer" && (
        <div className="mt-1 text-xs text-muted">
          via {message.via}
          {message.eth_value && " · no ETH is sent; worth ≈ " + message.eth_value + " ETH, which counts toward your spending limits"}
        </div>
      )}
      {kind === "swap" && (
        <>
          <div className="text-base font-semibold">
            swap {message.amount} {message.asset} → ≥ {message.receive_min} {message.receive_asset}
          </div>
          <div className="mt-1 text-muted">
            about {message.quote} {message.receive_asset} at the current price · at most {message.slippage_pct}% less
            {message.eth_value && " · counts as " + message.eth_value + " ETH toward your limits"}
          </div>
        </>
      )}
      {kind === "approve" && (
        <div className="text-base font-semibold">
          approve {message.amount} {message.asset} for the exchange
        </div>
      )}
      {message.step && (
        <div className="mt-1 text-xs text-blue">
          {message.step}
          {kind === "approve" && " · lets the exchange take exactly this amount, for the swap below — not unlimited"}
        </div>
      )}
      {(kind === "swap" || kind === "approve") && <div className="mt-1 text-xs text-muted">via {message.to}</div>}

      {/* Full address, so the user can compare it with what MetaMask shows later */}
      <div className="mt-1 break-all text-xs text-muted">{message.to_address}</div>
      {message.from && <div className="mt-1 text-xs text-muted">from {message.from}</div>}

      <div className="mt-1 text-muted">
        fee {message.fee}
        {message.note && kind !== "approve" && " · " + message.note}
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
            {message.received && " · received " + message.received}
            {message.tx_hash && " · tx " + message.tx_hash}
          </span>
        </div>
      )}

      {problem && (
        <div className="mt-4 flex items-start gap-2 text-red">
          <XIcon className="mt-0.5" />
          <span>
            {status === "failed" &&
              (kind === "swap"
                ? "the swap failed on-chain — nothing was swapped (price moved past your minimum, or too late)"
                : kind === "token_transfer"
                  ? "the transfer failed on-chain — no " + message.asset + " was sent"
                  : "the transaction failed on-chain")}
            {status === "mismatch" && "the signed transaction did not match what you authorised"}
            {status === "stuck" && "the transaction is stuck — check MetaMask"}
          </span>
        </div>
      )}

      {status === "pending" && waiting && (
        <div className="mt-4 flex items-start gap-2 text-amber">
          <AlertIcon className="mt-0.5" />
          <span>sign the approval above first — this swap can be signed once it is confirmed</span>
        </div>
      )}

      {status === "pending" && (
        <div className="mt-4 flex gap-2">
          <button
            onClick={() => onReview(message)}
            disabled={!allPassed || waiting}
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

        {/* What signing does (explain mode), in the right half */}
        {explain.open && (
          <div className="min-w-0 border-line sm:w-1/2 sm:border-l sm:pl-4">
            <div className="mb-1.5 text-xs tracking-widest text-muted">WHAT SIGNING DOES</div>
            {explain.error && <div className="text-red">{explain.error}</div>}
            {!explain.lines && !explain.error && <div className="text-muted">…</div>}
            {explain.lines && (
              <ul className="flex flex-col gap-1.5 wrap-anywhere">
                {explain.lines.map((line, i) => (
                  <li key={i} className={line.includes("(untrusted)") ? "text-amber" : i === 0 ? "text-text" : "text-muted"}>
                    {line}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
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
      <div className="mb-3 text-xs tracking-widest text-blue">SAWAL</div>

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
