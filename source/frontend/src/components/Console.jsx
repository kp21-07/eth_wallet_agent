// =====================================================================
//  Console.jsx  —  the chat: messages, input box, attachments, @contact picker, queued messages
// =====================================================================

import { Fragment, useEffect, useRef, useState } from "react";
import {
  getMessages,
  sendMessage,
  cancelProposal,
  getWallet,
  answerClarification,
  getProgress,
  stopRequest,
  getContacts,
  UPLOAD_TYPES,
  UPLOAD_MAX_BYTES,
  getConfig,
} from "../api.js";
import { COMMANDS } from "../commands.js";
import { PaperclipIcon, XIcon } from "./Icons.jsx";
import Message, { formatSize } from "./Message.jsx";
import { Handled, LiveProgress, trailStage } from "./Progress.jsx";
import ReviewSign from "./ReviewSign.jsx";

const POLL_MS = 500; // how often the live progress is asked for while a request runs

// Messages typed while a request is still being answered wait here, per chat, and are sent one
// by one, in order, as each answer arrives (the local model answers one request at a time
// anyway). Outside the component, so switching chats doesn't lose them; they go out when you
// are back in that chat. A queue pauses while the latest answer is a form waiting for you: a new
// message would close that form before you saw it.
const queues = new Map(); // sessionId -> [{ id, text, file }]
let queueSeq = 0;

