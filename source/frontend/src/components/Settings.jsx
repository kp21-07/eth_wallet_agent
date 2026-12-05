import { useEffect, useState } from "react";
import { getPolicy, savePolicy, buildPolicyMessage, getAccounts, saveSetup } from "../api.js";
import { signMessage } from "../wallet.js";
import { XIcon, AlertIcon } from "./Icons.jsx";
import Accounts from "./Accounts.jsx";
import { Box, boxed, EthField, Status, Toggle, Section } from "./Fields.jsx";
import AddressBook from "./AddressBook.jsx";
import ModelSettings from "./ModelSettings.jsx";

// "Settings" page. Also the first-run screen: until the user finishes (or skips) it, the app
// opens here instead of the chat.
//
//   YOUR ACCOUNTS     the addresses you send from, each with its own limits (Accounts.jsx)
//   SHARED SETTINGS   total per day for all accounts, typed confirmation, address-book-only
//   ADDRESS BOOK      the people you pay (AddressBook.jsx)
//   MODEL & SPEED     which local models run and how fast; content limits (ModelSettings.jsx).
//                     Not on the first-run screen, to keep it short.
//
// Every limit is signed in MetaMask: an account's limits by that account, the shared settings
// by any of your accounts. Standing permissions ("grants") are not built yet (TODO.md, P1).
export default function Settings({ firstRun, onDone, onWalletChanged }) {
  const [policy, setPolicy] = useState(null);
  const [mine, setMine] = useState(null); // GET /api/accounts
  const [error, setError] = useState(null);

  function reload() {
    getPolicy().then(setPolicy).catch((e) => setError(e.message));
    getAccounts().then(setMine).catch((e) => setError(e.message));
    onWalletChanged && onWalletChanged(); // the primary account is shown in the top bar
  }

  useEffect(reload, []);

  async function finish() {
    await saveSetup(true);
    onDone();
  }

  // The shared settings are signed by the primary account, or MetaMask's configured wallet
  // while there are no accounts yet.
  const primary = mine?.accounts.find((a) => a.primary);
  const signer = primary ? primary.address : mine?.configured_wallet;

  return (
    <main className="min-w-0 flex-1 overflow-y-auto px-6 py-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-6">
        <h1 className="text-lg font-semibold">{firstRun ? "Welcome — set up your wallet" : "Settings"}</h1>

        {firstRun && (
          <div className="flex flex-col gap-3 rounded-md border border-green/40 bg-green/5 p-4">
            <p>Add the accounts you send from and the people you pay. You can change this later in settings.</p>
            <div className="flex flex-wrap items-center gap-3">
              <button
                onClick={finish}
                disabled={!mine || mine.accounts.length === 0}
                className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
              >
                done
              </button>
              <button onClick={finish} className="text-muted hover:text-text">
                skip for now
              </button>
              {mine && mine.accounts.length === 0 && (
                <span className="text-xs text-muted">add an account to finish</span>
              )}
            </div>
          </div>
        )}

        {error && (
          <div className="flex items-start gap-2 text-red">
            <XIcon className="mt-0.5" /> <span>{error}</span>
          </div>
        )}

        {mine && <Accounts data={mine} onChanged={reload} forceOpen={firstRun} />}
        {policy && signer && <SharedSettings policy={policy} signer={signer} onSaved={reload} forceOpen={firstRun} />}
        <AddressBook forceOpen={firstRun} />
        {!firstRun && <ModelSettings signer={signer} />}
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------
// Shared settings. Saving = sign them in MetaMask, then send message + signature.
// ---------------------------------------------------------------------
function SharedSettings({ policy, signer, onSaved, forceOpen }) {
  const [shared, setShared] = useState(policy.shared);
  const [status, setStatus] = useState(null); // { ok: true/false, text: "..." }
  const [saving, setSaving] = useState(false);

  useEffect(() => setShared(policy.shared), [policy]);

  function change(field, value) {
    setShared({ ...shared, [field]: value });
    setStatus(null);
  }

  const changed = JSON.stringify(shared) !== JSON.stringify(policy.shared);
  const totalOn = shared.global_daily_max_eth !== null;
  const slippage = shared.max_slippage_pct ?? "1";
  const problem = [shared.typed_confirm_above_eth, ...(totalOn ? [shared.global_daily_max_eth] : [])].some(
    (v) => String(v).trim() === "" || isNaN(Number(v)) || Number(v) < 0,
  )
    ? "amounts must be numbers of 0 or more"
    : !/^\d{1,2}(\.\d{1,2})?$/.test(String(slippage)) || Number(slippage) <= 0 || Number(slippage) > 10
      ? "swap slippage must be a percentage above 0 and at most 10, like 1 or 0.5"
      : null;

  async function save() {
    setSaving(true);
    setStatus(null);
    try {
      const message = buildPolicyMessage(policy.version + 1, shared);
      const signature = await signMessage(message, signer); // MetaMask popup
      await savePolicy(message, signature);
      setStatus({ ok: true, text: "saved and signed" });
      onSaved();
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Section
      id="shared"
      title="LIMITS FOR ALL ACCOUNTS"
      open={forceOpen}
      summary={"confirm above " + policy.shared.typed_confirm_above_eth + " ETH" +
        (policy.shared.max_slippage_pct ? " · swaps ≤ " + policy.shared.max_slippage_pct + "% slippage" : "") +
        (policy.shared.global_daily_max_eth !== null ? " · " + policy.shared.global_daily_max_eth + " ETH / day total" : "")}
    >

      <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
        <Toggle
          label="limit the total per day across all accounts"
          checked={totalOn}
          onChange={(v) => change("global_daily_max_eth", v ? "0.50" : null)}
        />
        {totalOn && (
          <EthField
            label="total per day, all accounts"
            value={shared.global_daily_max_eth}
            onChange={(v) => change("global_daily_max_eth", v)}
          />
        )}
        <EthField
          label="type the amount to confirm above"
          value={shared.typed_confirm_above_eth}
          onChange={(v) => change("typed_confirm_above_eth", v)}
        />
        {/* Swaps: the minimum received is the price when the swap is built minus this much. */}
        <label className="flex items-center justify-between gap-4">
          <span>swaps: accept a price at most this much worse</span>
          <Box unit="%">
            <input
              value={slippage}
              onChange={(event) => change("max_slippage_pct", event.target.value)}
              inputMode="decimal"
              className={boxed}
            />
          </Box>
        </label>
        <Toggle
          label="only pay addresses in my address book"
          hint="refuse any other recipient, even one you type"
          checked={shared.only_address_book}
          onChange={(v) => change("only_address_book", v)}
        />
        {/* Hidden: "block unlimited token approvals" is still part of the signed policy (old saved
            policies must stay valid, and saving here keeps its value), but there is nothing for it
            to switch: the only approvals this wallet builds are for the exact amount of one swap,
            never unlimited, and a user can't ask for an approval in the chat.
        <Toggle
          label="block unlimited token approvals"
          hint="refuse approve() for unlimited amounts"
          checked={shared.block_unlimited_approvals}
          onChange={(v) => change("block_unlimited_approvals", v)}
        />
        */}

        {problem && (
          <div className="flex items-start gap-2 text-amber">
            <AlertIcon className="mt-0.5" /> <span>{problem}</span>
          </div>
        )}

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
                  <button onClick={() => setShared(policy.shared)} className="text-muted hover:text-text">
                    undo
                  </button>
                )}
                <span className="text-xs text-muted">signed by {signer.slice(0, 6)}…{signer.slice(-4)}</span>
              </>
            )}
            {status && <Status status={status} />}
          </div>
        )}
      </div>
    </Section>
  );
}
