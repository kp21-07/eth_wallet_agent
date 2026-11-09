// =====================================================================
//  wallet.js  —  talks to MetaMask (the browser extension) directly.
// =====================================================================
//
//  MetaMask shows its own confirmation popup, signs with the user's key,
//  and broadcasts the transaction. The private key never leaves MetaMask:
//  not to this page, not to the backend, not to the model.
//
//  While USE_MOCK is true (see api.js), no MetaMask is needed: we return
//  a fake transaction hash so the screen can be demoed.
// =====================================================================

import { USE_MOCK } from "./api.js";

function short(address) {
  return address.slice(0, 6) + "…" + address.slice(-4);
}

// Sends the exact transaction `tx` (from the backend) to MetaMask.
// Returns the transaction hash, or throws an Error with a readable message.
export async function sendWithMetaMask(tx) {
  if (USE_MOCK) {
    await new Promise((resolve) => setTimeout(resolve, 900));
    return fakeHash();
  }

  const ethereum = window.ethereum;
  if (!ethereum) {
    throw new Error("MetaMask not found. Install the extension and reload the page.");
  }

  // 1. Ask MetaMask which account is selected (opens a connect popup the first time).
  const accounts = await ethereum.request({ method: "eth_requestAccounts" });
  const account = accounts[0];
  if (account.toLowerCase() !== tx.from.toLowerCase()) {
    throw new Error(
      "MetaMask is on account " + short(account) + ", but this approval is for " +
        short(tx.from) + ". Switch account in MetaMask."
    );
  }

  // 2. Make sure MetaMask is on the same chain the approval was made for.
  const chainHex = await ethereum.request({ method: "eth_chainId" });
  if (parseInt(chainHex, 16) !== Number(tx.chainId)) {
    throw new Error(
      "MetaMask is on chain " + parseInt(chainHex, 16) + ", but this approval is for chain " +
        tx.chainId + ". Switch network in MetaMask."
    );
  }

  // 3. Send exactly the fields the backend gave us (nothing added, nothing changed).
  const params = {
    from: tx.from,
    to: tx.to,
    value: tx.value,
    gas: tx.gas,
    maxFeePerGas: tx.maxFeePerGas,
    maxPriorityFeePerGas: tx.maxPriorityFeePerGas,
    data: tx.data,
  };

  try {
    return await ethereum.request({ method: "eth_sendTransaction", params: [params] });
  } catch (error) {
    if (error.code === 4001) throw new Error("You rejected the transaction in MetaMask.");
    throw new Error("MetaMask error: " + (error.message || error));
  }
}

function fakeHash() {
  let hex = "0x";
  for (let i = 0; i < 64; i++) hex += "0123456789abcdef"[Math.floor(Math.random() * 16)];
  return hex;
}
