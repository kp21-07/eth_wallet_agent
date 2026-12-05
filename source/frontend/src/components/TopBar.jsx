// =====================================================================
//  TopBar.jsx  —  top bar: logo, page tabs, network, address, balances
// =====================================================================
//
//  Three parts:
//    left: logo + page tabs   ·   centre: network, address, balances   ·   right: empty
//  Click the address to switch between short ("0x71C4…9A3e") and full.
// =====================================================================

import Logo from "./Logo.jsx";
import { useState } from "react";
import { Dot } from "./Icons.jsx";

// "0x71C4f0...809A3e" -> "0x71C4…9A3e"
function shortAddress(address) {
  if (!address) return "";
  return address.slice(0, 6) + "…" + address.slice(-4);
}

const PAGES = [
  { id: "console", label: "console" },
  { id: "settings", label: "settings" },
  { id: "privacy", label: "privacy" },
];


export default function TopBar({ wallet, page, onNavigate }) {
  const [showFull, setShowFull] = useState(false);

  return (
    <header className="grid grid-cols-1 items-center gap-3 border-b border-line px-5 py-3 md:grid-cols-[1fr_auto_1fr]">
      {/* Left: logo + tabs */}
      <div className="flex items-center gap-5">
        <Logo />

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

      {/* Centre: wallet */}
      {wallet ? (
        <div className="flex min-w-0 flex-wrap items-center justify-center gap-x-3 gap-y-1">
          <span className="flex items-center gap-2 text-muted">
            <Dot /> {wallet.network}
          </span>

          <button
            onClick={() => setShowFull(!showFull)}
            title={showFull ? "show short address" : "show full address"}
            className="rounded px-2 py-0.5 text-muted hover:bg-panel hover:text-text"
          >
            {/* select-all: one click selects the whole address, easy to copy */}
            <span className={showFull ? "select-all break-all" : ""}>
              {showFull ? wallet.address : shortAddress(wallet.address)}
            </span>
          </button>

          {/* ETH, then every listed token (USDC, DAI…), side by side, 0 included */}
          {[["ETH", wallet.balance], ...Object.entries(wallet.token_balances || {})].map(([symbol, amount]) => (
            <span key={symbol} className="rounded bg-panel px-2 py-0.5">
              <span className="font-semibold text-text">{amount}</span> <span className="text-muted">{symbol}</span>
            </span>
          ))}
        </div>
      ) : (
        <div className="flex items-center justify-center gap-2 text-muted">
          <Dot className="bg-muted" /> connecting…
        </div>
      )}

      {/* Right: empty, keeps the wallet part centred */}
      <div className="hidden md:block" />
    </header>
  );
}
