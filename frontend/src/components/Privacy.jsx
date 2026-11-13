import { useEffect, useState } from "react";
import { getPrivacy, saveLogSettings, getAuditLog } from "../api.js";
import { XIcon, Dot } from "./Icons.jsx";

// "Privacy" page (design 05), top to bottom:
//   1. who can see what   (ledger table: data × party)
//   2. this machine       (everything runs locally + log redaction toggle)
//   3. audit log          (filter + export .json / .md)
//
// Everything comes from the backend. Export is done here in the browser,
// from the data already loaded — nothing extra is sent anywhere.
export default function Privacy() {
  const [privacy, setPrivacy] = useState(null);
  const [log, setLog] = useState(null);
  const [error, setError] = useState(null);

  function reload() {
    getPrivacy().then(setPrivacy).catch((e) => setError(e.message));
    getAuditLog().then(setLog).catch((e) => setError(e.message));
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

        {privacy && <Ledger ledger={privacy.ledger} />}
        {privacy && <LocalSetup settings={privacy.settings} onSaved={reload} />}
        {log && <AuditLog log={log} ledger={privacy?.ledger} />}
      </div>
    </main>
  );
}

// ---------------------------------------------------------------------
// 1. Table: rows = kinds of data, columns = who might see it.
// ---------------------------------------------------------------------
function Ledger({ ledger }) {
  return (
    <section>
      <h2 className="mb-1 text-xs tracking-widest text-muted">WHO CAN SEE WHAT</h2>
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
    </section>
  );
}

function accessColor(value) {
  const notShared = ["no", "never", "n/a"];
  return notShared.includes(value) ? "text-green" : "text-amber";
}

// ---------------------------------------------------------------------
// 2. Everything runs on this machine (model, node, signer).
//    The only setting left is whether logs keep names and memos.
// ---------------------------------------------------------------------
function LocalSetup({ settings, onSaved }) {
  const [saving, setSaving] = useState(false);

  async function toggleRedaction(value) {
    setSaving(true);
    try {
      await saveLogSettings({ redact_logs: value });
      onSaved(); // reload: the "logs" column above depends on this
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <h2 className="mb-3 text-xs tracking-widest text-muted">THIS MACHINE</h2>

      <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
        <div className="flex items-center gap-2">
          <Dot />
          <span>
            model, node ({settings.node}) and signer all run locally
            <span className="text-muted"> · nothing is sent to outside services</span>
          </span>
        </div>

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
    </section>
  );
}

// ---------------------------------------------------------------------
// 3. Audit log, with a filter box and export buttons.
// ---------------------------------------------------------------------
const EVENT_COLORS = {
  PROPOSED: "text-blue",
  CLARIFIED: "text-amber",
  AUTHORISED: "text-amber",
  VALIDATED: "text-green",
  SIGNED: "text-green",
  DISCLOSED: "text-purple",
  BLOCKED: "text-red",
};

function AuditLog({ log, ledger }) {
  const [filter, setFilter] = useState("");

  // Keep entries where any field contains the filter text, e.g. "a41f" or "blocked".
  const needle = filter.trim().toLowerCase();
  const shown = log.filter((entry) =>
    [entry.time, entry.event, entry.ref, entry.text, entry.by].join(" ").toLowerCase().includes(needle)
  );

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xs tracking-widest text-muted">AUDIT LOG · stored on this machine</h2>
        <div className="flex items-center gap-2">
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder="filter, e.g. a41f"
            className="w-40 rounded border border-line bg-bg px-3 py-1 outline-none focus:border-muted"
          />
          <button onClick={() => exportJson(log, ledger)} className="text-muted hover:text-text">
            .json
          </button>
          <button onClick={() => exportMarkdown(log, ledger)} className="text-muted hover:text-text">
            .md
          </button>
        </div>
      </div>

      <div className="rounded-md border border-line bg-panel px-4 py-3">
        {shown.length === 0 && <div className="text-muted">No entries.</div>}
        {shown.map((entry, i) => (
          <div key={i} className="flex gap-3 py-1 text-[13px]">
            <span className="shrink-0 text-muted">{entry.time}</span>
            <span className={"w-24 shrink-0 " + (EVENT_COLORS[entry.event] || "text-text")}>{entry.event}</span>
            <span className="min-w-0 break-words">
              #{entry.ref} {entry.text}
              {entry.by && <span className="text-muted"> ({entry.by})</span>}
            </span>
          </div>
        ))}
      </div>
    </section>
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

function exportJson(log, ledger) {
  const data = { exported_at: new Date().toISOString(), ledger: ledger, audit_log: log };
  download("efw-privacy.json", JSON.stringify(data, null, 2), "application/json");
}

function exportMarkdown(log, ledger) {
  const lines = ["# efw privacy report", "", "Exported " + new Date().toISOString(), ""];

  if (ledger) {
    lines.push("## Who can see what", "");
    lines.push("| data | " + ledger.parties.join(" | ") + " |");
    lines.push("|---" + "|---".repeat(ledger.parties.length) + "|");
    for (const row of ledger.rows) lines.push("| " + row.data + " | " + row.access.join(" | ") + " |");
    lines.push("");
  }

  lines.push("## Audit log", "");
  for (const e of log) {
    lines.push("- `" + e.time + "` **" + e.event + "** #" + e.ref + " " + e.text + (e.by ? " (" + e.by + ")" : ""));
  }

  download("efw-privacy.md", lines.join("\n"), "text/markdown");
}
