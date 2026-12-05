// =====================================================================
//  ReviewSign.jsx  —  the review & sign screen, opened over the console
// =====================================================================
//
//  Shows three columns side by side so the user can compare them:
//    MODEL PROPOSED  — what the LLM suggested
//    YOU AUTHORISED  — what the user confirmed
//    WILL BE SIGNED  — what is actually in the transaction
//
//  A swap (review.kind "swap") or its approval ("approve") shows the same
//  columns plus what is received; the address row is then the exchange
//  (swap) or the token contract (approval), both from the token list. The
//  backend has already decoded the tx data and compared it with what the
//  swap was built from. A token transfer ("token_transfer") also names the
//  token contract MetaMask will show.
//
//  Signing steps when the user presses "sign":
//    1. backend re-checks and returns the exact tx      (authorise)
//    2. MetaMask shows its popup, signs and broadcasts   (sendWithMetaMask)
//    3. backend is told the tx hash                      (reportResult)
// =====================================================================

import Logo from "./Logo.jsx";
import { useEffect, useState } from "react";
import { getReview, authorise, reportResult, getProgress } from "../api.js";
import { sendWithMetaMask } from "../wallet.js";
import { CheckIcon, XIcon, AlertIcon, EnterIcon } from "./Icons.jsx";
import { StepList } from "./Progress.jsx";
import { Section } from "./Fields.jsx";

const POLL_MS = 500; // how often the signing steps are asked for (GET /progress)

