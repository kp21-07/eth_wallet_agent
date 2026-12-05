// =====================================================================
//  Accounts.jsx  —  "your accounts" section of the settings page: the addresses you send FROM
// =====================================================================
//
//    YOUR ACCOUNTS
//    ┌──────────────────────────────────────────────────────────────────────┐
//    │ main  primary   0xf39F…(full address)…2266   0.10 / tx · 0.25 / day 🗑 │
//    │ savings         0x9b2E…(full address)…c41D   0.50 / tx · 1.00 / day 🗑 │
//    │   ┌ edit panel (click a row): name, address, limits, make primary ┐ │
//    │ [ name ] [ 0x… address ] [use MetaMask's account] [add · sign in MetaMask] │
//    └──────────────────────────────────────────────────────────────────────┘
//
//  Adding an account, or changing its address, asks MetaMask to sign a short message FROM
//  THAT ACCOUNT (proof you hold it; no gas). Its limits are signed by that account too, so
//  MetaMask must be switched to it (the error says so if it isn't).
// =====================================================================

import { useState } from "react";
import {
  getAccounts,
  addAccount,
  updateAccount,
  makePrimaryAccount,
  deleteAccount,
  buildOwnershipMessage,
  buildAccountLimitsMessage,
  savePolicy,
} from "../api.js";
import { signMessage, currentAccount } from "../wallet.js";
import { XIcon } from "./Icons.jsx";
import { EthField, Status, RemoveButton, Section } from "./Fields.jsx";

export default function Accounts({ data, onChanged, forceOpen }) {
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(null); // name of the account whose edit panel is open

  // Errors from the edit panel are shown inside it (showBelow = false); the list reloads
  // either way, since a save can half-succeed (address changed, limits signature refused).
  async function run(action, showBelow = true) {
    setError(null);
    try {
      await action();
      setOpen(null);
    } catch (e) {
      if (showBelow) setError(e.message);
      throw e;
    } finally {
      onChanged();
    }
  }

  return (
    <Section
      id="accounts"
      title="YOUR ACCOUNTS"
      defaultOpen
      open={forceOpen}
      summary={data.accounts.length + " · primary " + (data.accounts.find((a) => a.primary)?.name ?? "none")}
    >

      <div className="flex flex-col rounded-md border border-line bg-panel">
        {data.accounts.length === 0 && (
          <div className="border-b border-line px-4 py-3 text-muted">
            No accounts yet — payments will ask to use MetaMask's wallet ({data.configured_wallet.slice(0, 6)}…
            {data.configured_wallet.slice(-4)}).
          </div>
        )}

        {data.accounts.map((account) => (
          <div key={account.address} className="flex flex-col border-b border-line">
            <AccountRow
              account={account}
              open={open === account.name}
              onToggle={() => setOpen(open === account.name ? null : account.name)}
              onRemove={() => run(() => deleteAccount(account.name)).catch(() => {})}
            />
            {open === account.name && (
              <EditPanel
                account={account}
                onSave={(change) => run(() => saveAccount(account, change), false)}
                onPrimary={() => run(() => makePrimaryAccount(account.name), false)}
                onCancel={() => setOpen(null)}
              />
            )}
          </div>
        ))}

        <AccountForm
          start={{ name: data.accounts.length === 0 ? "main" : "", address: "" }}
          button="add · sign in MetaMask"
          clearAfter
          onSubmit={(name, address) => run(() => proveAndAdd(name, address), false)}
        />

        {error && (
          <div className="flex items-start gap-2 border-t border-line px-4 py-3 text-red">
            <XIcon className="mt-0.5" /> <span>{error}</span>
          </div>
        )}
      </div>
    </Section>
  );
}

// MetaMask signs "this account is mine" from the account itself, then the backend checks it.
async function proveAndAdd(name, address) {
  const message = buildOwnershipMessage(name, address);
  const signature = await signMessage(message, address);
  return addAccount(name, address, message, signature);
}

