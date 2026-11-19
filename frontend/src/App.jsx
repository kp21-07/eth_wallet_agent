import { useEffect, useState } from "react";
import { getWallet, getSessions, createSession } from "./api.js";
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
export default function App() {
  const [page, setPage] = useState("console"); // "console" | "permissions" | "privacy"
  const [wallet, setWallet] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeId, setActiveId] = useState(null);

  // Load wallet info and the session list once, when the page opens.
  useEffect(() => {
    getWallet().then(setWallet);
    // Re-read the balance after a transaction completes (ReviewSign fires this event).
    const refresh = () => getWallet().then(setWallet).catch(() => {});
    window.addEventListener("efw:wallet-changed", refresh);
    getSessions().then((list) => {
      setSessions(list);
      if (list.length > 0) setActiveId(list[0].id);
    });
    return () => window.removeEventListener("efw:wallet-changed", refresh);
  }, []);

  async function handleNewSession() {
    const session = await createSession();
    setSessions([...sessions, session]);
    setActiveId(session.id);
    setPage("console");
  }

  return (
    <div className="flex h-screen flex-col">
      <TopBar wallet={wallet} page={page} onNavigate={setPage} />

      <div className="flex min-h-0 flex-1">
        {page === "console" && (
          <>
            <Sidebar
              sessions={sessions}
              activeId={activeId}
              onSelect={setActiveId}
              onNew={handleNewSession}
            />
            {activeId && (
              <Console
                key={activeId}
                sessionId={activeId}
                sessionTitle={sessions.find((s) => s.id === activeId)?.title}
                onNewSession={handleNewSession}
                onNavigate={setPage}
              />
            )}
          </>
        )}

        {page === "permissions" && <Permissions wallet={wallet} />}
        {page === "privacy" && <Privacy />}
      </div>

      <StatusBar wallet={wallet} />
    </div>
  );
}
