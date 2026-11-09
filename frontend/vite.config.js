import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Any request to /api/... is forwarded to the Python backend.
    // BACKEND: run FastAPI on port 8000 (the uvicorn default), or change it here.
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
