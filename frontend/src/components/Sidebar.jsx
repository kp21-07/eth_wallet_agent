import { useState } from "react";

// Left column: list of chat sessions + "new" button.
// Drag the right edge to resize it.

const MIN_WIDTH = 140;
const MAX_WIDTH = 400;

export default function Sidebar({ sessions, activeId, onSelect, onNew }) {
  const [width, setWidth] = useState(208);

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
        return (
          <button
            key={session.id}
            onClick={() => onSelect(session.id)}
            className={
              "mb-1 block w-full truncate rounded px-2 py-2 text-left " +
              (isActive ? "bg-panel text-text" : "text-muted hover:text-text")
            }
          >
            {isActive ? "❯ " : "  "}
            {session.title}
          </button>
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