// One "save" in the edit panel. Up to two MetaMask signatures:
//   1. a new address proves itself (a rename alone needs no signature)
//   2. changed limits are signed by the account (the new address, if it changed)
async function saveAccount(account, { name, address, limits }) {
  const newAddress = address.toLowerCase() !== account.address.toLowerCase();
  if (newAddress) {
    const message = buildOwnershipMessage(name, address);
    const signature = await signMessage(message, address);
    await updateAccount(account.name, { name, address, message, signature });
  } else if (name !== account.name) {
    await updateAccount(account.name, { name });
  }

  const limitsChanged =
    String(limits.per_tx_max_eth) !== String(account.limits.per_tx_max_eth) ||
    String(limits.daily_max_eth) !== String(account.limits.daily_max_eth);
  if (!limitsChanged) return;

  // The limits are kept per address, so a new address has its own version count.
  let version = account.limits_version;
  if (newAddress) {
    const fresh = (await getAccounts()).accounts.find((a) => a.address.toLowerCase() === address.toLowerCase());
    version = fresh ? fresh.limits_version : 1;
  }
  const message = buildAccountLimitsMessage(address, version + 1, limits);
  const signature = await signMessage(message, address);
  return savePolicy(message, signature);
}

// Click anywhere on the row to open (or close) its edit panel; the trash icon removes it.
function AccountRow({ account, open, onToggle, onRemove }) {
  const signed = account.limits_version > 1;
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onToggle}
      onKeyDown={(event) => (event.key === "Enter" || event.key === " ") && event.target === event.currentTarget && onToggle()}
      title="click to edit"
      className={
        "flex cursor-pointer flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 outline-none hover:bg-bg/60 focus-visible:bg-bg/60 " +
        (open ? "bg-bg/60" : "")
      }
    >
      <span className="flex w-36 shrink-0 items-center gap-2">
        <span className="truncate font-semibold" title={account.name}>
          {account.name}
        </span>
        {account.primary && <span className="rounded border border-green/50 px-1.5 text-xs text-green">primary</span>}
      </span>
      <span className="min-w-0 flex-1 break-all text-muted">{account.address}</span>
      <span className="shrink-0 text-xs text-muted" title={signed ? "limits signed by this account" : "default limits"}>
        {account.limits.per_tx_max_eth} / tx · {account.limits.daily_max_eth} / day {signed ? "" : "(default)"}
      </span>
      <RemoveButton onRemove={onRemove} what={"remove " + account.name} />
    </div>
  );
}

