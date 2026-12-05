// =====================================================================
//  ModelSettings.jsx  —  model, content, network and connection sections of the settings page
// =====================================================================
//
//    MODEL & SPEED
//    ┌──────────────────────────────────────────────────────────────────────┐
//    │ loaded: gemma4:e4b · 9.6 GB · CPU     [refresh] [load now] [test speed] │
//    │ Assistant model ................................ [ gemma4:e4b ▾ ]   │
//    │ Safety-check model ............................. [ gemma4:e4b ▾ ]   │
//    │                                         [save · sign in MetaMask]   │
//    │ Run on / CPU threads / keep loaded / context / timeout / steps / memory │
//    └──────────────────────────────────────────────────────────────────────┘
//    PAGES AND FILES  (upload size, page text read, timeouts)
//    NETWORK          (anvil / sepolia from a fixed list; MetaMask is asked to follow)
//    [save 2 changes] [undo]                                [reset to defaults]
//    CONNECTION       (read-only: set in the environment)
//
//  The backend (runtime_config.py) checks every value again and has the list of what can change.
//  The safety-check model is signed like the spending limits; everything else is a plain save.
//  A change applies from the next request; a "reloads" field makes Ollama reload the model once.
// =====================================================================

import { useEffect, useState } from "react";
import {
  getConfig,
  updateConfig,
  buildJudgeMessage,
  saveJudgeModel,
  resetConfig,
  getOllamaStatus,
  warmUpModels,
  speedTest,
} from "../api.js";
import { signMessage, switchNetwork } from "../wallet.js";
import { AlertIcon } from "./Icons.jsx";
import { Status, Box, boxed, Section, Hint } from "./Fields.jsx";
import { formatSize } from "./Message.jsx";

