// =====================================================================
//  commands.js  —  the slash commands typed in the chat box (they start with "/")
// =====================================================================
//
//  Handled in the frontend (runCommand in Console.jsx) with the usual api.js calls.
//
//  To add one: add it here, then add a "case" for it in runCommand.
// =====================================================================

export const COMMANDS = [
  { name: "/help", description: "list commands" },
  { name: "/balance", description: "show wallet balance" },
  { name: "/address", description: "show your full wallet address" },
  { name: "/cancel", description: "cancel all open proposals in this session" },
  { name: "/settings", description: "open settings: your accounts, limits, address book" },
  { name: "/privacy", description: "open who-can-see-what + audit log" },
  { name: "/new", description: "start a new session" },
  { name: "/clear", description: "clear the screen (history is kept)" },
];
