import { useEffect, useState } from "react";
import { getContacts, addContact, updateContact, deleteContact } from "../api.js";
import { XIcon } from "./Icons.jsx";

// "Address book" section of the permissions page.
//
//   ADDRESS BOOK
//   ┌──────────────────────────────────────────────────────┐
//   │ Alice      0x70997970C51812dc3A010C7d01b50e0d17dc79C8  added 28/11/2026  edit  remove │
//   │ ravi.eth   0x9b2E4c1a77d0e3f5b6a8c9d0e1f2a3b4c5d6c41D   edit  remove │
//   │ [ name ] [ 0x… address ]                          [add] │
//   └──────────────────────────────────────────────────────┘
//
// "pay Alice" in the console uses these. The backend checks every value again;
// its error text (e.g. "a contact named 'Alice' already exists") is shown as-is.
export default function AddressBook() {
  const [contacts, setContacts] = useState(null); // null = still loading
  const [editing, setEditing] = useState(null); // name of the row being edited
  const [error, setError] = useState(null);

  function reload() {
    getContacts()
      .then((result) => setContacts(result.contacts))
      .catch((e) => setError(e.message));
  }

  useEffect(reload, []);

  // Run one change (add / update / remove), then reload the list.
  // Errors are thrown back so the form that called this can show them.
  async function change(action) {
    setError(null);
    await action();
    setEditing(null);
    reload();
  }

  return (
    <section>
      <h2 className="mb-2 text-xs tracking-widest text-muted">ADDRESS BOOK</h2>

      <div className="flex flex-col rounded-md border border-line bg-panel">
        {contacts === null && !error && <div className="px-4 py-3 text-muted">loading…</div>}

        {contacts && contacts.length === 0 && (
          <div className="px-4 py-3 text-muted">no saved addresses yet</div>
        )}

        {contacts &&
          contacts.map((contact) =>
            editing === contact.name ? (
              <ContactForm
                key={contact.name}
                start={contact}
                button="save"
                onSubmit={(name, address) => change(() => updateContact(contact.name, name, address))}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <ContactRow
                key={contact.name}
                contact={contact}
                onEdit={() => setEditing(contact.name)}
                onRemove={() =>
                  change(() => deleteContact(contact.name)).catch((e) => setError(e.message))
                }
              />
            )
          )}

        {/* Add a new contact (always the last row) */}
        <ContactForm
          start={{ name: "", address: "" }}
          button="add"
          clearAfter
          onSubmit={(name, address) => change(() => addContact(name, address))}
        />

        {error && (
          <div className="flex items-start gap-2 border-t border-line px-4 py-3 text-red">
            <XIcon className="mt-0.5" /> <span>{error}</span>
          </div>
        )}
      </div>
    </section>
  );
}

// One saved contact. The address is shown in full: it's what the user compares.
// "remove" asks once more before deleting.
function ContactRow({ contact, onEdit, onRemove }) {
  const [confirming, setConfirming] = useState(false);

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-line px-4 py-3">
      <span className="w-28 shrink-0 truncate font-semibold" title={contact.name}>
        {contact.name}
      </span>
      <span className="min-w-0 flex-1 break-all text-muted select-all">{contact.address}</span>
      <span className="shrink-0 text-xs text-muted" title="when this contact was saved">
        {contact.added_at ? "added " + new Date(contact.added_at * 1000).toLocaleDateString() : ""}
      </span>

      {confirming ? (
        <span className="flex items-center gap-3">
          <span className="text-red">remove?</span>
          <button onClick={onRemove} className="text-red hover:brightness-125">
            yes
          </button>
          <button onClick={() => setConfirming(false)} className="text-muted hover:text-text">
            no
          </button>
        </span>
      ) : (
        <span className="flex items-center gap-3">
          <button onClick={onEdit} className="text-muted hover:text-text">
            edit
          </button>
          <button onClick={() => setConfirming(true)} className="text-muted hover:text-red">
            remove
          </button>
        </span>
      )}
    </div>
  );
}

// Name + address inputs. Used for "add" (empty) and "edit" (pre-filled).
function ContactForm({ start, button, clearAfter, onSubmit, onCancel }) {
  const [name, setName] = useState(start.name);
  const [address, setAddress] = useState(start.address);
  const [problem, setProblem] = useState(null); // error from the backend for this form
  const [busy, setBusy] = useState(false);

  // Quick checks so obvious mistakes are caught before sending.
  const addressOk = /^0x[0-9a-fA-F]{40}$/.test(address.trim());
  const typedAddress = address.trim() !== "";
  const canSubmit = name.trim() !== "" && addressOk && !busy;

  async function submit(event) {
    event.preventDefault();
    if (!canSubmit) return;
    setProblem(null);
    setBusy(true);
    try {
      await onSubmit(name.trim(), address.trim());
      if (clearAfter) {
        setName("");
        setAddress("");
      }
    } catch (e) {
      setProblem(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2 border-b border-line px-4 py-3 last:border-b-0">
      <div className="flex flex-wrap gap-2">
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="name"
          maxLength={40}
          spellCheck={false}
          autoFocus={!clearAfter}
          className="w-28 shrink-0 rounded border border-line bg-bg px-3 py-1.5 outline-none focus:border-muted"
        />
        <input
          value={address}
          onChange={(event) => setAddress(event.target.value)}
          placeholder="0x… address (42 characters)"
          spellCheck={false}
          className={
            "min-w-0 flex-1 rounded border bg-bg px-3 py-1.5 outline-none " +
            (typedAddress && !addressOk ? "border-red" : "border-line focus:border-muted")
          }
        />
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
        >
          {busy ? "…" : button}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel} className="text-muted hover:text-text">
            cancel
          </button>
        )}
      </div>

      {typedAddress && !addressOk && (
        <span className="text-xs text-red">should be 0x followed by 40 characters (0-9, a-f)</span>
      )}
      {problem && (
        <span className="flex items-center gap-2 text-xs text-red">
          <XIcon /> {problem}
        </span>
      )}
    </form>
  );
}
