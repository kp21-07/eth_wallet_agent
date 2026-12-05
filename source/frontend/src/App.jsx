// =====================================================================
//  App.jsx  —  page layout: top bar, sidebar, the open page, status bar
// =====================================================================
//
//    ┌───────── TopBar (console | settings | privacy) ─────────┐
//    │ Sidebar │  Console    or  Settings    or  Privacy        │
//    └──────────────────────── StatusBar ───────────────────────┘
//
//  `page` decides which one is shown. No router needed for three pages.
//  The console stays mounted (only hidden) while another page is open, so switching tabs keeps
//  its state: a request that is still running, the review screen, unsent text.
//  First run: until the user finishes (or skips) setup, the app opens on Settings.
//  Before all that, a loading screen (Startup.jsx) waits for the backend and the local models.
// =====================================================================

import { useCallback, useEffect, useState } from "react";
import { getWallet, getSessions, createSession, deleteSession, renameSession, getAccounts, getProgress } from "./api.js";
import TopBar from "./components/TopBar.jsx";
import Sidebar from "./components/Sidebar.jsx";
import Console from "./components/Console.jsx";
import Settings from "./components/Settings.jsx";
import Privacy from "./components/Privacy.jsx";
import StatusBar from "./components/StatusBar.jsx";
import Startup from "./components/Startup.jsx";

export default function App() {
  const [page, setPage] = useState("console"); // "console" | "settings" | "privacy"
  const [firstRun, setFirstRun] = useState(false);
  const [wallet, setWallet] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [started, setStarted] = useState(false); // backend up and models loaded (or "continue anyway")
  const [busy, setBusy] = useState({}); // chat id -> true while it works on a request (sidebar dot)

  // A chat is marked busy when it sends a request, and unmarked once its progress says the
  // request is over. Checked here (not in the chat) so it also clears after switching chats.
  const markBusy = useCallback((id) => setBusy((old) => ({ ...old, [id]: true })), []);
  useEffect(() => {
    const ids = Object.keys(busy);
    if (ids.length === 0) return;
    const timer = setInterval(() => {
      for (const id of ids) {
        getProgress(id)
          .catch(() => null)
          .then((run) => {
            if (run && run.kind === "request" && run.state === "running") return;
            setBusy((old) => {
              const rest = { ...old };
              delete rest[id];
              return rest;
            });
          });
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [busy]);
  const handleStarted = useCallback(() => setStarted(true), []);

  // Load wallet info and the session list once, when the backend is ready.
  useEffect(() => {
    if (!started) return;
    getWallet().then(setWallet);
    getAccounts().then((mine) => {
      if (!mine.setup_done) {
        setFirstRun(true);
        setPage("settings");
      }
    });
    getSessions().then((list) => {
      setSessions(list);
      // Chats are kept across backend restarts: open the most recent one.
      if (list.length > 0) setActiveId(list[list.length - 1].id);
    });
  }, [started]);

  async function handleNewSession() {
    const session = await createSession();
    setSessions(await getSessions()); // also picks up names given to chats after their first message
    setActiveId(session.id);
    setPage("console");
  }

  // Errors (an empty name, "looks like a key", ...) are shown by the sidebar, which stays in edit mode.
  async function handleRenameSession(id, title) {
    const renamed = await renameSession(id, title);
    setSessions((list) => list.map((s) => (s.id === id ? { ...s, title: renamed.title } : s)));
  }

  // Errors (e.g. "a payment from this chat is waiting for your wallet") are shown by the sidebar.
  async function handleDeleteSession(id) {
    await deleteSession(id);
    const remaining = sessions.filter((s) => s.id !== id);
    setSessions(remaining);
    if (id !== activeId) return;
    if (remaining.length > 0) {
      setActiveId(remaining[remaining.length - 1].id); // the newest chat left
    } else {
      const session = await createSession(); // never leave the app without a chat
      setSessions([session]);
      setActiveId(session.id);
    }
  }

  if (!started) return <Startup onReady={handleStarted} />;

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
              onRename={handleRenameSession}
              busy={busy}
            />
            {activeId && (
              <Console
                key={activeId}
                sessionId={activeId}
                sessionTitle={sessions.find((s) => s.id === activeId)?.title}
                onNewSession={handleNewSession}
                onNavigate={setPage}
                onWalletChanged={() => getWallet().then(setWallet)}
                onBusy={markBusy}
              />
            )}
        </div>

        {/* These two re-mount on every visit, so they always show fresh policy / audit data. */}
        {page === "settings" && (
          <Settings
            firstRun={firstRun}
            onDone={() => {
              setFirstRun(false);
              setPage("console");
            }}
            onWalletChanged={() => getWallet().then(setWallet)}
          />
        )}
        {page === "privacy" && <Privacy />}
      </div>

      <StatusBar wallet={wallet} />
    </div>
  );
}
