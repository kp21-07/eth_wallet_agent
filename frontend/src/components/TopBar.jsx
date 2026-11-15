import { Dot, LogoBar } from "./Icons.jsx";

// Top bar: logo, page tabs, network, short wallet address, balance.

// "0x71C4f0...809A3e" -> "0x71C4…9A3e"
function shortAddress(address) {
  if (!address) return "";
  return address.slice(0, 6) + "…" + address.slice(-4);
}

const PAGES = [
  { id: "console", label: "console" },
  { id: "permissions", label: "permissions" },
  { id: "privacy", label: "privacy" },
];

export default function TopBar({ wallet, page, onNavigate }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3">
      <div className="flex items-center gap-5">
        <span className="flex items-center gap-2 font-bold text-green">
          <LogoBar /> efw
        </span>

        {/* Page tabs */}
        <nav className="flex gap-1">
          {PAGES.map((p) => (
            <button
              key={p.id}
              onClick={() => onNavigate(p.id)}
              className={
                "rounded px-3 py-1 " +
                (page === p.id ? "bg-panel text-text" : "text-muted hover:text-text")
              }
            >
              {p.label}
            </button>
          ))}
        </nav>
      </div>

      {wallet ? (
        <span className="flex items-center gap-2 text-muted">
          <Dot /> {wallet.network} · {shortAddress(wallet.address)} · {wallet.balance} ETH
        </span>
      ) : (
        <span className="flex items-center gap-2 text-muted">
          <Dot className="bg-muted" /> connecting…
        </span>
      )}
    </header>
  );
}
