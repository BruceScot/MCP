import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: `npm run dev` proxies the API/WebSocket to the platform server on :8080.
// Prod: `npm run build` -> dist/, served by the platform (KBE_WEB_DIST) or IIS/Caddy.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8080",
      "/ws": { target: "ws://127.0.0.1:8080", ws: true },
    },
  },
  build: { chunkSizeWarningLimit: 4000 },
});