export default function ModelSettings({ signer }) {
  const [config, setConfig] = useState(null);
  const [draft, setDraft] = useState({}); // unsaved changes: { field: value }
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);

  function load(next) {
    setConfig(next);
    setDraft({});
  }

  useEffect(() => {
    getConfig().then(load).catch((e) => setStatus({ ok: false, text: e.message }));
  }, []);

  if (!config) return status ? <Status status={status} /> : null;

  const value = (name) => (name in draft ? draft[name] : config.values[name]);
  const changed = Object.keys(draft).filter((k) => k !== "judge_model" && !same(draft[k], config.values[k]));
  const judgeChanged = "judge_model" in draft && draft.judge_model !== config.values.judge_model;
  const problems = changed.map((k) => problemWith(config.fields[k], draft[k])).filter(Boolean);
  const pageLimit = config.max_page_chars[String(value("llm_num_ctx"))];

  function set(name, v) {
    setDraft({ ...draft, [name]: v });
    setStatus(null);
  }

  async function act(action, okText) {
    setBusy(true);
    setStatus(null);
    try {
      const next = await action();
      if (next && next.values) load(next);
      setStatus({ ok: true, text: okText });
    } catch (e) {
      setStatus({ ok: false, text: e.message });
    } finally {
      setBusy(false);
    }
  }

  // After the network changed, MetaMask has to follow, or every signature is refused (wrong chain).
  // The backend has switched either way, so the page shows the new state before any MetaMask error.
  async function followNetwork(next) {
    if (next.values.network === config.values.network) return next;
    try {
      await switchNetwork(next.networks[next.values.network].chain_id, next.networks.anvil.node);
    } catch (e) {
      load(next);
      throw new Error("network changed, but MetaMask didn't switch (" + e.message + ") — switch it in MetaMask");
    }
    return next;
  }

  const save = () =>
    act(
      async () =>
        followNetwork(await updateConfig(Object.fromEntries(changed.map((k) => [k, toValue(config.fields[k], draft[k])])))),
      changed.includes("network") ? "saved · network changed" : "saved · applies from the next request",
    );

  const signJudge = () =>
    act(async () => {
      const message = buildJudgeMessage(config.judge_version + 1, draft.judge_model);
      const signature = await signMessage(message, signer);
      return saveJudgeModel(message, signature);
    }, "safety-check model changed (signed)");

  const reset = () => {
    setConfirmReset(false);
    return act(async () => followNetwork(await resetConfig()), "back to the defaults");
  };

  const field = (name, extra) => (
    <Row
      key={name}
      name={name}
      spec={config.fields[name]}
      value={value(name)}
      fallback={config.defaults[name]}
      models={config.installed_models}
      onChange={(v) => set(name, v)}
      {...extra}
    />
  );

  return (
    <>
      <Section id="model" title="MODEL & SPEED" summary={config.values.agent_model}>
        <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
          <OllamaStatus agent={config.values.agent_model} judge={config.values.judge_model} />

          {config.installed_models === null && (
            <Warning text="Ollama isn't reachable (is it running?)" />
          )}
          {config.load_errors.map((e) => (
            <Warning key={e} text={e} />
          ))}

          {field("agent_model")}
          {field("judge_model", {
            after: judgeChanged && (
              <button
                onClick={signJudge}
                disabled={busy || !signer}
                className="rounded bg-green px-3 py-1 text-xs font-semibold text-bg hover:brightness-110 disabled:opacity-40"
              >
                {busy ? "sign in MetaMask…" : "save · sign in MetaMask"}
              </button>
            ),
            note:
              config.judge_signed_by &&
              "signed by " + config.judge_signed_by.slice(0, 6) + "…" + config.judge_signed_by.slice(-4),
          })}
          {judgeChanged && draft.judge_model !== config.defaults.judge_model && (
            <Warning text="A weaker safety-check model catches fewer attacks." />
          )}
          {["llm_num_gpu", "llm_num_thread", "llm_keep_alive", "llm_num_ctx"].map((n) => field(n))}
          {value("judge_model") !== value("agent_model") && field("judge_num_ctx")}
          {["llm_timeout", "max_steps", "max_history_turns"].map((n) => field(n))}
        </div>
      </Section>

      <Section id="content" title="PAGES AND FILES">
        <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
          {field("upload_max_bytes", { note: formatSize(Number(value("upload_max_bytes")) || 0) })}
          {field("fetch_max_chars", { note: "max " + pageLimit?.toLocaleString() })}
          {field("fetch_timeout")}
          {field("receipt_timeout")}
        </div>
      </Section>

      <Section id="network" title="NETWORK" summary={config.networks[config.values.network]?.label} defaultOpen>
        <div className="flex flex-col gap-3 rounded-md border border-line bg-panel p-4">
          {field("network", { note: config.networks[value("network")]?.node })}
          {value("network") === "sepolia" && (
            <Warning text="Uses a public node by default: it sees your IP address and the addresses you use. Set SEPOLIA_RPC_URL to use your own node. Use a test account with Sepolia ETH from a faucet, never one that holds real funds." />
          )}
          <span className="text-xs text-muted">{config.network_not_supported}.</span>
        </div>
      </Section>

      <div className="flex flex-wrap items-center gap-3">
        {changed.length > 0 && (
          <>
            <button
              onClick={save}
              disabled={busy || problems.length > 0}
              className="rounded bg-green px-4 py-1.5 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
            >
              {busy ? "saving…" : "save " + changed.length + (changed.length === 1 ? " change" : " changes")}
            </button>
            <button onClick={() => setDraft({})} className="text-muted hover:text-text">
              undo
            </button>
          </>
        )}
        {problems.length > 0 && <span className="text-xs text-amber">{problems[0]}</span>}
        {status && <Status status={status} />}
        <span className="flex-1" />
        {config.changed.length > 0 &&
          (confirmReset ? (
            <span className="flex items-center gap-3 text-xs">
              <span>reset {config.changed.length} setting{config.changed.length === 1 ? "" : "s"} to the defaults?</span>
              <button onClick={reset} className="text-red hover:brightness-125">
                yes
              </button>
              <button onClick={() => setConfirmReset(false)} className="text-muted hover:text-text">
                no
              </button>
            </span>
          ) : (
            <button onClick={() => setConfirmReset(true)} className="text-xs text-muted hover:text-text">
              reset to defaults
            </button>
          ))}
      </div>

      <ReadOnly config={config} />
    </>
  );
}

