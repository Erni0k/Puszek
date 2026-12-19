import { readFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The bot's panel server. Run the bot with panel.enabled: true, see docs/modules/panel.md.
const BOT = "http://localhost:8080";

// Discord sends the login back to an https address, so the dev server can use a local
// certificate: PANEL_DEV_CERT and PANEL_DEV_KEY are paths to its PEM files.
const cert = process.env.PANEL_DEV_CERT;
const key = process.env.PANEL_DEV_KEY;

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    ...(cert && key ? { https: { cert: readFileSync(cert), key: readFileSync(key) } } : {}),
    proxy: {
      "/api": BOT,
      "/auth": BOT,
    },
  },
  build: {
    // The CSP allows no data: URLs, so every asset stays a separate file.
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
});
