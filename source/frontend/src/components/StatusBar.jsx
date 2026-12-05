// =====================================================================
//  StatusBar.jsx  —  bottom strip: where the models run and who signs
// =====================================================================
//
//    ● local models   assistant gemma4:e4b · safety check gemma4:e4b  │  signer MetaMask    🔒 keys stay in MetaMask
//
//  The dot is green when Ollama runs on this machine, amber when OLLAMA_URL points elsewhere
//  (then the models do see your redacted requests on that machine). Wraps cleanly on narrow screens.
// =====================================================================

import { Dot, LockIcon } from "./Icons.jsx";

function Item({ label, children }) {
  return (
    <span className="whitespace-nowrap">
      <span className="text-muted">{label}</span> <span className="text-text/80">{children}</span>
    </span>
  );
}

export default function StatusBar({ wallet }) {
  const local = wallet ? wallet.models_local !== false : true;
  const assistant = wallet?.agent_model || "…";
  const judge = wallet?.judge_model || "…";

  return (
    <footer className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line bg-panel/40 px-5 py-2 text-xs">
      <span className={"flex items-center gap-2 whitespace-nowrap " + (local ? "text-green" : "text-amber")}>
        <Dot className={local ? "bg-green" : "bg-amber"} />
        {local ? "local models" : "models on another machine"}
      </span>

      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Item label="assistant">{assistant}</Item>
        <span className="text-line">·</span>
        <Item label="safety check">{judge}</Item>
      </span>

      <span className="hidden h-3 w-px bg-line sm:block" />

      <Item label="signer">{wallet?.signer === "metamask" ? "MetaMask" : wallet?.signer || "…"}</Item>

      <span className="flex items-center gap-1.5 whitespace-nowrap text-muted sm:ml-auto">
        <LockIcon className="text-green" /> keys stay in MetaMask
      </span>
    </footer>
  );
}
