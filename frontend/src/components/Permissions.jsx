import { useEffect, useState } from "react";
import { getPolicy, savePolicy, buildPolicyMessage, getGrants, revokeGrant, answerGrantRequest } from "../api.js";
import { signMessage } from "../wallet.js";
import { CheckIcon, XIcon, AlertIcon } from "./Icons.jsx";

// "Permissions & limits" page (design 04), top to bottom:
//   1. grant request (approve / deny)   ← only if one is waiting
//   2. active grants (revoke)
//   3. spending limits (save = sign in MetaMask)
//
// Everything is loaded from the backend; this page only shows it and
// sends the user's decisions back.
export default function Permissions({ wallet }) {
  const [policy, setPolicy] = useState(null);
  const [grants, setGrants] = useState(null);
  const [error, setError] = useState(null);

  // Load (or reload) policy + grants from the backend.
  function reload() {
    getPolicy().then(setPolicy).catch((e) => setError(e.message));
    getGrants().then(setGrants).catch((e) => setError(e.message));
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

        {grants &&
          grants.requests.map((request) => (
            <GrantRequest key={request.id} request={request} onDone={reload} />
          ))}

        {grants && <ActiveGrants grants={grants.active} onChange={reload} />}

        {policy && wallet && <SpendingLimits policy={policy} wallet={wallet} onSaved={reload} />}

        <p className="text-xs text-muted">
          The model can only explain and prepare actions. Signing always happens in MetaMask, by you.
        </p>
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------
// Amber box: a session is asking for a standing permission.
// ---------------------------------------------------------------------
function GrantRequest({ request, onDone }) {
  const [busy, setBusy] = useState(false);

  async function answer(approve) {
    setBusy(true);
    try {
      await answerGrantRequest(request.id, approve);
      onDone();
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-md border border-amber bg-amber/5 p-4">
      <div className="text-amber">"{request.session}" is asking for permission</div>
      <div className="mt-1">{request.summary}</div>
      <div className="mt-1 text-xs text-muted">{request.details}</div>

      <div className="mt-3 flex gap-2">
        <button
          onClick={() => answer(true)}
          disabled={busy}
          className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
        >
          approve
        </button>
        <button
          onClick={() => answer(false)}
          disabled={busy}
          className="rounded border border-line px-4 py-1.5 text-muted hover:text-text disabled:opacity-40"
        >
          deny
        </button>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------
// List of permissions currently in force, each with a revoke button.
// ---------------------------------------------------------------------
function ActiveGrants({ grants, onChange }) {
  async function revoke(grant) {
    if (!window.confirm("Revoke " + grant.scope + " → " + grant.target + "?")) return;
    await revokeGrant(grant.id);
    onChange();
  }

  return (
    <section>
      <h2 className="mb-2 text-xs tracking-widest text-muted">ACTIVE GRANTS</h2>

      {grants.length === 0 && <div className="text-muted">None.</div>}

      <ul className="divide-y divide-line rounded-md border border-line bg-panel">
        {grants.map((grant) => (
          <li key={grant.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
            <div className="min-w-48 flex-1">
              <div>{grant.scope}</div>
              <div className="text-xs text-muted">
                {grant.target} · {grant.limit} · expires {grant.expires}
              </div>
            </div>

            <div className="w-28 text-xs text-muted">
              used {grant.used}
              {grant.used_fraction !== null && <UsageBar fraction={grant.used_fraction} />}
            </div>

            <button onClick={() => revoke(grant)} className="text-red hover:underline">
              revoke
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

// Thin bar under "used". Turns amber when nearly used up.
function UsageBar({ fraction }) {
  const color = fraction > 0.8 ? "bg-amber" : "bg-green";
  return (
    <div className="mt-1 h-1 rounded bg-line">
      <div className={"h-1 rounded " + color} style={{ width: Math.min(fraction, 1) * 100 + "%" }} />
    </div>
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
          checked={limits.only_address_book}
          onChange={(v) => change("only_address_book", v)}
        />
        <Toggle
          label="block unlimited token approvals"
          checked={limits.block_unlimited_approvals}
          onChange={(v) => change("block_unlimited_approvals", v)}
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

// "label .............. [✓]"
function Toggle({ label, checked, onChange }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-4">
      <span>{label}</span>
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="h-4 w-4 cursor-pointer accent-green"
      />
    </label>
  );
}
