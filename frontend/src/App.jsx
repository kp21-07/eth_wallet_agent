import { useEffect, useState } from "react";
import { getWallet, getSessions, createSession } from "./api.js";
import TopBar from "./components/TopBar.jsx";
import Sidebar from "./components/Sidebar.jsx";
import Console from "./components/Console.jsx";
import StatusBar from "./components/StatusBar.jsx";

// Page layout:
//
//   ┌──────────── TopBar ─────────────┐
//   │ Sidebar │       Console         │
//   └────────── StatusBar ────────────┘
export default function App() {
  const [wallet, setWallet] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeId, setActiveId] = useState(null);

  // Load wallet info and the session list once, when the page opens.
  useEffect(() => {
    getWallet().then(setWallet);
    getSessions().then((list) => {
      setSessions(list);
      if (list.length > 0) setActiveId(list[0].id);
    });
  }, []);

  async function handleNewSession() {
    const session = await createSession();
    setSessions([...sessions, session]);
    setActiveId(session.id);
  }

  return (
    <div className="flex h-screen flex-col">
      <TopBar wallet={wallet} />

      <div className="flex min-h-0 flex-1">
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
          />
        )}
      </div>

      <StatusBar wallet={wallet} />
    </div>
  );
}
