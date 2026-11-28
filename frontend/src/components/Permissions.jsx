import { useEffect, useState } from "react";
import { getPolicy, savePolicy, buildPolicyMessage } from "../api.js";
import { signMessage } from "../wallet.js";
import { CheckIcon, XIcon, AlertIcon } from "./Icons.jsx";
import AddressBook from "./AddressBook.jsx";

// "Permissions & limits" page (design 04): the spending limits (save = sign in MetaMask)
// and the address book (saved contacts, see AddressBook.jsx).
// Standing permissions ("grants") are not built yet (TODO.md, P1).
//
// Everything is loaded from the backend; this page only shows it and
// sends the user's decisions back.
export default function Permissions({ wallet }) {
  const [policy, setPolicy] = useState(null);
  const [error, setError] = useState(null);

  // Load (or reload) the policy from the backend.
  function reload() {
    getPolicy().then(setPolicy).catch((e) => setError(e.message));
  }

  useEffect(reload, []);

  return (
    <main className="min-w-0 flex-1 overflow-y-auto px-6 py-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-6">
        <h1 className="text-lg font-semibold">Permissions &amp; limits</h1>

        {error && (
          <div className="flex items-start gap-2 text-red">
            <XIcon className="mt-0.5" /> <span>{error}</span>
          </div>
        )}

        {policy && wallet && <SpendingLimits policy={policy} wallet={wallet} onSaved={reload} />}

        <AddressBook />

        <p className="text-xs text-muted">
          The model can only explain and prepare actions. Signing always happens in MetaMask, by you.
        </p>
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------
// Form for the spending limits. Saving = sign the new policy in MetaMask,
// then send message + signature to the backend.
// ---------------------------------------------------------------------
function SpendingLimits({ policy, wallet, onSaved }) {
  const [limits, setLimits] = useState(policy.limits);
  const [status, setStatus] = useState(null); // { ok: true/false, text: "..." }
  const [saving, setSaving] = useState(false);

  // If the backend's policy changes (e.g. after saving), show the new values.
  useEffect(() => setLimits(policy.limits), [policy]);

  // Update one field, e.g. change("daily_max_eth", "0.30").
  function change(field, value) {
    setLimits({ ...limits, [field]: value });
    setStatus(null);
  }

  const changed = JSON.stringify(limits) !== JSON.stringify(policy.limits);
  const problem = findProblem(limits);

  async function save() {
    setSaving(true);
    setStatus(null);
    try {
      const version = policy.version + 1;
      const message = buildPolicyMessage(version, limits);
      const signature = await signMessage(message, wallet.address); // MetaMask popup
      await savePolicy(message, signature);
      setStatus({ ok: true, text: "saved and signed by your wallet" });
      onSaved();
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <h2 className="mb-2 text-xs tracking-widest text-muted">SPENDING LIMITS</h2>

      <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
        <EthField label="max per transaction" value={limits.per_tx_max_eth} onChange={(v) => change("per_tx_max_eth", v)} />
        <EthField label="max per day" value={limits.daily_max_eth} onChange={(v) => change("daily_max_eth", v)} />
        <EthField
          label="type the amount to confirm above"
          value={limits.typed_confirm_above_eth}
          onChange={(v) => change("typed_confirm_above_eth", v)}
        />
        <Toggle
          label="only pay addresses in my address book"
          hint="a payment to any address that isn't a saved contact below is refused, even one you type"
          checked={limits.only_address_book}
          onChange={(v) => change("only_address_book", v)}
        />
        {/* Still part of the signed policy (old saved policies must stay valid), but there is no
            token approve() action to block yet, so it can't be changed here. */}
        <Toggle
          label="block unlimited token approvals"
          hint="no token approvals exist yet — this wallet can only send ETH"
          checked={limits.block_unlimited_approvals}
          disabled
        />

        {problem && (
          <div className="flex items-start gap-2 text-amber">
            <AlertIcon className="mt-0.5" /> <span>{problem}</span>
          </div>
        )}

        {/* Save row only appears once something was changed */}
        {(changed || status) && (
          <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3">
            {changed && (
              <>
                <button
                  onClick={save}
                  disabled={problem !== null || saving}
                  className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
                >
                  {saving ? "sign in MetaMask…" : "save"}
                </button>
                {!saving && (
                  <button onClick={() => setLimits(policy.limits)} className="text-muted hover:text-text">
                    undo
                  </button>
                )}
              </>
            )}

            {status && (
              <span className={"flex items-center gap-2 " + (status.ok ? "text-green" : "text-red")}>
                {status.ok ? <CheckIcon /> : <XIcon />} {status.text}
              </span>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

// Returns a message if the limits don't make sense, otherwise null.
// (Just to help the user — the backend validates again.)
function findProblem(limits) {
  const values = [limits.per_tx_max_eth, limits.daily_max_eth, limits.typed_confirm_above_eth];
  for (const value of values) {
    if (value.trim() === "" || isNaN(Number(value)) || Number(value) < 0) {
      return "limits must be numbers of 0 or more";
    }
  }
  if (Number(limits.daily_max_eth) < Number(limits.per_tx_max_eth)) {
    return "max per day is lower than max per transaction";
  }
  return null;
}

// "label ........ [ 0.10 ETH ]"
function EthField({ label, value, onChange }) {
  return (
    <label className="flex items-center justify-between gap-4">
      <span>{label}</span>
      <span className="flex w-32 items-center rounded border border-line bg-bg px-3 py-1.5 focus-within:border-muted">
        <input
          value={value}
          onChange={(event) => onChange(event.target.value)}
          inputMode="decimal"
          className="w-full min-w-0 bg-transparent outline-none"
        />
        <span className="text-muted">ETH</span>
      </span>
    </label>
  );
}

// "label .............. [✓]"   (optional grey hint line under the label)
function Toggle({ label, hint, checked, onChange, disabled }) {
  return (
    <label
      className={
        "flex items-center justify-between gap-4 " + (disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer")
      }
    >
      <span className="flex flex-col">
        <span>{label}</span>
        {hint && <span className="text-xs text-muted">{hint}</span>}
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
