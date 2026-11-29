import { useState } from "react";
import { XIcon } from "./Icons.jsx";

// Left column: list of chat sessions + "new" button.
// Drag the right edge to resize it.
// Each chat has an × (on hover, always on the open one) that asks "delete chat? yes · no"
// in place. Its messages are removed; its payments stay in the history (privacy page).

const MIN_WIDTH = 140;
const MAX_WIDTH = 400;

export default function Sidebar({ sessions, activeId, onSelect, onNew, onDelete }) {
  const [width, setWidth] = useState(208);
  const [confirming, setConfirming] = useState(null); // id of the chat asking "delete?"
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState(null); // why the backend refused, shown in that row

  function ask(id) {
    setConfirming(id);
    setError(null);
  }

  async function confirmDelete(id) {
    setDeleting(true);
    try {
      await onDelete(id);
      setConfirming(null);
    } catch (e) {
      setError(e.message); // e.g. a payment from this chat is waiting for the wallet
    } finally {
      setDeleting(false);
    }
  }

  // Called when the user presses the mouse on the drag handle.
  function startResize(event) {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = width;

    function onMove(moveEvent) {
      const newWidth = startWidth + (moveEvent.clientX - startX);
      setWidth(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, newWidth)));
    }

    function onUp() {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    }

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    document.body.style.cursor = "col-resize"; // keep the resize cursor while dragging
    document.body.style.userSelect = "none"; // don't select text while dragging
  }

  return (
    <aside style={{ width: width }} className="relative shrink-0 border-r border-line p-3">
      <div className="mb-3 px-1 text-xs tracking-widest text-muted">SESSIONS</div>

      {sessions.map((session) => {
        const isActive = session.id === activeId;

        if (confirming === session.id) {
          return (
            <div key={session.id} className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1 rounded bg-panel px-2 py-2">
              <span className="text-muted">delete chat?</span>
              <button
                onClick={() => confirmDelete(session.id)}
                disabled={deleting}
                className="text-red hover:underline disabled:opacity-40"
              >
                yes
              </button>
              <button
                onClick={() => setConfirming(null)}
                disabled={deleting}
                className="text-muted hover:text-text disabled:opacity-40"
              >
                no
              </button>
              {error && <span className="w-full text-xs text-red">{error}</span>}
            </div>
          );
        }

        return (
          <div key={session.id} className="group relative mb-1">
            <button
              onClick={() => onSelect(session.id)}
              className={
                "block w-full truncate rounded py-2 pr-7 pl-2 text-left " +
                (isActive ? "bg-panel text-text" : "text-muted hover:text-text")
              }
            >
              {isActive ? "❯ " : "  "}
              {session.title}
            </button>
            <button
              onClick={() => ask(session.id)}
              title="delete chat"
              aria-label={"delete chat " + session.title}
              className={
                "absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-0.5 text-muted hover:text-red focus:opacity-100 " +
                (isActive ? "opacity-100" : "opacity-0 group-hover:opacity-100")
              }
            >
              <XIcon />
            </button>
          </div>
        );
      })}

      <button onClick={onNew} className="mt-1 px-3 py-2 text-green hover:underline">
        + new
      </button>

      {/* Drag handle on the right edge */}
      <div
        onPointerDown={startResize}
        title="drag to resize"
        className="absolute top-0 -right-1 h-full w-2 cursor-col-resize hover:bg-line"
      />
    </aside>
  );
}
