// =====================================================================
//  Sidebar.jsx  —  left column: the list of chats and the new-chat button
// =====================================================================
//
//  Each chat has a rename and a delete icon (shown on hover, and always on the open chat).
//  Rename: the pencil or a double-click on the name; Enter or clicking away saves, Escape cancels.
//  Delete asks first.
//  Drag the right edge to resize it. The arrow next to SESSIONS folds it to a thin strip (an
//  arrow to unfold, "+" for a new chat); open / folded is remembered in this browser.
//  Deleting removes the chat's messages; its payments stay in the history (privacy page).
//  A pulsing dot marks a chat that is still working on a request (`busy`: id -> true).
// =====================================================================

import { useRef, useState } from "react";
import { ChevronIcon, Dot, PencilIcon, TrashIcon } from "./Icons.jsx";

const MIN_WIDTH = 140;
const MAX_WIDTH = 400;
const FOLDED_WIDTH = 44;
const FOLDED_KEY = "sidebar.folded";

function readFolded() {
  try {
    return localStorage.getItem(FOLDED_KEY) === "1";
  } catch {
    return false; // storage blocked: start open
  }
}

export default function Sidebar({ sessions, activeId, onSelect, onNew, onDelete, onRename, busy = {} }) {
  const [width, setWidth] = useState(208);
  const [folded, setFolded] = useState(readFolded);
  const [resizing, setResizing] = useState(false); // no width animation while dragging

  function fold(value) {
    setFolded(value);
    try {
      localStorage.setItem(FOLDED_KEY, value ? "1" : "0");
    } catch {
      // storage blocked: still works for this visit
    }
  }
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
      setResizing(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    }

    setResizing(true);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    document.body.style.cursor = "col-resize"; // keep the resize cursor while dragging
    document.body.style.userSelect = "none"; // don't select text while dragging
  }

  const anyBusy = sessions.some((s) => busy[s.id]);
  const animate = resizing ? "" : " transition-[width] duration-200 ease-out motion-reduce:transition-none";

  if (folded) {
    return (
      <aside
        style={{ width: FOLDED_WIDTH }}
        className={"flex shrink-0 flex-col items-center gap-3 overflow-hidden border-r border-line py-3" + animate}
      >
        <button onClick={() => fold(false)} title="show chats" aria-label="show chats" aria-expanded={false}
          className="rounded p-1.5 text-muted hover:bg-panel hover:text-text">
          <ChevronIcon />
        </button>
        <button onClick={onNew} title="new chat" aria-label="new chat"
          className="rounded px-2 py-1 text-green hover:bg-panel">
          +
        </button>
        {anyBusy && (
          <span title="a chat is still working" className="animate-pulse">
            <Dot className="bg-amber" />
          </span>
        )}
      </aside>
    );
  }

  return (
    <aside style={{ width: width }} className={"relative flex shrink-0 flex-col overflow-hidden border-r border-line p-3" + animate}>
      <div className="mb-3 flex shrink-0 items-center px-1 text-xs tracking-widest text-muted">
        <span>SESSIONS</span>
        <button onClick={() => fold(true)} title="hide chats" aria-label="hide chats" aria-expanded={true}
          className="ml-auto rounded p-1 hover:bg-panel hover:text-text">
          <ChevronIcon className="rotate-180" />
        </button>
      </div>

      {/* Only the chat list scrolls: the header and "+ new" stay in place */}
      <div className="-mr-2 min-h-0 flex-1 overflow-y-auto pr-2">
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
      </div>

      <button onClick={onNew} className="mt-1 shrink-0 self-start px-3 py-2 text-green hover:underline">
        + new
      </button>

      {/* Drag handle on the right edge */}
      <div
        onPointerDown={startResize}
        title="drag to resize"
        className="absolute top-0 right-0 h-full w-1.5 cursor-col-resize hover:bg-line"
      />
    </aside>
  );
}
