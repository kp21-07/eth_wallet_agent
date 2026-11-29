import { useEffect, useState } from "react";
import { getWallet, getSessions, createSession, deleteSession } from "./api.js";
import TopBar from "./components/TopBar.jsx";
import Sidebar from "./components/Sidebar.jsx";
import Console from "./components/Console.jsx";
import Permissions from "./components/Permissions.jsx";
import Privacy from "./components/Privacy.jsx";
import StatusBar from "./components/StatusBar.jsx";

// Page layout:
//
//   ┌──────── TopBar (console | permissions | privacy) ────────┐
//   │ Sidebar │  Console    or  Permissions    or  Privacy     │
//   └──────────────────────── StatusBar ───────────────────────┘
//
// `page` decides which one is shown. No router needed for three pages.
// The console stays mounted (only hidden) while another page is open, so switching tabs keeps
// its state: a request that is still running, the review screen, unsent text.
export default function App() {
  const [page, setPage] = useState("console"); // "console" | "permissions" | "privacy"
  const [wallet, setWallet] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeId, setActiveId] = useState(null);

  // Load wallet info and the session list once, when the page opens.
  useEffect(() => {
    getWallet().then(setWallet);
    getSessions().then((list) => {
      setSessions(list);
      // Chats are kept across backend restarts: open the most recent one.
      if (list.length > 0) setActiveId(list[list.length - 1].id);
    });
  }, []);

  async function handleNewSession() {
    const session = await createSession();
    setSessions([...sessions, session]);
    setActiveId(session.id);
    setPage("console");
  }

  // Throws if the backend refuses (the sidebar shows why). After deleting the open chat, the
  // most recent remaining one opens; if none is left, a new empty one is made.
  async function handleDeleteSession(id) {
    await deleteSession(id);
    let remaining = sessions.filter((s) => s.id !== id);
    if (remaining.length === 0) remaining = [await createSession()];
    setSessions(remaining);
    if (id === activeId) setActiveId(remaining[remaining.length - 1].id);
  }

  return (
    <div className="flex h-screen flex-col">
      <TopBar wallet={wallet} page={page} onNavigate={setPage} />

      <div className="flex min-h-0 flex-1">
        <div className={page === "console" ? "contents" : "hidden"}>
            <Sidebar
              sessions={sessions}
              activeId={activeId}
              onSelect={setActiveId}
              onNew={handleNewSession}
              onDelete={handleDeleteSession}
            />
            {activeId && (
              <Console
                key={activeId}
                sessionId={activeId}
                sessionTitle={sessions.find((s) => s.id === activeId)?.title}
                onNewSession={handleNewSession}
                onNavigate={setPage}
                onWalletChanged={() => getWallet().then(setWallet)}
              />
            )}
        </div>

        {/* These two re-mount on every visit, so they always show fresh policy / audit data. */}
        {page === "permissions" && <Permissions wallet={wallet} />}
        {page === "privacy" && <Privacy />}
      </div>

      <StatusBar wallet={wallet} />
    </div>
  );
}