// ---------------------------------------------------------------------
// One setting: label + hint on the left, the input on the right.
// ---------------------------------------------------------------------
function Row({ name, spec, value, fallback, models, onChange, after, note }) {
  const isDefault = same(value, fallback);
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
      {/* Description, default and "reloads" are in the hover hint; a changed value gets a dot. */}
      <span className="min-w-0 flex-1">
        {spec.label}
        {!isDefault && <span className="ml-1.5 text-amber" title="changed from the default">•</span>}
        <Hint
          text={[
            spec.hint && spec.hint[0].toUpperCase() + spec.hint.slice(1),
            "Default: " + show(spec, fallback),
            spec.reloads && "Changing it reloads the model once",
          ]}
        />
      </span>
      <span className="ml-auto flex items-center gap-3">
        {note && <span className="text-right text-xs text-muted">{note}</span>}
        <Input name={name} spec={spec} value={value} models={models} onChange={onChange} />
      </span>
      {/* e.g. the safety-check model's sign button: on its own line, so the box stays aligned */}
      {after && <span className="flex w-full justify-end">{after}</span>}
    </div>
  );
}

// Short unit shown inside the box (choices already say "8k" etc., so they get none).
const UNITS = { bytes: "bytes", characters: "chars", turns: "turns", s: "s" };
const unitOf = (spec) => (spec.kind === "choice" || spec.kind === "model" ? null : UNITS[spec.unit] || spec.unit || null);

