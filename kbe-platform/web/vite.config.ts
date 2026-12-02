import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// Dev: `npm run dev` proxies API/WebSocket to the platform on :8080 (kbe-local uses its configured port).
// Prod: `npm run build` -> dist/, served by the platform (KBE_WEB_DIST; kbe-local finds web/dist itself).
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8080",
      "/ws": { target: "ws://127.0.0.1:8080", ws: true },
    },
  },
  build: { chunkSizeWarningLimit: 4000 },
});
