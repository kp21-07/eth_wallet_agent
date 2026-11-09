// Top bar: logo, network, short wallet address, balance, settings button.

// "0x71C4f0...809A3e" -> "0x71C4…9A3e"
function shortAddress(address) {
  if (!address) return "";
  return address.slice(0, 6) + "…" + address.slice(-4);
}

export default function TopBar({ wallet }) {
  return (
    <header className="flex items-center justify-between border-b border-line px-5 py-3">
      <div className="flex items-center gap-4">
        <span className="font-bold text-green">▌efw</span>

        {wallet ? (
          <span className="text-muted">
            <span className="text-green">●</span> {wallet.network} · {shortAddress(wallet.address)} ·{" "}
            {wallet.balance} ETH
          </span>
        ) : (
          <span className="text-muted">connecting…</span>
        )}
      </div>

      <button className="rounded border border-line px-3 py-1.5 text-muted hover:text-text">
        settings
      </button>
    </header>
  );
}
