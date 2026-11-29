import { Fragment, useEffect, useRef, useState } from "react";
import {
  getMessages,
  sendMessage,
  cancelProposal,
  getWallet,
  answerClarification,
  getProgress,
  UPLOAD_TYPES,
  UPLOAD_MAX_BYTES,
  getConfig,
} from "../api.js";
import { COMMANDS } from "../commands.js";
import { PaperclipIcon, XIcon } from "./Icons.jsx";
import Message, { formatSize } from "./Message.jsx";
import { Handled, LiveProgress } from "./Progress.jsx";
import ReviewSign from "./ReviewSign.jsx";

const POLL_MS = 500; // how often the live progress is asked for while a request runs

// The main chat area for one session.
// It keeps the list of messages, and an input box at the bottom.
// Text starting with "/" is a command (see commands.js), handled here.
// While a request runs, a live card shows its steps (polled from GET /progress).
export default function Console({ sessionId, sessionTitle, onNewSession, onNavigate, onWalletChanged, onBusy }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [waiting, setWaiting] = useState(false); // true while backend is thinking
  const [run, setRun] = useState(null); // live progress of the request being answered
  const [attached, setAttached] = useState(false); // following a request started before this chat was opened
  const [reviewingId, setReviewingId] = useState(null); // proposal open in review & sign
  const [menuIndex, setMenuIndex] = useState(0); // highlighted row in the command menu
  const [file, setFile] = useState(null); // attached file (one per message), sent with the next message
  const [fileError, setFileError] = useState(null);
  const [dragging, setDragging] = useState(false); // a file is being dragged over the chat
  const [maxBytes, setMaxBytes] = useState(UPLOAD_MAX_BYTES); // the backend's limit (changeable in settings)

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
    if (waiting) return;
    const dropped = event.dataTransfer.files;
    if (dropped.length > 1) setFileError("one file per message");
    else attach(dropped[0]);
  }

  // Send text to the backend (or run it as a command) and show the replies.
  async function send(text) {
    text = text.trim();
    if (!text || waiting) return;
    setInput("");

    if (text.startsWith("/")) {
      runCommand(text);
      return;
    }

    // Show the user's message right away.
    const sent = file;
    const shown = { type: "user", text: text };
    if (sent) shown.attachment = { name: sent.name, size: sent.size };
    setMessages((old) => [...old, shown]);
    setFile(null);
    setFileError(null);
    setRun(null);
    setWaiting(true);
    onBusy?.(sessionId); // the sidebar marks this chat until it has answered

    try {
      const result = await sendMessage(sessionId, text, sent);
      setMessages((old) => [...old, ...result.replies]);
    } catch (error) {
      setMessages((old) => [...old, { type: "error", text: error.message }]);
    } finally {
      setWaiting(false);
    }
  }

  // ---------------- commands ----------------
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
        case "/permissions": // old name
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

  // ---------------- proposals ----------------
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
  // `result` = backend's answer from POST /result:
  //   { status: "confirmed" | "submitted", message: "✓ confirmed in block 12 · fee …" }
  function handleSigned(proposalId, txHash, result) {
    setReviewingId(null);
    setMessages((old) => [
      ...old.map((m) =>
        m.type === "proposal" && m.id === proposalId
          ? { ...m, status: result.status, tx_hash: txHash, handled: result.handled || m.handled } // + signing steps
          : m
      ),
      ...(result.message ? [{ type: "info", text: result.message }] : []),
    ]);
    onWalletChanged(); // the balance changed — App re-reads it for the top bar
  }

  // ---------------- clarification form ----------------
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
              Try: pay 0x9b2E4c1a77d0e3f5b6a8c9d0e1f2a3b4c5d6c41D 0.05 eth · or type / for commands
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
                <Handled
                  trail={message.handled}
                  pending={message.type === "proposal" && ["pending", "authorised", undefined].includes(message.status)}
                />
              )}
            </Fragment>
          ))}

          {waiting && <LiveProgress run={run} />}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Input box (+ command menu above it) */}
      <div className="relative mx-auto mb-5 w-full max-w-3xl">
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
            }}
            onKeyDown={handleKeyDown}
            placeholder={file ? "what should I do with " + file.name + "?" : "what do you want to do?"}
            disabled={waiting}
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
              disabled={waiting}
              title="attach a file (.txt .md .csv .json .html .pdf, up to 1 MB)"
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