// The main chat area for one session.
// It keeps the list of messages, and an input box at the bottom.
// Text starting with "/" is a command (see commands.js), handled here.
// While a request runs, a live card shows its steps (polled from GET /progress).
export default function Console({ sessionId, sessionTitle, onNewSession, onNavigate, onWalletChanged, onBusy }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [waiting, setWaiting] = useState(false); // true while backend is thinking
  const [stopping, setStopping] = useState(false); // stop pressed, waiting for the request to end
  const [run, setRun] = useState(null); // live progress of the request being answered
  const [attached, setAttached] = useState(false); // following a request started before this chat was opened
  const [reviewingId, setReviewingId] = useState(null); // proposal open in review & sign
  const [menuIndex, setMenuIndex] = useState(0); // highlighted row in the command menu
  // "@" tags: picking a contact from the address book here confirms it (no form asks again).
  const [contactList, setContactList] = useState(null); // null = not loaded (reloaded after each send)
  const [tags, setTags] = useState([]); // contact names picked for the message being typed
  const [tagIndex, setTagIndex] = useState(0);
  const [tagDismissed, setTagDismissed] = useState(false); // Esc closes the list until the next keystroke
  const [file, setFile] = useState(null); // attached file (one per message), sent with the next message
  const [fileError, setFileError] = useState(null);
  const [dragging, setDragging] = useState(false); // a file is being dragged over the chat
  const [maxBytes, setMaxBytes] = useState(UPLOAD_MAX_BYTES); // the backend's limit (changeable in settings)
  const [queued, setQueuedState] = useState(() => queues.get(sessionId) || []); // sent while busy
  const delivering = useRef(false); // one send at a time (also against React running an effect twice)

  function setQueued(update) {
    setQueuedState((old) => {
      const next = typeof update === "function" ? update(old) : update;
      queues.set(sessionId, next);
      return next;
    });
  }

  useEffect(() => {
    getConfig()
      .then((c) => setMaxBytes(c.values.upload_max_bytes))
      .catch(() => {}); // keep the default; the backend checks the size anyway
  }, []);
  const bottomRef = useRef(null);
  const inputRef = useRef(null);
  const fileInputRef = useRef(null);

  // Load this session's history when it opens. If a request is still running here (sent
  // before switching to another chat), follow its progress until it is answered.
  useEffect(() => {
    getMessages(sessionId).then(setMessages);
    getProgress(sessionId)
      .then((r) => {
        if (r && r.kind === "request" && r.state === "running") {
          setRun(r);
          setAttached(true);
          setWaiting(true);
          onBusy?.(sessionId);
        }
      })
      .catch(() => {});
  }, [sessionId]);

  // While waiting: ask for the progress every POLL_MS. Only a running request counts, so the
  // previous (finished) run never shows before this one has started.
  useEffect(() => {
    if (!waiting) return;
    let stopped = false;
    async function poll() {
      while (!stopped) {
        const r = await getProgress(sessionId).catch(() => null);
        if (stopped) return;
        if (r && r.kind === "request" && r.state === "running") {
          setRun(r);
        } else if (attached) {
          // the request we were following has been answered: show its replies
          setMessages(await getMessages(sessionId));
          setAttached(false);
          setWaiting(false);
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      }
    }
    poll();
    return () => {
      stopped = true;
    };
  }, [waiting, attached, sessionId]);

  // Always scroll to the newest message.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, waiting]);

  // Grow the text box with its content (up to max-h, then it scrolls).
  // Setting height to "auto" first lets it shrink again when text is deleted.
  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = box.scrollHeight + "px";
  }, [input]);

  // Command menu: shown while the input is "/" + letters (no space yet).
  const menuOpen = input.startsWith("/") && !input.includes(" ");
  const menuItems = menuOpen ? COMMANDS.filter((c) => c.name.startsWith(input.toLowerCase())) : [];

  // Contact menu: shown while the text ends in "@" + part of a name.
  const tagMatch = input.startsWith("/") ? null : input.match(/(?:^|\s)@([^@\n]{0,40})$/);
  const tagQuery = tagMatch ? tagMatch[1].trimStart().toLowerCase() : null;
  const tagItems =
    tagMatch && contactList ? contactList.filter((c) => c.name.toLowerCase().includes(tagQuery)).slice(0, 8) : [];
  // A space in the query with nothing matching means the user moved on ("@ravi sends…" isn't a name).
  const tagOpen = !!tagMatch && !tagDismissed && (tagItems.length > 0 || !tagQuery.includes(" "));
  const tagCurrent = Math.min(tagIndex, Math.max(tagItems.length - 1, 0));

  const tagWanted = !!tagMatch;
  useEffect(() => {
    if (tagWanted && contactList === null)
      getContacts().then((r) => setContactList(r.contacts || []), () => setContactList([]));
  }, [tagWanted, contactList]);

  function pickContact(contact) {
    setInput(input.slice(0, input.length - tagMatch[1].length - 1) + "@" + contact.name + " ");
    setTags((old) => (old.includes(contact.name) ? old : [...old, contact.name]));
    setTagIndex(0);
    inputRef.current?.focus();
  }

  // Attach a file (from the button or a drop). Checked here for a quick message;
  // the backend checks type and size again.
  function attach(picked) {
    if (!picked) return;
    const ext = "." + picked.name.split(".").pop().toLowerCase();
    if (!picked.name.includes(".") || !UPLOAD_TYPES.includes(ext)) {
      setFileError(picked.name + ": unsupported file type (allowed: " + UPLOAD_TYPES.join(" ") + ")");
    } else if (picked.size > maxBytes) {
      setFileError(picked.name + ": larger than " + formatSize(maxBytes));
    } else {
      setFile(picked);
      setFileError(null);
    }
    inputRef.current?.focus();
  }

  function handleDrop(event) {
    event.preventDefault();
    setDragging(false);
    const dropped = event.dataTransfer.files;
    if (dropped.length > 1) setFileError("one file per message");
    else attach(dropped[0]);
  }

  // The latest answer is a form still waiting for the user: queued messages wait too.
  const last = messages[messages.length - 1];
  const pausedByForm = !waiting && last?.type === "clarify" && (last.status || "open") === "open";
  const askedQuestion = pausedByForm && !(last.fields && last.fields.length); // answered in the chat box

  // Send text to the backend (or run it as a command) and show the replies. While a request is
  // still being answered (or others are queued), the message joins this chat's queue instead.
  async function send(text) {
    text = text.trim();
    if (!text) return;
    setInput("");
    const picked = tags.filter((name) => text.includes("@" + name)); // a tag the user deleted doesn't count
    setTags([]);
    setContactList(null); // contacts may change before the next "@"

    if (text.startsWith("/")) {
      runCommand(text); // commands work at once, even while waiting
      return;
    }

    if (waiting || queued.length > 0) {
      setQueued((old) => [...old, { id: ++queueSeq, text: text, file: file, contacts: picked }]);
      setFile(null);
      setFileError(null);
      return;
    }
    deliver(text, file, picked);
    setFile(null);
  }

  // Send the next queued message when nothing is running (and no form is waiting for an answer).
  useEffect(() => {
    if (waiting || pausedByForm || queued.length === 0 || delivering.current) return;
    const [next, ...rest] = queued;
    setQueued(rest);
    deliver(next.text, next.file, next.contacts);
  }, [waiting, pausedByForm, queued]);

  // Send one message now and show the replies.
  async function deliver(text, sent, contacts = []) {
    delivering.current = true;
    // Show the user's message right away.
    const shown = { type: "user", text: text };
    if (sent) shown.attachment = { name: sent.name, size: sent.size };
    setMessages((old) => [...old, shown]);
    setFileError(null);
    setRun(null);
    setStopping(false);
    setWaiting(true);
    onBusy?.(sessionId); // the sidebar marks this chat until it has answered

    try {
      const result = await sendMessage(sessionId, text, sent, contacts);
      setMessages((old) => [...old, ...result.replies]);
    } catch (error) {
      setMessages((old) => [...old, { type: "error", text: error.message }]);
    } finally {
      delivering.current = false;
      setWaiting(false);
    }
  }

  // ---------------------------------------------------------------------
  // Commands
  // ---------------------------------------------------------------------
  async function runCommand(text) {
    const name = text.split(" ")[0].toLowerCase();

    // Show the command the user typed, followed by the result.
    function show(reply) {
      setMessages((old) => [...old, { type: "user", text: text }, reply]);
    }

    try {
      switch (name) {
        case "/help": {
          const lines = COMMANDS.map((c) => c.name.padEnd(10) + c.description);
          show({ type: "info", text: lines.join("\n") });
          break;
        }
        case "/balance": {
          const wallet = await getWallet();
          show({ type: "info", text: "balance: " + wallet.balance + " ETH on " + wallet.network });
          break;
        }
        case "/address": {
          const wallet = await getWallet();
          show({ type: "info", text: "your address: " + wallet.address });
          break;
        }
        case "/cancel": {
          // Open = still pending (not yet handed to the wallet); the backend refuses the rest.
          const isOpen = (m) => m.type === "proposal" && (m.status || "pending") === "pending";
          const open = messages.filter(isOpen);
          for (const proposal of open) await cancelProposal(proposal.id);
          setMessages((old) => old.map((m) => (isOpen(m) ? { ...m, status: "cancelled" } : m)));
          show({
            type: "info",
            text: open.length === 0 ? "nothing to cancel" : "cancelled " + open.length + " proposal(s)",
          });
          break;
        }
        case "/settings":
        case "/permissions": // alias, not listed in commands.js
          onNavigate("settings");
          break;
        case "/privacy":
          onNavigate("privacy");
          break;
        case "/new":
          onNewSession();
          break;
        case "/clear":
          setMessages([]);
          break;
        default:
          show({ type: "error", text: "unknown command " + name + " — type /help" });
      }
    } catch (error) {
      show({ type: "error", text: error.message });
    }
  }

  // Keyboard inside the text box:
  //   Enter = send, Shift+Enter = new line,
  //   and when the command menu is open: arrows / Tab / Enter / Escape.
  function handleKeyDown(event) {
    if (tagOpen && tagItems.length > 0) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const step = event.key === "ArrowDown" ? 1 : -1;
        setTagIndex((tagCurrent + step + tagItems.length) % tagItems.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        pickContact(tagItems[tagCurrent]);
        return;
      }
      if (event.key === "Escape") {
        setTagDismissed(true);
        return;
      }
    }
    if (!menuOpen || menuItems.length === 0) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        send(input);
      }
      return;
    }
    const index = Math.min(menuIndex, menuItems.length - 1);

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setMenuIndex((index + 1) % menuItems.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setMenuIndex((index - 1 + menuItems.length) % menuItems.length);
    } else if (event.key === "Tab") {
      event.preventDefault();
      setInput(menuItems[index].name);
    } else if (event.key === "Enter") {
      event.preventDefault();
      send(menuItems[index].name);
    } else if (event.key === "Escape") {
      setInput("");
    }
  }

  // ---------------------------------------------------------------------
  // Proposals
  // ---------------------------------------------------------------------
  async function handleCancel(proposalId) {
    await cancelProposal(proposalId);
    // Mark that proposal as cancelled so its buttons disappear.
    setMessages((old) =>
      old.map((m) => (m.type === "proposal" && m.id === proposalId ? { ...m, status: "cancelled" } : m))
    );
  }

  // Open the review & sign screen for this proposal.
  function handleReview(proposal) {
    setReviewingId(proposal.id);
  }

  // Called by the review screen after MetaMask sent the tx and the backend checked it.
  // `result` = the backend's answer from POST /api/proposals/{id}/result (reportResult):
  //   { status: "confirmed" | "submitted", message: "✓ confirmed in block 12 · fee …" }
  function handleSigned(proposalId, txHash, result) {
    setReviewingId(null);
    setMessages((old) => [
      ...old.map((m) => {
        if (m.type !== "proposal") return m;
        if (m.id === proposalId) {
          return { ...m, status: result.status, tx_hash: txHash, handled: result.handled || m.handled }; // + signing steps
        }
        // A confirmed approval unblocks the swap that waited for it (the backend clears
        // waiting_for the same way), so its "sign the approval above first" note goes away.
        if (result.status === "confirmed" && m.waiting_for === proposalId && (m.status || "pending") === "pending") {
          return { ...m, waiting_for: null };
        }
        return m;
      }),
      ...(result.message ? [{ type: "info", text: result.message }] : []),
    ]);
    onWalletChanged(); // the balance changed — App re-reads it for the top bar
  }

  // ---------------------------------------------------------------------
  // Clarification form
  // ---------------------------------------------------------------------
  // The user filled in the missing values. The backend completes its stored plan
  // (no model call) and replies like POST /messages, usually with a proposal.
  // If the backend rejects a value, the error is thrown back to the form to show.
  // `contacts` = { confirmed_contacts: [keys], save_contacts: [keys] } (see api.js).
  async function handleFill(message, values, contacts = {}) {
    const result = await answerClarification(message.id, values, contacts);
    const saved = result.replies.find((r) => r.type === "info" && r.text.startsWith("saved to your contacts"));
    const listed = (prefix) => {
      const reply = result.replies.find((r) => r.type === "info" && r.text.startsWith(prefix));
      return reply ? reply.text.replace(prefix, "").split(", ") : [];
    };
    setMessages((old) => [
      ...old.map((m) =>
        m === message
          ? {
              ...m,
              status: "answered",
              values: values,
              confirmed_contacts: contacts.confirmed_contacts || [],
              // names the backend saved (it says so in an info reply)
              saved_contacts: saved ? saved.text.replace("saved to your contacts: ", "").split(", ") : [],
              replaced_contacts: listed("updated address in your contacts: "),
              added_accounts: listed("added to your accounts: "),
            }
          : m,
      ),
      ...result.replies,
    ]);
  }

  // Index of the newest message the user sent to the backend (slash commands stay local).
  // Forms above it are closed: the backend only accepts an answer to the newest one.
  const lastSentIndex = messages.reduce(
    (last, m, i) => (m.type === "user" && !m.text.startsWith("/") ? i : last),
    -1,
  );

  return (
    <main
      className="relative flex min-w-0 flex-1 flex-col"
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault(); // allows dropping here
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false);
      }}
      onDrop={handleDrop}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-3 z-10 flex items-center justify-center rounded border-2 border-dashed border-muted bg-bg/80 text-muted">
          drop a file to attach it · {UPLOAD_TYPES.join(" ")} · up to {formatSize(maxBytes)} · read as
          untrusted content
        </div>
      )}
      {/* Message list */}
      <div className="flex-1 overflow-y-auto px-6 py-8">
        <div className="mx-auto flex max-w-3xl flex-col gap-5">
          {messages.length === 0 && !waiting && (
            <div className="text-muted">
              Try: pay 0x1234567890123456789012345678901234567890 0.05 eth · or type / for commands
            </div>
          )}

          {messages.map((message, index) => (
            <Fragment key={index}>
              <Message
                message={message}
                isLatest={index === messages.length - 1 && !waiting}
                superseded={index < lastSentIndex}
                onAnswer={send}
                onFill={handleFill}
                onReview={handleReview}
                onCancel={handleCancel}
              />
              {message.handled && (
                <Handled trail={message.handled} stage={trailStage(message)} />
              )}
            </Fragment>
          ))}

          {waiting && (
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1">
                <LiveProgress run={run} />
              </div>
              <button
                onClick={() => {
                  setStopping(true);
                  stopRequest(sessionId).catch(() => setStopping(false));
                }}
                disabled={stopping}
                title="stop this request (a model call already running finishes first)"
                className="shrink-0 rounded border border-line px-2 text-xs text-muted hover:border-red hover:text-red disabled:opacity-60 disabled:hover:border-line disabled:hover:text-muted"
              >
                {stopping ? "stopping…" : "■ stop"}
              </button>
            </div>
          )}

          {/* Messages sent while busy, waiting their turn */}
          {queued.length > 0 && (
            <div className="flex flex-col gap-2">
              {pausedByForm && (
                <div className="text-xs text-amber">
                  {askedQuestion
                    ? "paused: answer the question above first, or send the next one now"
                    : "paused: answer the form above first, or send the next one now (it closes the form)"}
                </div>
              )}
              {queued.map((q, i) => (
                <div key={q.id} className="flex items-start gap-3 opacity-60">
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    <span className="text-green">you ❯</span> {q.text}
                    {q.file && <span className="text-xs text-muted"> · {q.file.name}</span>}
                  </span>
                  <span className="shrink-0 text-xs text-muted">queued</span>
                  {pausedByForm && i === 0 && (
                    <button
                      onClick={() => {
                        setQueued((old) => old.slice(1));
                        deliver(q.text, q.file, q.contacts);
                      }}
                      className="shrink-0 text-xs text-muted underline hover:text-text"
                    >
                      send now
                    </button>
                  )}
                  <button
                    onClick={() => setQueued((old) => old.filter((x) => x.id !== q.id))}
                    title="remove from the queue"
                    aria-label={"remove queued message " + q.text}
                    className="shrink-0 text-muted hover:text-red"
                  >
                    <XIcon />
                  </button>
                </div>
              ))}
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Input box (+ command menu above it) */}
      <div className="relative mx-auto mb-5 w-full max-w-3xl">
        {tagOpen && (
          <ul
            role="listbox"
            aria-label="contacts"
            className="absolute bottom-full mb-2 max-h-64 w-full overflow-auto rounded border border-line bg-bg"
          >
            {contactList === null ? (
              <li className="px-4 py-2 text-muted">loading contacts…</li>
            ) : tagItems.length === 0 ? (
              <li className="px-4 py-2 text-muted">
                {contactList.length ? "no contact matches" : "no saved contacts yet"}
              </li>
            ) : (
              tagItems.map((c, i) => (
                <li
                  key={c.name}
                  role="option"
                  aria-selected={i === tagCurrent}
                  onMouseDown={(event) => {
                    event.preventDefault(); // keep focus in the box
                    pickContact(c);
                  }}
                  onMouseEnter={() => setTagIndex(i)}
                  className={"flex cursor-pointer justify-between gap-4 px-4 py-2 " + (i === tagCurrent ? "bg-panel" : "")}
                >
                  <span className="text-green wrap-anywhere">@{c.name}</span>
                  <span className="shrink-0 text-muted">
                    {c.address.slice(0, 6)}…{c.address.slice(-4)}
                  </span>
                </li>
              ))
            )}
          </ul>
        )}
        {menuItems.length > 0 && (
          <ul className="absolute bottom-full mb-2 w-full overflow-hidden rounded border border-line bg-bg">
            {menuItems.map((command, i) => (
              <li key={command.name}>
                <button
                  type="button"
                  onMouseEnter={() => setMenuIndex(i)}
                  onClick={() => send(command.name)}
                  className={
                    "flex w-full gap-4 px-4 py-2 text-left " +
                    (i === Math.min(menuIndex, menuItems.length - 1) ? "bg-panel" : "")
                  }
                >
                  <span className="w-20 text-green">{command.name}</span>
                  <span className="text-muted">{command.description}</span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {/* Attached file (sent with the next message) or why it couldn't be attached */}
        {(file || fileError) && (
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
            {file && (
              <span className="flex items-center gap-1.5 rounded border border-line bg-panel px-2 py-1">
                <PaperclipIcon />
                <span className="max-w-64 truncate">{file.name}</span>
                <span className="text-muted">{formatSize(file.size)} · untrusted</span>
                <button
                  type="button"
                  onClick={() => setFile(null)}
                  aria-label={"remove " + file.name}
                  className="text-muted hover:text-text"
                >
                  <XIcon />
                </button>
              </span>
            )}
            {fileError && <span className="text-red">{fileError}</span>}
          </div>
        )}

        <form
          onSubmit={(event) => {
            event.preventDefault();
            send(input);
          }}
          className="flex items-start gap-3 rounded border border-line bg-panel px-4 py-3"
        >
          {/* Everything on this row is one line tall (leading-6 / h-6), so the prompt,
              the first line of text and the buttons stay level as the box grows. */}
          <span className="leading-6 text-green">❯</span>
          {/* textarea (not input) so long text wraps onto new lines */}
          <textarea
            ref={inputRef}
            rows={1}
            value={input}
            onChange={(event) => {
              setInput(event.target.value);
              setMenuIndex(0);
              setTagIndex(0);
              setTagDismissed(false);
            }}
            onKeyDown={handleKeyDown}
            placeholder={
              file
                ? "what should I do with " + file.name + "?"
                : waiting
                  ? "type your next message — it is sent when this one is answered"
                  : askedQuestion
                    ? "type your answer"
                    : "what do you want to do?"
            }
            autoFocus
            className="max-h-48 min-w-0 flex-1 resize-none bg-transparent leading-6 outline-none wrap-anywhere placeholder:text-muted"
          />
          <input
            ref={fileInputRef}
            type="file"
            accept={UPLOAD_TYPES.join(",")}
            className="hidden"
            onChange={(event) => {
              attach(event.target.files[0]);
              event.target.value = ""; // so picking the same file again still fires
            }}
          />
          {/* Right-hand buttons: one group, centred on the first text line */}
          <div className="flex h-6 shrink-0 items-center gap-1 text-xs text-muted">
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              title={"attach a file (" + UPLOAD_TYPES.join(" ") + ", up to " + formatSize(maxBytes) + ")"}
              aria-label="attach a file"
              className="flex h-6 items-center gap-1.5 rounded px-2 hover:bg-bg hover:text-text disabled:opacity-40"
            >
              {/* icons are 1em, so text-sm sets its size; the flex box centres it with the text */}
              <span className="flex items-center text-sm">
                <PaperclipIcon />
              </span>
              attach
            </button>
            <span className="h-3 w-px bg-line" />
            <button
              type="button"
              onClick={() => {
                setInput("/");
                inputRef.current?.focus();
              }}
              className="flex h-6 items-center rounded px-2 hover:bg-bg hover:text-text"
            >
              / commands
            </button>
          </div>
        </form>
      </div>

      {reviewingId && (
        <ReviewSign
          proposalId={reviewingId}
          sessionId={sessionId}
          sessionTitle={sessionTitle}
          onClose={() => setReviewingId(null)}
          onSigned={handleSigned}
        />
      )}
    </main>
  );
}
