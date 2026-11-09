import { useEffect, useRef, useState } from "react";
import { getMessages, sendMessage, cancelProposal } from "../api.js";
import Message from "./Message.jsx";
import ReviewSign from "./ReviewSign.jsx";

// The main chat area for one session.
// It keeps the list of messages, and an input box at the bottom.
export default function Console({ sessionId, sessionTitle }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [waiting, setWaiting] = useState(false); // true while backend is thinking
  const [reviewingId, setReviewingId] = useState(null); // proposal open in review & sign
  const bottomRef = useRef(null);

  // Load this session's history when it opens.
  useEffect(() => {
    getMessages(sessionId).then(setMessages);
  }, [sessionId]);

  // Always scroll to the newest message.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, waiting]);

  // Send text to the backend and add its replies to the chat.
  async function send(text) {
    text = text.trim();
    if (!text || waiting) return;

    // Show the user's message right away.
    setMessages((old) => [...old, { type: "user", text: text }]);
    setInput("");
    setWaiting(true);

    try {
      const result = await sendMessage(sessionId, text);
      setMessages((old) => [...old, ...result.replies]);
    } catch (error) {
      setMessages((old) => [...old, { type: "error", text: error.message }]);
    } finally {
      setWaiting(false);
    }
  }

  async function handleCancel(proposalId) {
    await cancelProposal(proposalId);
    // Mark that proposal as cancelled so its buttons disappear.
    setMessages((old) =>
      old.map((m) => (m.type === "proposal" && m.id === proposalId ? { ...m, status: "cancelled" } : m))
    );
  }

  // Replace a proposal with a newer version from the backend
  // (e.g. after the user verified the recipient address).
  function handleUpdate(updated) {
    setMessages((old) => old.map((m) => (m.type === "proposal" && m.id === updated.id ? updated : m)));
  }

  // Open the review & sign screen for this proposal.
  function handleReview(proposal) {
    setReviewingId(proposal.id);
  }

  // Called by the review screen after MetaMask returned a tx hash.
  function handleSigned(proposalId, txHash) {
    setReviewingId(null);
    setMessages((old) => [
      ...old.map((m) =>
        m.type === "proposal" && m.id === proposalId ? { ...m, status: "signed", tx_hash: txHash } : m
      ),
      { type: "info", text: "✓ signed and sent · tx " + txHash.slice(0, 10) + "…" + txHash.slice(-4) },
    ]);
  }

  return (
    <main className="flex min-w-0 flex-1 flex-col">
      {/* Message list */}
      <div className="flex-1 overflow-y-auto px-6 py-8">
        <div className="mx-auto flex max-w-3xl flex-col gap-5">
          {messages.length === 0 && !waiting && (
            <div className="text-muted">Try: pay ravi 0.05 eth for the logo design work</div>
          )}

          {messages.map((message, index) => (
            <Message
              key={index}
              message={message}
              onAnswer={send}
              onReview={handleReview}
              onCancel={handleCancel}
              onUpdate={handleUpdate}
            />
          ))}

          {waiting && <div className="animate-pulse text-muted">efw is thinking…</div>}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Input box */}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          send(input);
        }}
        className="mx-auto mb-5 flex w-full max-w-3xl items-center gap-3 rounded border border-line bg-panel px-4 py-3"
      >
        <span className="text-green">❯</span>
        <input
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="what do you want to do?"
          disabled={waiting}
          autoFocus
          className="flex-1 bg-transparent outline-none placeholder:text-muted"
        />
        <span className="text-xs text-muted">/ commands</span>
      </form>

      {reviewingId && (
        <ReviewSign
          proposalId={reviewingId}
          sessionTitle={sessionTitle}
          onClose={() => setReviewingId(null)}
          onSigned={handleSigned}
        />
      )}
    </main>
  );
}
