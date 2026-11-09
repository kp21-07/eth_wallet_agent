// Bottom strip: reminds the user where the model and signer run.

export default function StatusBar({ wallet }) {
  const model = wallet ? wallet.model : "…";
  const signer = wallet ? wallet.signer : "…";

  return (
    <footer className="flex gap-5 border-t border-line px-5 py-2 text-xs text-muted">
      <span>model: {model}</span>
      <span>signer: {signer}</span>
      <span>keys never shared</span>
    </footer>
  );
}
