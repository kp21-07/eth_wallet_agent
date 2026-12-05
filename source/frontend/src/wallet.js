// =====================================================================
//  wallet.js  —  talks to MetaMask (the browser extension) directly
// =====================================================================
//
//  MetaMask shows its own confirmation popup, signs with the user's key,
//  and (for transactions) broadcasts. The private key never leaves
//  MetaMask: not to this page, not to the backend, not to the model.
//
//  What we ask MetaMask to do:
//    sendWithMetaMask(tx)        -> sign + send a transaction (review & sign)
//    signMessage(text, address)  -> sign a text message (policy, limits, account proof, judge model)
//    switchNetwork(chainId, url) -> move to the app's network (settings → network)
//    currentAccount()            -> the selected account ("add an account")
//
//  In mock mode (VITE_USE_MOCK=true, see api.js) no MetaMask is needed: we return
//  fake hashes / signatures so the screens can be demoed.
// =====================================================================

import { USE_MOCK } from "./api.js";

function short(address) {
  return address.slice(0, 6) + "…" + address.slice(-4);
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// Returns MetaMask's selected account, and checks it is `expectedAddress`.
// Opens MetaMask's "connect" popup the first time.
async function getAccount(expectedAddress) {
  const ethereum = window.ethereum;
  if (!ethereum) {
    throw new Error("MetaMask not found. Install the extension and reload the page.");
  }

  const accounts = await ethereum.request({ method: "eth_requestAccounts" });
  const account = accounts[0];
  if (account.toLowerCase() !== expectedAddress.toLowerCase()) {
    throw new Error(
      "MetaMask is on account " + short(account) + ", but this is for " +
        short(expectedAddress) + ". Switch account in MetaMask."
    );
  }
  return account;
}

// The account MetaMask is on right now (asks to connect the first time). Fills in
// "add an account" with one click.
export async function currentAccount() {
  if (USE_MOCK) return "0x9b2E4c1a77d0e3f5b6a8c9d0e1f2a3b4c5d6c41D";
  if (!window.ethereum) throw new Error("MetaMask not found. Install the extension and reload the page.");
  const accounts = await window.ethereum.request({ method: "eth_requestAccounts" });
  return accounts[0];
}

// Turns MetaMask's "user pressed reject" error into a readable message.
function readableError(error) {
  if (error.code === 4001) return new Error("You rejected the request in MetaMask.");
  return new Error("MetaMask error: " + (error.message || error));
}

// Asks MetaMask to move to the app's network after it changed in the settings (MetaMask asks the
// user to approve). Sepolia is built into MetaMask; the local Anvil chain is added the first time,
// with the node the backend uses (`localUrl`, e.g. http://127.0.0.1:8545).
export async function switchNetwork(chainId, localUrl) {
  if (USE_MOCK) return;
  if (!window.ethereum) throw new Error("MetaMask not found. Install the extension and reload the page.");
  const hex = "0x" + Number(chainId).toString(16);
  try {
    await window.ethereum.request({ method: "wallet_switchEthereumChain", params: [{ chainId: hex }] });
  } catch (error) {
    // 4902 = MetaMask doesn't know this chain yet: only the local one is ever added from here.
    if (error.code !== 4902 || Number(chainId) !== 31337) throw readableError(error);
    try {
      await window.ethereum.request({
        method: "wallet_addEthereumChain",
        params: [{ chainId: hex, chainName: "Anvil (local)", rpcUrls: [localUrl],
                   nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 } }],
      });
    } catch (e) {
      throw readableError(e);
    }
  }
}

// ---------------------------------------------------------------------
// Sends the exact transaction `tx` (from the backend) to MetaMask.
// Returns the transaction hash, or throws an Error with a readable message.
// ---------------------------------------------------------------------
export async function sendWithMetaMask(tx) {
  if (USE_MOCK) {
    await wait(900);
    return fakeHex(64);
  }

  // 1. Right account?
  await getAccount(tx.from);

  // 2. Right chain?
  const chainHex = await window.ethereum.request({ method: "eth_chainId" });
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
    return await window.ethereum.request({ method: "eth_sendTransaction", params: [params] });
  } catch (error) {
    throw readableError(error);
  }
}

// ---------------------------------------------------------------------
// Asks MetaMask to sign a plain text message (EIP-191 "personal_sign").
// This does NOT send anything to the chain and costs no gas.
// The backend recovers the signer to check it is one of the user's accounts.
// Returns the signature ("0x" + 130 hex chars).
// ---------------------------------------------------------------------
export async function signMessage(message, expectedAddress) {
  if (USE_MOCK) {
    await wait(700);
    return fakeHex(130);
  }

  const account = await getAccount(expectedAddress);

  // personal_sign wants the message as hex-encoded UTF-8 bytes.
  const bytes = new TextEncoder().encode(message);
  const hexMessage = "0x" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

  try {
    return await window.ethereum.request({ method: "personal_sign", params: [hexMessage, account] });
  } catch (error) {
    throw readableError(error);
  }
}

function fakeHex(length) {
  let hex = "0x";
  for (let i = 0; i < length; i++) hex += "0123456789abcdef"[Math.floor(Math.random() * 16)];
  return hex;
}
