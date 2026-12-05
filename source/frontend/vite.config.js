// =====================================================================
//  vite.config.js  —  Vite build and dev server (React, Tailwind, /api proxy)
// =====================================================================

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Dev server only: /api/... is forwarded to the FastAPI backend on port 8000.
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
