import { useRef, useState } from "react";
import { Dot, PencilIcon, TrashIcon } from "./Icons.jsx";

// Left column: list of chat sessions + "new" button.
// Each chat has a rename and a delete icon (shown on hover, and always on the open chat).
// Rename: the pencil or a double-click on the name; Enter or clicking away saves, Escape cancels.
// Delete asks first.
// Drag the right edge to resize it.
// Deleting removes the chat's messages; its payments stay in the history (privacy page).
// A pulsing dot marks a chat that is still working on a request (`busy`: id -> true).

const MIN_WIDTH = 140;
const MAX_WIDTH = 400;

export default function Sidebar({ sessions, activeId, onSelect, onNew, onDelete, onRename, busy = {} }) {
  const [width, setWidth] = useState(208);
  const [confirming, setConfirming] = useState(null); // id of the chat asking "delete?"
  const [editing, setEditing] = useState(null); // { id, value }: the chat being renamed
  const [error, setError] = useState(null); // { id, text }: why a delete / rename was refused
  const keyHandled = useRef(false); // Enter / Escape already handled: ignore the blur that follows
  const [deleting, setDeleting] = useState(false); // a delete request is on its way

  function startEditing(session) {
    setError(null);
    setConfirming(null);
    keyHandled.current = false;
    setEditing({ id: session.id, value: session.title });
  }

  async function saveName(session) {
    const value = editing.value;
    if (value.trim() === session.title) {
      setEditing(null); // nothing changed
      return;
    }
    try {
      await onRename(session.id, value);
      setEditing(null);
      setError(null);
    } catch (e) {
      setError({ id: session.id, text: e.message }); // stays open so it can be corrected
    }
  }

  async function remove(id) {
    setError(null);
    setDeleting(true);
    try {
      await onDelete(id);
      setConfirming(null);
    } catch (e) {
      setConfirming(null);
      setError({ id: id, text: e.message });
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
        if (editing && editing.id === session.id) {
          return (
            <div key={session.id} className="mb-1">
              <input
                autoFocus
                value={editing.value}
                maxLength={60}
                aria-label="chat name"
                onChange={(event) => setEditing({ id: session.id, value: event.target.value })}
                onFocus={(event) => event.target.select()}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    keyHandled.current = true;
                    saveName(session).finally(() => (keyHandled.current = false));
                  }
                  if (event.key === "Escape") {
                    keyHandled.current = true;
                    setEditing(null);
                    setError(null);
                  }
                }}
                onBlur={() => {
                  if (keyHandled.current) {
                    keyHandled.current = false;
                    return;
                  }
                  saveName(session);
                }}
                className="w-full rounded border border-green/60 bg-panel px-2 py-[7px] text-text outline-none"
              />
              {error && error.id === session.id && <div className="px-2 pt-1 text-xs text-red">{error.text}</div>}
            </div>
          );
        }
        if (confirming === session.id) {
          return (
            <div key={session.id} className="mb-1 flex items-center gap-3 rounded bg-panel px-2 py-2">
              <span className="min-w-0 flex-1 truncate text-red">delete?</span>
              <button
                onClick={() => remove(session.id)}
                disabled={deleting}
                className="text-red hover:brightness-125 disabled:opacity-40"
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
            </div>
          );
        }
        return (
          <div key={session.id} className="mb-1">
            <div
              className={
                "group flex items-center rounded " + (isActive ? "bg-panel text-text" : "text-muted hover:text-text")
              }
            >
              <button
                onClick={() => onSelect(session.id)}
                onDoubleClick={() => startEditing(session)}
                title={session.title}
                className="min-w-0 flex-1 truncate px-2 py-2 text-left"
              >
                {isActive ? "❯ " : "  "}
                {session.title}
                {busy[session.id] && (
                  <span title="working on a request" className="ml-2 inline-flex align-middle">
                    <Dot className="animate-pulse bg-amber" />
                  </span>
                )}
              </button>
              <button
                onClick={() => startEditing(session)}
                title="rename chat"
                aria-label={"rename chat " + session.title}
                className={
                  "shrink-0 py-2 pl-1 text-muted hover:text-text focus:opacity-100 " +
                  (isActive ? "opacity-100" : "opacity-0 group-hover:opacity-100")
                }
              >
                <PencilIcon />
              </button>
              <button
                onClick={() => {
                  setError(null);
                  setConfirming(session.id);
                }}
                title="delete chat"
                aria-label={"delete chat " + session.title}
                className={
                  "shrink-0 px-2 py-2 text-muted hover:text-red focus:opacity-100 " +
                  (isActive ? "opacity-100" : "opacity-0 group-hover:opacity-100")
                }
              >
                <TrashIcon />
              </button>
            </div>
            {error && error.id === session.id && <div className="px-2 pt-1 text-xs text-red">{error.text}</div>}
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
