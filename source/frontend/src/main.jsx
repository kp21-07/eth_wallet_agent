// =====================================================================
//  main.jsx  —  entry point: loads the font and styles, mounts <App />
// =====================================================================

import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App.jsx";
// The UI font, bundled with the app and served from this machine (no request to Google Fonts).
// Latin only, in the three weights the UI uses.
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-600.css";
import "@fontsource/jetbrains-mono/latin-700.css";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