export default function ReviewSign({ proposalId, sessionId, sessionTitle, onClose, onSigned }) {
  const [review, setReview] = useState(null);
  const [typed, setTyped] = useState("");
  const [suffix, setSuffix] = useState(""); // last 6 characters of an untrusted recipient
  const [step, setStep] = useState("idle"); // "idle" | "checking" | "metamask"
  const [error, setError] = useState(null);
  const [payRun, setPayRun] = useState(null); // live signing steps, once the approval layer said yes

  const busy = step !== "idle";
  const isSwap = review && (review.kind === "swap" || review.kind === "approve");

  // While signing: follow this payment's steps (wallet, on-chain check, mining). After a failure,
  // one last read, so the failed step stays on screen next to the error. While signing, only a
  // run in progress counts: a failed earlier attempt must not show as the current one.
  useEffect(() => {
    if (!sessionId || (!busy && !error)) return;
    let stopped = false;
    async function poll() {
      while (!stopped) {
        const r = await getProgress(sessionId).catch(() => null);
        if (stopped) return;
        if (r && r.kind === "payment" && r.proposal === proposalId && (r.state === "running" || !busy)) {
          setPayRun(r);
        }
        if (!busy) return;
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      }
    }
    poll();
    return () => {
      stopped = true;
    };
  }, [busy, error, sessionId, proposalId]);

  useEffect(() => {
    getReview(proposalId)
      .then(setReview)
      .catch((e) => setError(e.message));
  }, [proposalId]);

  // Escape closes the screen (unless we're in the middle of signing).
  useEffect(() => {
    function onKey(event) {
      if (event.key === "Escape" && !busy) onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  // Is the typed amount right? (The backend checks again; this just enables the button.)
  let amountOk = true;
  if (review && review.require_typed_amount) {
    amountOk = typed.trim() !== "" && Number(typed) === Number(review.will_sign.amount);
  }
  // A recipient taken from a web page / file must be confirmed: the user types the last
  // 6 characters they got from the payee another way. (The backend checks again.)
  let recipientOk = true;
  if (review && review.require_recipient_check) {
    recipientOk = suffix.trim().toLowerCase() === review.will_sign.to_address.slice(-6).toLowerCase();
  }
  const canSign = review && review.all_match && amountOk && recipientOk && !busy;

  async function sign() {
    if (!canSign) return;
    setError(null);
    let inMetaMask = false; // true only while MetaMask is handling the tx

    try {
      setPayRun(null);
      setStep("checking");
      const { tx } = await authorise(proposalId, typed.trim(), suffix.trim());

      setStep("metamask");
      inMetaMask = true;
      const txHash = await sendWithMetaMask(tx);
      inMetaMask = false;

      // The backend looks the tx up on-chain and answers { status, message }.
      // If it doesn't match what was authorised, it errors (409) and we land in catch below.
      const result = await reportResult(proposalId, { tx_hash: txHash, error: null });
      onSigned(proposalId, txHash, result);
    } catch (e) {
      setError(e.message);
      setStep("idle");
      // MetaMask failed / was rejected: tell the backend so it releases the reserved spend.
      // (If MetaMask DID send it, the backend already knows the tx and its error is shown above.)
      if (inMetaMask) reportResult(proposalId, { tx_hash: null, error: e.message }).catch(() => {});
    }
  }

  return (
    <div className="fixed inset-0 z-10 flex flex-col bg-bg">
      {/* Header */}
      <header className="flex items-center gap-4 border-b border-line px-5 py-3">
        <Logo muted />
        <span className="text-muted">{sessionTitle}</span>
      </header>

      <div className="flex-1 overflow-y-auto px-4 py-14">
        <div className="mx-auto max-w-3xl rounded-md border border-line bg-panel">
          {/* Title row */}
          <div className="flex items-center justify-between border-b border-line px-5 py-4">
            <h1 className="text-base font-semibold">review &amp; sign</h1>
            {review &&
              (review.all_match ? (
                <span className="flex items-center gap-1.5 text-green">
                  <CheckIcon /> all match
                </span>
              ) : (
                <span className="flex items-center gap-1.5 text-red">
                  <XIcon /> mismatch
                </span>
              ))}
          </div>

          {!review && !error && <div className="px-5 py-6 text-muted">loading…</div>}

          {review && (
            <>
              {/* Three columns */}
              <div className="grid grid-cols-1 border-b border-line sm:grid-cols-3">
                <Column color="text-blue" title="MODEL PROPOSED">
                  <div>{review.proposed.amount} {review.proposed.asset}</div>
                  <div>{isSwap ? review.proposed.to : "→ " + shortAddress(review.proposed.to)}</div>
                </Column>
                <Column color="text-amber" title="YOU AUTHORISED">
                  <div>
                    {isSwap && review.kind === "swap" ? "sell " : ""}
                    {review.authorised.amount} {review.authorised.asset}, {review.authorised.times}
                  </div>
                  {isSwap && <div>{review.authorised.receive}</div>}
                  <div>→ {shortAddress(review.authorised.to)}</div>
                </Column>
                <Column color="text-green" title="WILL BE SIGNED">
                  <div>
                    {review.will_sign.amount} {review.will_sign.asset} · fee ≤ {review.will_sign.max_fee}
                  </div>
                  {isSwap && <div>{review.will_sign.receive}</div>}
                  <div>→ {shortAddress(review.will_sign.to_address)}</div>
                </Column>
              </div>

              {/* Full address on its own row, so it never squeezes the columns.
                  The user compares this with the address in MetaMask's popup. */}
              <div className="border-b border-line px-5 py-3">
                <div className="text-xs tracking-widest text-muted">
                  {isSwap ? (review.kind === "approve" ? "TOKEN CONTRACT" : "EXCHANGE CONTRACT") : "SENDING TO"}
                </div>
                <div className="mt-1 break-all text-text select-all">{review.will_sign.to_address}</div>
                {/* Always say where this address comes from: the token list for a swap / approval,
                    otherwise whether it is someone you saved (checked now, by the backend). */}
                {isSwap ? (
                  <div className="mt-1 flex items-start gap-2 text-xs text-green">
                    <CheckIcon className="mt-0.5" />
                    <span>
                      {review.kind === "approve"
                        ? review.swap.token_in + " from your token list (" + review.swap.network + "); the " +
                          review.swap.exchange_name + " may take exactly " + review.swap.amount_in + " " +
                          review.swap.token_in + ", nothing more"
                        : "the " + review.swap.exchange_name + " from your token list (" + review.swap.network +
                          "); what you buy comes back to your account · about " + review.swap.quote_out + " " +
                          review.swap.token_out + " now, at least " + review.swap.min_out + " (" +
                          review.swap.slippage_pct + "% slippage)"}
                    </span>
                  </div>
                ) : null}
                {/* A token transfer is a call to the token contract: MetaMask shows that contract as "to". */}
                {review.token && (
                  <div className="mt-1 text-xs text-muted">
                    sent as {review.token.symbol} through its contract from your token list ({review.token.network}) ·{" "}
                    <span className="break-all">{review.token.contract}</span> — MetaMask shows this contract, with
                    the recipient above inside the transfer
                  </div>
                )}
                {isSwap ? null : review.recipient && review.recipient.in_address_book ? (
                  <div className="mt-1 flex items-center gap-2 text-xs text-green">
                    <CheckIcon />
                    {review.recipient.kind === "account"
                      ? "your own account “" + review.recipient.name + "”"
                      : "in your address book as “" + review.recipient.name + "”"}
                  </div>
                ) : (
                  <div className="mt-1 flex items-center gap-2 text-xs text-amber">
                    <AlertIcon /> not in your address book — make sure this is the address you mean
                  </div>
                )}
              </div>

              {/* Provenance warning: untrusted content was involved */}
              {review.tainted && (
                <div className="flex items-start gap-2 border-b border-line px-5 py-3 text-amber">
                  <AlertIcon className="mt-0.5" />
                  <span>
                    {review.require_recipient_check
                      ? "This recipient came from " + review.recipient_source + ", not from you. Ask the payee " +
                        "for their address another way (message, call) and type its last 6 characters below."
                      : "Built from untrusted content (" + review.tainted_source + "). Check the address above " +
                        "is the one you expect."}
                  </span>
                </div>
              )}

              {/* Mismatches, if the backend found any */}
              {review.mismatches.length > 0 && (
                <ul className="border-b border-line px-5 py-3 text-red">
                  {review.mismatches.map((m, i) => (
                    <li key={i} className="flex items-center gap-2">
                      <XIcon /> {m}
                    </li>
                  ))}
                </ul>
              )}

              {/* Who will see this payment, per party; without `disclosures`, the plain public / private lists. */}
              {review.disclosures ? (
                <Disclosures rows={review.disclosures} neverShared={review.never_shared} />
              ) : (
                <div className="flex flex-wrap items-center gap-x-6 gap-y-1 border-b border-line px-5 py-4">
                  <span>
                    <span className="text-amber">public</span>{" "}
                    <span className="text-muted">{review.public.join(", ")}</span>
                  </span>
                  <span>
                    <span className="text-green">private</span>{" "}
                    <span className="text-muted">{review.private.join(", ")}</span>
                  </span>
                </div>
              )}

              <RawTx tx={review.tx} />

              {/* Typed amount + sign / cancel */}
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  sign();
                }}
                className="flex flex-wrap items-center gap-3 px-5 py-4"
              >
                {review.require_recipient_check && (
                  <label className="flex w-64 items-center gap-3 rounded border border-amber px-3 py-2">
                    <span className="text-xs leading-tight text-muted">
                      last 6
                      <br />
                      of address
                    </span>
                    <input
                      value={suffix}
                      onChange={(event) => setSuffix(event.target.value)}
                      placeholder="6 characters"
                      maxLength={6}
                      disabled={busy}
                      autoFocus
                      spellCheck={false}
                      className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted/40"
                    />
                    {recipientOk && <CheckIcon className="text-green" />}
                  </label>
                )}

                {review.require_typed_amount && (
                  <label className="flex w-64 items-center gap-3 rounded border border-line px-3 py-2">
                    <span className="text-xs leading-tight text-muted">
                      type
                      <br />
                      amount
                    </span>
                    <input
                      value={typed}
                      onChange={(event) => setTyped(event.target.value)}
                      placeholder={review.will_sign.amount}
                      disabled={busy}
                      autoFocus={!review.require_recipient_check}
                      className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted/40"
                    />
                    {amountOk && <CheckIcon className="text-green" />}
                  </label>
                )}

                <button
                  type="submit"
                  disabled={!canSign}
                  className="inline-flex items-center gap-2 rounded bg-green px-4 py-2 font-semibold text-bg hover:brightness-110 disabled:opacity-40"
                >
                  sign <EnterIcon />
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  disabled={busy}
                  className="rounded border border-line px-4 py-2 text-muted hover:text-text disabled:opacity-40"
                >
                  cancel
                </button>

                {step === "checking" && <span className="text-muted">checking with approval layer…</span>}
                {step === "metamask" && <span className="text-amber">confirm in MetaMask…</span>}
              </form>

              {/* What is happening to the payment: wallet, on-chain check, mining */}
              {payRun && (
                <div className="border-t border-line px-5 py-3">
                  <StepList steps={payRun.steps} />
                </div>
              )}
            </>
          )}

          {error && (
            <div className="flex items-start gap-2 border-t border-line px-5 py-3 text-red">
              <XIcon className="mt-0.5" />
              <span>{error}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// "0x9b2E4c…c41D" -> "0x9b2E…c41D". Names like "ravi.eth" are left as they are.
function shortAddress(text) {
  if (!text || !text.startsWith("0x") || text.length < 20) return text;
  return text.slice(0, 6) + "…" + text.slice(-4);
}

// "Who will see this": one row per party, built by the backend from this tx and the settings.
// Colours as on the privacy page: amber = leaves this machine, green = stays on this machine.
const LEVEL_COLORS = { public: "text-amber", remote: "text-amber", local: "text-green" };

function Disclosures({ rows, neverShared }) {
  // Collapsible like the settings sections (open by default; the choice is remembered).
  // Closed, the header still names every party that will see the payment.
  const parties = [...new Set(rows.map((row) => row.party))].join(" · ");
  return (
    <div className="border-b border-line px-5 py-4">
      <Section id="review-who-will-see" title="WHO WILL SEE THIS" summary={parties}>
        <ul className="flex flex-col gap-3">
          {rows.map((row, i) => (
            <li key={i} className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
              <span className={"shrink-0 sm:w-28 " + (LEVEL_COLORS[row.level] || "text-text")}>{row.party}</span>
              <div className="flex min-w-0 flex-col gap-0.5 wrap-anywhere">
                <span className="text-xs text-muted">{row.where}</span>
                <span>{row.sees}</span>
                <span className="text-xs text-muted">{row.why}</span>
              </div>
            </li>
          ))}
        </ul>

        {neverShared && neverShared.length > 0 && (
          <div className="mt-3 border-t border-line pt-3 text-xs wrap-anywhere">
            <span className="text-green">never shared</span>{" "}
            <span className="text-muted">{neverShared.join(" · ")}</span>
          </div>
        )}
      </Section>
    </div>
  );
}

// The exact transaction MetaMask will be asked to sign, as JSON. Collapsible like the section
// above, closed by default (the comparison columns already show what matters).
function RawTx({ tx }) {
  return (
    <div className="min-w-0 border-b border-line px-5 py-4">
      <Section id="review-raw-tx" title="RAW TRANSACTION" summary="what MetaMask will sign, as JSON">
        <pre className="whitespace-pre-wrap break-all text-xs text-muted">{JSON.stringify(tx, null, 2)}</pre>
      </Section>
    </div>
  );
}

// One of the three comparison columns.
// min-w-0 + wrap-anywhere: long text wraps inside the column instead of spilling out.
function Column({ color, title, children }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5 border-line px-5 py-4 wrap-anywhere sm:border-l sm:first:border-l-0">
      <div className={"text-xs tracking-widest " + color}>{title}</div>
      {children}
    </div>
  );
}
