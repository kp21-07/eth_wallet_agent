import { useState } from "react";
import { verifyAddress } from "../api.js";

// Draws one chat message. Picks the right look based on message.type.
// The message shapes are documented at the top of src/api.js.
//
// SECURITY NOTE: all text here is shown with normal {curly braces}, which
// React always displays as plain text. Never use dangerouslySetInnerHTML —
// untrusted web content could then inject HTML/scripts into this page.
export default function Message({ message, onAnswer, onReview, onCancel, onUpdate }) {
  switch (message.type) {
    case "user":
      return <UserMessage message={message} />;
    case "clarify":
      return <ClarifyMessage message={message} onAnswer={onAnswer} />;
    case "proposal":
      return (
        <ProposalMessage message={message} onReview={onReview} onCancel={onCancel} onUpdate={onUpdate} />
      );
    case "untrusted":
      return <UntrustedMessage message={message} />;
    case "error":
      return <div className="text-red">✗ {message.text}</div>;
    case "info":
      return <div>{message.text}</div>;
    default:
      return <div className="text-muted">(unknown message type: {message.type})</div>;
  }
}

// you ❯ pay ravi 0.05 eth ...
function UserMessage({ message }) {
  return (
    <div>
      <span className="text-green">you ❯ </span>
      {message.text}
    </div>
  );
}

// ? which ravi?   [1] ravi.eth · paid before   [2] Ravi K. · new
function ClarifyMessage({ message, onAnswer }) {
  const [chosen, setChosen] = useState(null);

  function choose(number) {
    if (chosen !== null) return; // only answer once
    setChosen(number);
    onAnswer(String(number));
  }

  return (
    <div>
      <div className="mb-2 text-amber">? {message.question}</div>
      <div className="flex flex-wrap gap-2">
        {message.options.map((option, index) => {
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
    </div>
  );
}

// Card: "send 0.05 ETH → ravi.eth", fee, checks, review & sign / cancel.
function ProposalMessage({ message, onReview, onCancel, onUpdate }) {
  const [showChecks, setShowChecks] = useState(false);
  const [verifying, setVerifying] = useState(false); // is the "verify address" box open?

  const checks = message.checks || [];
  const passed = checks.filter((check) => check.ok).length;
  const allPassed = passed === checks.length;
  const cancelled = message.status === "cancelled";
  const signed = message.status === "signed";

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
        <div className="mt-2 text-amber">⚠ built from untrusted content · {message.tainted_source}</div>
      )}

      {message.warning && <div className="mt-2 text-amber">! {message.warning}</div>}

      {/* Approval-layer checks */}
      <div className="mt-3">
        <span className={allPassed ? "text-green" : "text-red"}>
          {allPassed ? "✓" : "✗"} {passed}/{checks.length} checks passed
        </span>{" "}
        <button onClick={() => setShowChecks(!showChecks)} className="text-muted underline">
          {showChecks ? "hide" : "details"}
        </button>

        {showChecks && (
          <ul className="mt-2 flex flex-col gap-1 text-xs">
            {checks.map((check, index) => (
              <li key={index} className={check.ok ? "text-green" : "text-red"}>
                {check.ok ? "✓" : "✗"} {check.name}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Buttons */}
      {cancelled && <div className="mt-4 text-muted">cancelled</div>}
      {signed && <div className="mt-4 break-all text-green">✓ signed · tx {message.tx_hash}</div>}
      {!cancelled && !signed && (
        <div className="mt-4 flex gap-2">
          {message.warning ? (
            <button
              onClick={() => setVerifying(!verifying)}
              className="rounded border border-amber px-4 py-2 text-amber hover:bg-amber/10"
            >
              verify address
            </button>
          ) : (
            <button
              onClick={() => onReview(message)}
              disabled={!allPassed}
              className="rounded bg-green px-4 py-2 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
            >
              review &amp; sign ⏎
            </button>
          )}
          <button
            onClick={() => onCancel(message.id)}
            className="rounded border border-line px-4 py-2 text-muted hover:text-text"
          >
            cancel
          </button>
        </div>
      )}

      {verifying && message.warning && !cancelled && (
        <VerifyAddressBox
          proposalId={message.id}
          onVerified={(updated) => {
            setVerifying(false);
            onUpdate(updated);
          }}
        />
      )}
    </div>
  );
}

// Box that opens under a proposal when the recipient is a new address.
// The user gets the address from the sender through ANOTHER channel
// (phone, chat, email — not the web page) and pastes it here.
// The backend compares it with the address in the proposal.
function VerifyAddressBox({ proposalId, onVerified }) {
  const [address, setAddress] = useState("");
  const [error, setError] = useState(null);
  const [checking, setChecking] = useState(false);

  async function check(event) {
    event.preventDefault();
    setError(null);
    setChecking(true);
    try {
      const result = await verifyAddress(proposalId, address.trim());
      onVerified(result.proposal);
    } catch (e) {
      setError(e.message);
    } finally {
      setChecking(false);
    }
  }

  return (
    <form onSubmit={check} className="mt-4 rounded border border-line p-3">
      <div className="mb-2 text-muted">
        Ask the sender for their address through another channel (not the web page) and paste it here:
      </div>
      <div className="flex gap-2">
        <input
          value={address}
          onChange={(event) => setAddress(event.target.value)}
          placeholder="0x…"
          autoFocus
          className="min-w-0 flex-1 rounded border border-line bg-bg px-3 py-2 outline-none focus:border-muted"
        />
        <button
          type="submit"
          disabled={!address.trim() || checking}
          className="rounded border border-amber px-4 py-2 text-amber disabled:opacity-40"
        >
          {checking ? "checking…" : "check"}
        </button>
      </div>
      {error && <div className="mt-2 text-red">✗ {error}</div>}
    </form>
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
            <span className={line.flagged ? "bg-red/20 px-1 text-red" : ""}>{line.text}</span>
          </div>
        ))}
      </div>

      {blocked.length > 0 && (
        <div className="mt-3">
          <span className="text-red">✗ blocked {blocked.length} hidden instructions</span>
          <span className="text-muted"> · {kinds.join(", ")} </span>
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