function Input({ name, spec, value, models, onChange }) {
  if (spec.kind === "model") {
    const list = models ? [...models] : [];
    if (!list.includes(value)) list.unshift(value); // current one, even if not listed
    return (
      <Box>
        <select value={value} onChange={(e) => onChange(e.target.value)} className={boxed}>
          {list.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
      </Box>
    );
  }
  if (spec.kind === "choice") {
    return (
      <Box>
        <select
          value={String(value)}
          onChange={(e) => onChange(spec.choices.find((c) => String(c.value) === e.target.value).value)}
          className={boxed}
        >
          {spec.choices.map((c) => (
            <option key={String(c.value)} value={String(c.value)}>
              {c.label}
            </option>
          ))}
        </select>
      </Box>
    );
  }
  if (spec.kind === "auto_int" && name === "llm_num_gpu") {
    // "Run on" gets named options; "GPU layers…" adds a small number box in the same Box.
    const mode = value === null ? "auto" : Number(value) === 0 ? "cpu" : "layers";
    return (
      <Box>
        <select
          value={mode}
          onChange={(e) => onChange(e.target.value === "auto" ? null : e.target.value === "cpu" ? 0 : 99)}
          className={boxed}
        >
          <option value="cpu">CPU only</option>
          <option value="auto">let Ollama decide</option>
          <option value="layers">GPU layers…</option>
        </select>
        {mode === "layers" && (
          <input
            value={value}
            onChange={(e) => onChange(e.target.value)}
            inputMode="numeric"
            aria-label="GPU layers"
            className="w-10 shrink-0 border-l border-line bg-transparent pl-2 outline-none"
          />
        )}
      </Box>
    );
  }
  return (
    <Box unit={unitOf(spec)}>
      <input
        value={value === null ? "" : value}
        placeholder={spec.kind === "auto_int" ? "auto" : undefined}
        onChange={(e) => onChange(spec.kind === "auto_int" && e.target.value.trim() === "" ? null : e.target.value)}
        inputMode={spec.kind === "float" ? "decimal" : "numeric"}
        className={boxed}
      />
    </Box>
  );
}

// ---------------------------------------------------------------------
// What Ollama has loaded, plus "load now" and "test speed".
// ---------------------------------------------------------------------
function OllamaStatus({ agent, judge }) {
  const [state, setState] = useState(null); // getOllamaStatus()
  const [busy, setBusy] = useState(null); // "load" | "speed" | null
  const [result, setResult] = useState(null);

  function refresh() {
    getOllamaStatus()
      .then(setState)
      .catch(() => setState({ reachable: false, loaded: [] }));
  }

  useEffect(refresh, []);

  async function run(kind, action) {
    setBusy(kind);
    setResult(null);
    try {
      setResult(await action());
    } catch (e) {
      setResult({ ok: false, text: e.message });
    } finally {
      setBusy(null);
      refresh();
    }
  }

  const loadNow = () =>
    run("load", async () => {
      const r = await warmUpModels();
      return { ok: true, text: "loaded in " + r.took_s + " s" };
    });

  const testSpeed = () =>
    run("speed", async () => {
      const lines = [await speedTest("agent")];
      if (judge !== agent) lines.push(await speedTest("judge"));
      return { ok: true, text: lines.map(speedText).join(" · ") };
    });

  return (
    <div className="flex flex-col gap-2 border-b border-line pb-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="min-w-0 flex-1 text-xs">
          {state === null ? (
            <span className="text-muted">checking Ollama…</span>
          ) : !state.reachable ? (
            <span className="text-red">Ollama is not reachable</span>
          ) : state.loaded.length === 0 ? (
            <span className="text-muted">no model loaded</span>
          ) : (
            <span className="text-muted">
              loaded:{" "}
              {state.loaded.map((m) => (
                <span key={m.name} className="mr-3">
                  <span className="text-text">{m.name}</span> · {formatSize(m.size_bytes)} · {m.on}
                  {m.context ? " · " + Math.round(m.context / 1024) + "k context" : ""}
                </span>
              ))}
            </span>
          )}
        </span>
        <button onClick={refresh} disabled={busy !== null} className="text-xs text-muted hover:text-text">
          refresh
        </button>
        <button onClick={loadNow} disabled={busy !== null} className="text-xs text-muted hover:text-text disabled:opacity-40">
          {busy === "load" ? "loading…" : "load now"}
        </button>
        <button onClick={testSpeed} disabled={busy !== null} className="text-xs text-muted hover:text-text disabled:opacity-40">
          {busy === "speed" ? "testing…" : "test speed"}
        </button>
      </div>
      {result && <Status status={result} />}
    </div>
  );
}

function speedText(r) {
  const parts = [r.model + ": " + (r.tokens_per_s ?? "?") + " tokens/s", "first word after " + r.first_token_s + " s"];
  if (r.load_s > 1) parts.push("had to load the model (" + r.load_s + " s)");
  return parts.join(", ");
}

// Settings that can't change from here (they would send prompts elsewhere, trust another node,
// or turn off the SSRF block): set with environment variables, shown so the user knows what's in
// effect (backend/RUNNING.md).
function ReadOnly({ config }) {
  const rows = [
    ["Ollama server", config.read_only.ollama_url],
    ["Ethereum node", config.read_only.rpc_url],
    ["Local database", config.read_only.data_db],
    ["Signed limits file", config.read_only.policy_file],
    ["Local pages allowed", config.read_only.fetch_allow_hosts || "none"],
    ["Ollama parallel requests", config.ollama_num_parallel || "Ollama's default"],
  ];
  return (
    <Section id="connection" title="CONNECTION" summary="read-only">
      <div className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-md border border-line bg-panel p-4 text-xs">
        {rows.map(([label, v]) => (
          <span key={label} className="contents">
            <span className="text-muted">{label}</span>
            <span className="break-all">{String(v)}</span>
          </span>
        ))}
      </div>
    </Section>
  );
}

function Warning({ text }) {
  return (
    <div className="flex items-start gap-2 text-xs text-amber">
      <AlertIcon className="mt-0.5" /> <span>{text}</span>
    </div>
  );
}

// ---------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------
function same(a, b) {
  return String(a) === String(b);
}

function show(spec, v) {
  if (spec.kind === "choice") return (spec.choices.find((c) => same(c.value, v)) || { label: String(v) }).label;
  if (spec.kind === "auto_int") return v === null ? "auto" : spec.label === "Run on" && Number(v) === 0 ? "CPU only" : v;
  if (spec.unit === "bytes") return formatSize(v);
  return v + (spec.unit && spec.unit !== "bytes" ? " " + spec.unit : "");
}

function toValue(spec, v) {
  if (v === null || spec.kind === "choice" || spec.kind === "model") return v;
  return Number(v);
}

// Same checks as the backend, so the save button can say what's wrong before sending.
function problemWith(spec, v) {
  if (spec.kind === "choice" || spec.kind === "model" || (spec.kind === "auto_int" && v === null)) return null;
  const n = Number(v);
  if (String(v).trim() === "" || isNaN(n)) return spec.label + ": must be a number";
  if (spec.kind !== "float" && !Number.isInteger(n)) return spec.label + ": must be a whole number";
  if (n < spec.min || n > spec.max) return spec.label + ": must be between " + spec.min + " and " + spec.max;
  return null;
}
