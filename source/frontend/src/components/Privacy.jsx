// =====================================================================
//  Privacy.jsx  —  the privacy page: who can see what, this machine, history
// =====================================================================
//
//  Top to bottom:
//    1. what left this machine  (per party, summed from the DISCLOSED audit entries;
//                                without that summary: the fixed who-can-see-what table)
//    2. this machine            (what runs locally + log redaction toggle)
//    3. history                 (the audit log grouped per payment / request,
//                                filter + export .json / .md)
//
//  Everything comes from the backend. Export is done here in the browser,
//  from the data already loaded — nothing extra is sent anywhere.
// =====================================================================

import { useEffect, useState } from "react";
import { getPrivacy, saveLogSettings, getHistory } from "../api.js";
import { XIcon, AlertIcon, ChevronIcon, Dot } from "./Icons.jsx";
import { Section } from "./Fields.jsx"; // same collapsible sections as the settings page

export default function Privacy() {
  const [privacy, setPrivacy] = useState(null);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState(null);

  function reload() {
    getPrivacy().then(setPrivacy).catch((e) => setError(e.message));
    getHistory().then(setHistory).catch((e) => setError(e.message));
  }

  useEffect(reload, []);

  return (
    <main className="min-w-0 flex-1 overflow-y-auto px-6 py-8">
      <div className="mx-auto flex max-w-3xl flex-col gap-8">
        <h1 className="text-lg font-semibold">Privacy</h1>

        {error && (
          <div className="flex items-start gap-2 text-red">
            <XIcon className="mt-0.5" /> <span>{error}</span>
          </div>
        )}

        {privacy && (privacy.disclosed ? <Disclosed summary={privacy.disclosed} /> : <Ledger ledger={privacy.ledger} />)}
        {privacy && <LocalSetup settings={privacy.settings} onSaved={reload} />}
        {history && <History history={history} ledger={privacy?.ledger} disclosed={privacy?.disclosed} />}
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------
// 1. What left this machine: one row per party (and host), built from what
//    actually happened. Amber = it left this machine, green = it stayed.
// ---------------------------------------------------------------------
const LEVEL_COLORS = { public: "text-amber", remote: "text-amber", local: "text-green" };

// One line per party: who · what it saw · where (and how often). Hover a row for why.
function Disclosed({ summary }) {
  return (
    <Section
      id="privacy-left"
      title="WHO CAN SEE WHAT"
      defaultOpen
      summary={summary.parties.map((row) => row.party).filter((p, i, all) => all.indexOf(p) === i).join(" · ")}
      extra={summary.since && <span className="text-xs text-muted">since {summary.since}</span>}
    >
      <ul className="divide-y divide-line rounded-md border border-line bg-panel">
        {summary.parties.map((row) => (
          <li
            key={row.party + " " + row.where}
            title={row.why}
            className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 px-4 py-2.5"
          >
            <span className={"w-28 shrink-0 " + (LEVEL_COLORS[row.level] || "text-text")}>{row.party}</span>
            <span className="min-w-0 flex-1 wrap-anywhere">{row.seen.join(", ")}</span>
            <span className="text-xs text-muted">
              {row.where}
              {row.count !== null && " · " + row.count + "×"}
            </span>
          </li>
        ))}
      </ul>

      {summary.never_left.length > 0 && (
        <p className="mt-2 text-xs text-muted wrap-anywhere">
          <span className="text-green">never left</span> {summary.never_left.join(" · ")}
        </p>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------------
// 1 (fallback when GET /api/privacy has no `disclosed`). Table: rows = kinds of data,
//    columns = who might see it.
// ---------------------------------------------------------------------
function Ledger({ ledger }) {
  return (
    <Section id="privacy-ledger" title="WHO CAN SEE WHAT" defaultOpen summary="per party">
      <p className="mb-3 text-xs text-muted">
        <span className="text-green">green</span> = not shared ·{" "}
        <span className="text-amber">amber</span> = shared, fully or partly
      </p>

      <div className="overflow-x-auto rounded-md border border-line bg-panel">
        <table className="w-full min-w-150 text-left">
          <thead>
            <tr className="text-muted">
              <th className="px-4 py-2.5 font-normal" />
              {ledger.parties.map((party) => (
                <th key={party} className="px-3 py-2.5 font-normal">
                  {party}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ledger.rows.map((row) => (
              <tr key={row.data} className="border-t border-line">
                <td className="px-4 py-2.5">{row.data}</td>
                {row.access.map((value, i) => (
                  <td key={i} className={"px-3 py-2.5 " + accessColor(value)}>
                    {value}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

function accessColor(value) {
  const notShared = ["no", "never", "n/a"];
  return notShared.includes(value) ? "text-green" : "text-amber";
}

// ---------------------------------------------------------------------
// 2. This machine: whether model, node and signer all run locally, and whether
//    logs keep names and memos.
// ---------------------------------------------------------------------
function LocalSetup({ settings, onSaved }) {
  const [saving, setSaving] = useState(false);

  async function toggleRedaction(value) {
    setSaving(true);
    try {
      await saveLogSettings({ redact_logs: value });
      onSaved(); // reload: the ledger's "logs" column depends on this
    } finally {
      setSaving(false);
    }
  }

  return (
    <Section
      id="privacy-machine"
      title="THIS MACHINE"
      defaultOpen
      summary={settings.all_local === false ? "not everything is local" : "everything runs locally"}
    >
      <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
        {/* Only claim "local" when the backend says so: a remote node or model sees your IP. */}
        {settings.all_local === false ? (
          <div className="flex items-start gap-2 text-amber">
            <AlertIcon className="mt-0.5" />
            <span>
              not everything runs on this machine: {settings.remote.join(", ")}
              <span className="text-muted"> · these see your IP address and what is sent to them</span>
            </span>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <Dot />
            <span>
              model, node ({settings.node}) and signer all run locally
              <span className="text-muted"> · outside this machine: only the public chain and pages you link</span>
            </span>
          </div>
        )}

        <label className="flex cursor-pointer items-center justify-between gap-4 border-t border-line pt-3">
          <span>remove names and memos before logging</span>
          <input
            type="checkbox"
            checked={settings.redact_logs}
            onChange={(event) => toggleRedaction(event.target.checked)}
            disabled={saving}
            className="h-4 w-4 accent-green"
          />
        </label>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------
// 3. History: the audit log grouped per payment or request, newest first.
//    One plain box per group; a payment's box starts with its summary.
// ---------------------------------------------------------------------
const EVENT_COLORS = {
  PROPOSED: "text-blue",
  CLARIFIED: "text-amber",
  AUTHORISED: "text-amber",
  VALIDATED: "text-green",
  SIGNED: "text-green",
  CONFIRMED: "text-green",
  DISCLOSED: "text-purple",
  BLOCKED: "text-red",
  FAILED: "text-red",
};

// Payment status → colour: done green, still open amber, went wrong red.
const STATUS_COLORS = {
  confirmed: "text-green",
  pending: "text-amber",
  authorised: "text-amber",
  submitted: "text-amber",
  failed: "text-red",
  mismatch: "text-red",
  stuck: "text-red",
  cancelled: "text-muted",
};

// Groups without a payment: a short label next to their title.
const KIND_COLORS = { blocked: "text-red", question: "text-amber" };

// Filters for the history. "other" = reads, questions, settings.
const TYPES = { all: "all types", payment: "payments", blocked: "blocked", other: "other" };
const PERIODS = { all: "all time", 1: "today", 7: "last 7 days", 30: "last 30 days" };
const LIMITS = { 20: "show 20", 50: "show 50", 100: "show 100", all: "show all" };

// Does the group's last activity fall in the period? (A payment proposed last week but
// confirmed today counts as today.) Entries saved without a date only show under "all time".
function inPeriod(group, period) {
  if (period === "all") return true;
  const when = new Date(group.updated.replace(" ", "T"));
  if (isNaN(when)) return false;
  const start = new Date();
  start.setHours(0, 0, 0, 0); // today 00:00, local time
  start.setDate(start.getDate() - (Number(period) - 1));
  return when >= start;
}

function ofType(group, type) {
  if (type === "all") return true;
  if (type === "payment" || type === "blocked") return group.kind === type;
  return group.kind !== "payment" && group.kind !== "blocked";
}

function History({ history, ledger, disclosed }) {
  const [filter, setFilter] = useState("");
  const [type, setType] = useState("payment"); // payments first: reads and settings are clutter
  const [period, setPeriod] = useState("all");
  const [limit, setLimit] = useState("20");

  // Keep groups where anything contains the filter text, e.g. "a41f", "blocked" or "confirmed",
  // of the chosen type and period; then show the newest `limit` of them.
  const needle = filter.trim().toLowerCase();
  const matching = history.filter(
    (group) =>
      ofType(group, type) && inPeriod(group, period) && JSON.stringify(group).toLowerCase().includes(needle)
  );
  const shown = limit === "all" ? matching : matching.slice(0, Number(limit));
  // Part of each group's key: changing a filter re-mounts the list, so the new results start collapsed.
  const filterKey = [needle, type, period].join("|");

  return (
    <Section
      id="privacy-history"
      title="HISTORY · stored on this machine"
      defaultOpen
      count={history.length}
      summary={history[0] && "latest " + history[0].updated}
      extra={
        <div className="flex items-center gap-2">
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="filter, e.g. a41f"
            className="w-40 rounded border border-line bg-bg px-3 py-1 outline-none focus:border-muted"
          />
          <button onClick={() => exportJson(history, ledger, disclosed)} className="text-muted hover:text-text">
            .json
          </button>
          <button onClick={() => exportMarkdown(history, ledger, disclosed)} className="text-muted hover:text-text">
            .md
          </button>
        </div>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Choice value={type} options={TYPES} onChange={setType} label="type" />
        <Choice value={period} options={PERIODS} onChange={setPeriod} label="time frame" />
        <Choice value={limit} options={LIMITS} onChange={setLimit} label="how many" />
      </div>

      {shown.length === 0 && (
        <div className="rounded-md border border-line bg-panel px-4 py-3 text-muted">No entries.</div>
      )}
      <ul className="flex flex-col gap-3">
        {shown.map((group) => (
          <HistoryGroup key={group.id + "|" + filterKey} group={group} />
        ))}
      </ul>

      {shown.length < matching.length && (
        <p className="mt-3 text-xs text-muted">
          showing {shown.length} of {matching.length} ·{" "}
          <button onClick={() => setLimit("all")} className="underline hover:text-text">
            show all
          </button>
        </p>
      )}
    </Section>
  );
}

// A small dropdown in the same style as the filter box. color-scheme: dark keeps the
// browser's option list dark too.
function Choice({ value, options, onChange, label }) {
  return (
    <select
      value={value}
      onChange={(event) => onChange(event.target.value)}
      aria-label={label}
      className="rounded border border-line bg-bg px-2 py-1 text-muted [color-scheme:dark] outline-none hover:text-text focus:border-muted"
    >
      {Object.entries(options).map(([key, text]) => (
        <option key={key} value={key}>
          {text}
        </option>
      ))}
    </select>
  );
}

// Collapsed until the user opens it: the header (summary) toggles the steps.
function HistoryGroup({ group }) {
  const [open, setOpen] = useState(false);
  const expanded = open;
  const day = group.started.split(" ")[0];
  const steps = group.entries.length + (group.entries.length === 1 ? " step" : " steps");

  return (
    <li className="rounded-md border border-line bg-panel">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={expanded}
        className={
          "flex w-full flex-wrap items-start justify-between gap-x-4 gap-y-1 px-4 py-2.5 text-left hover:bg-bg/40 " +
          (expanded ? "border-b border-line" : "")
        }
      >
        <span className="flex min-w-0 items-start gap-2">
          <ChevronIcon className={"mt-1 text-muted transition-transform " + (expanded ? "rotate-90" : "")} />
          <span className="flex min-w-0 flex-col gap-1.5">
            {group.transactions.length > 0 ? (
              group.transactions.map((tx) => <TxSummary key={tx.id} tx={tx} />)
            ) : (
              <span className="wrap-anywhere">
                {group.title}{" "}
                <span className={"text-xs " + (KIND_COLORS[group.kind] || "text-muted")}>{group.kind}</span>
              </span>
            )}
          </span>
        </span>
        <span className="text-xs text-muted">
          {group.started} · {steps}
        </span>
      </button>

      {expanded && (
        <div className="px-4 py-2">
          {group.entries.map((entry, i) => (
            <div key={i} className="flex gap-3 py-1 text-[13px]">
              <span className="shrink-0 text-muted">
                {entry.date && entry.date !== day ? entry.date + " " : ""}
                {entry.time}
              </span>
              <span className={"w-24 shrink-0 " + (EVENT_COLORS[entry.event] || "text-text")}>{entry.event}</span>
              <span className="min-w-0 break-words">
                {entry.text}
                {entry.by && <span className="text-muted"> ({entry.by})</span>}
              </span>
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

// "0.05 ETH → Ravi · 0x7099…79C8   confirmed", then network · fee · block · hash.
// A swap reads "swap 100 USDC → 99.59 DAI" (the minimum until confirmed), an
// approval "approve 100 USDC for the exchange".
// Spans only: it sits inside the header <button>.
function TxSummary({ tx }) {
  const fee = tx.fee ? "fee " + tx.fee + " ETH" : tx.max_fee ? "fee " + tx.max_fee : null;
  const details = [tx.network, fee, tx.block && "block " + tx.block, tx.tx_hash, "#" + tx.id].filter(Boolean);
  return (
    <span className="block min-w-0">
      <span className="wrap-anywhere">
        {tx.kind === "swap" ? "swap " : tx.kind === "approve" ? "approve " : ""}
        {tx.amount} {tx.asset}
        {tx.kind === "swap"
          ? " → " + (tx.received || tx.receive)
          : tx.kind === "approve"
            ? " for the exchange"
            : " → " + (tx.contact ? tx.contact + " · " : "") + tx.to}
      </span>{" "}
      <span className={"text-xs " + (STATUS_COLORS[tx.status] || "text-muted")}>{tx.status}</span>
      <span className="block text-xs text-muted wrap-anywhere">{details.join(" · ")}</span>
    </span>
  );
}

// ---------------------------------------------------------------------
// Export: make a file in the browser and download it.
// ---------------------------------------------------------------------
function download(filename, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type: type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function exportJson(history, ledger, disclosed) {
  const data = { exported_at: new Date().toISOString(), disclosed: disclosed, ledger: ledger, history: history };
  download("sawal-privacy.json", JSON.stringify(data, null, 2), "application/json");
}

function exportMarkdown(history, ledger, disclosed) {
  const lines = ["# sawal privacy report", "", "Exported " + new Date().toISOString(), ""];

  if (disclosed) {
    lines.push("## What left this machine", "");
    lines.push("| party | where | times | seen | why |", "|---|---|---|---|---|");
    for (const r of disclosed.parties) {
      lines.push("| " + [r.party, r.where, r.count ?? "—", r.seen.join(", "), r.why].join(" | ") + " |");
    }
    lines.push("", "Never left: " + disclosed.never_left.join(" · "), "");
  }

  if (ledger) {
    lines.push("## Who can see what", "");
    lines.push("| data | " + ledger.parties.join(" | ") + " |");
    lines.push("|---" + "|---".repeat(ledger.parties.length) + "|");
    for (const row of ledger.rows) lines.push("| " + row.data + " | " + row.access.join(" | ") + " |");
    lines.push("");
  }

  lines.push("## History", "");
  for (const g of history) {
    const head = g.transactions.length
      ? g.transactions
          .map((t) => t.amount + " " + t.asset + " → " + (t.kind === "swap" ? t.received || t.receive : t.to) +
            " (" + t.status + ")")
          .join("; ")
      : g.title + " (" + g.kind + ")";
    lines.push("### " + g.started + " · " + head, "");
    for (const t of g.transactions) {
      const facts = [t.network, t.fee && "fee " + t.fee + " ETH", t.block && "block " + t.block, t.tx_hash,
        "created " + t.created, t.authorised && "authorised " + t.authorised].filter(Boolean);
      lines.push("- #" + t.id + ": " + facts.join(" · "));
    }
    for (const e of g.entries) {
      lines.push("- `" + (e.date ? e.date + " " : "") + e.time + "` **" + e.event + "** #" + e.ref + " " + e.text +
        (e.by ? " (" + e.by + ")" : ""));
    }
    lines.push("");
  }

  download("sawal-privacy.md", lines.join("\n"), "text/markdown");
}
