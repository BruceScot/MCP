import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { fileURLToPath } from "node:url";
import { dependencies } from "./package.json";

const folder = (p: string) => fileURLToPath(new URL(p, import.meta.url));

// Dev: `npm run dev` proxies API/WebSocket to the platform on :8080 (kbe-local uses its configured port).
// Prod: `npm run build` -> dist/, served by the platform (KBE_WEB_DIST; kbe-local finds web/dist itself).
export default defineConfig({
  plugins: [vue()],
  // The pages of pipeline/web and the common parts in shared/web are built into this one site. They have no
  // node_modules of their own: dedupe makes every package come from this folder.
  resolve: {
    alias: { "@pipeline": folder("../../pipeline/web"), "@shared": folder("../../shared/web") },
    dedupe: Object.keys(dependencies),
  },
  server: {
    port: 5173,
    fs: { allow: ["../.."] },
    proxy: {
      "/api": "http://127.0.0.1:8080",
      "/ws": { target: "ws://127.0.0.1:8080", ws: true },
    },
  },
  build: { chunkSizeWarningLimit: 4000 },
});