// Name, address and limits in one panel, with one save.
function EditPanel({ account, onSave, onPrimary, onCancel }) {
  const [name, setName] = useState(account.name);
  const [address, setAddress] = useState(account.address);
  const [limits, setLimits] = useState(account.limits);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);

  const addressOk = /^0x[0-9a-fA-F]{40}$/.test(address.trim());
  const limitsBad = [limits.per_tx_max_eth, limits.daily_max_eth].some(
    (v) => String(v).trim() === "" || isNaN(Number(v)) || Number(v) < 0,
  );
  const problem = !name.trim()
    ? "name is empty"
    : !addressOk
      ? "address should be 0x followed by 40 characters (0-9, a-f)"
      : limitsBad
        ? "limits must be numbers of 0 or more"
        : Number(limits.daily_max_eth) < Number(limits.per_tx_max_eth)
          ? "max per day is lower than max per transaction"
          : null;

  const newAddress = address.trim().toLowerCase() !== account.address.toLowerCase();
  const limitsChanged =
    String(limits.per_tx_max_eth) !== String(account.limits.per_tx_max_eth) ||
    String(limits.daily_max_eth) !== String(account.limits.daily_max_eth);
  const changed = name.trim() !== account.name || newAddress || limitsChanged;
  const signs = newAddress || limitsChanged;

  async function fromMetaMask() {
    setStatus(null);
    try {
      setAddress(await currentAccount());
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    }
  }

  async function act(action) {
    setBusy(true);
    setStatus(null);
    try {
      await action();
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-4 mb-3 flex flex-col gap-3 rounded border border-line bg-bg p-3">
      <div className="flex flex-wrap items-center gap-2">
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="name"
          maxLength={40}
          spellCheck={false}
          autoFocus
          className="w-36 shrink-0 rounded border border-line bg-panel px-3 py-1.5 outline-none focus:border-muted"
        />
        <input
          value={address}
          onChange={(event) => setAddress(event.target.value)}
          placeholder="0x… address"
          spellCheck={false}
          className={
            "min-w-0 flex-1 rounded border bg-panel px-3 py-1.5 outline-none " +
            (addressOk ? "border-line focus:border-muted" : "border-red")
          }
        />
        <button type="button" onClick={fromMetaMask} className="text-xs text-muted hover:text-text">
          use MetaMask's account
        </button>
      </div>

      <EthField label="max per transaction" value={limits.per_tx_max_eth} onChange={(v) => setLimits({ ...limits, per_tx_max_eth: v })} />
      <EthField label="max per day (24 h)" value={limits.daily_max_eth} onChange={(v) => setLimits({ ...limits, daily_max_eth: v })} />

      {problem && <span className="text-xs text-amber">{problem}</span>}

      <div className="flex flex-wrap items-center gap-3">
        <button
          onClick={() => act(() => onSave({ name: name.trim(), address: address.trim(), limits }))}
          disabled={busy || !changed || problem !== null}
          className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
        >
          {busy ? "sign in MetaMask…" : signs ? "save · sign in MetaMask" : "save"}
        </button>
        <button onClick={onCancel} className="text-muted hover:text-text">
          cancel
        </button>
        {!account.primary && (
          <button onClick={() => act(onPrimary)} disabled={busy} className="text-muted hover:text-text">
            make primary
          </button>
        )}
        {signs && (
          <span className="text-xs text-muted">
            {newAddress ? "signed by the new address" : "MetaMask must be on this account"}
          </span>
        )}
        {status && <Status status={status} />}
      </div>
    </div>
  );
}

// Name + address row for adding an account (proved by signing from it).
function AccountForm({ start, button, clearAfter, onSubmit, onCancel }) {
  const [name, setName] = useState(start.name);
  const [address, setAddress] = useState(start.address);
  const [problem, setProblem] = useState(null);
  const [busy, setBusy] = useState(false);

  const addressOk = /^0x[0-9a-fA-F]{40}$/.test(address.trim());
  const canSubmit = name.trim() !== "" && addressOk && !busy;

  async function fromMetaMask() {
    setProblem(null);
    try {
      setAddress(await currentAccount());
    } catch (e) {
      setProblem(e.message);
    }
  }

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
    <form onSubmit={submit} className="flex flex-col gap-2 px-4 py-3">
      <div className="flex flex-wrap gap-2">
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="name, e.g. savings"
          maxLength={40}
          spellCheck={false}
          className="w-36 shrink-0 rounded border border-line bg-bg px-3 py-1.5 outline-none focus:border-muted"
        />
        <input
          value={address}
          onChange={(event) => setAddress(event.target.value)}
          placeholder="0x… address"
          spellCheck={false}
          className={
            "min-w-0 flex-1 rounded border bg-bg px-3 py-1.5 outline-none " +
            (address.trim() && !addressOk ? "border-red" : "border-line focus:border-muted")
          }
        />
        <button type="button" onClick={fromMetaMask} className="text-xs text-muted hover:text-text">
          use MetaMask's account
        </button>
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
        >
          {busy ? "sign in MetaMask…" : button}
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel} className="text-muted hover:text-text">
            cancel
          </button>
        )}
      </div>
      {address.trim() && !addressOk && (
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
