import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { devAuth } from "./devauth.ts";
import { devAdmin } from "./devadmin.ts";
import { devCatalogue } from "./devcatalogue.ts";
import { devMedia } from "./devmedia.ts";
import { devPodPreview } from "./devpodpreview.ts";
import { devTunnel } from "./devtunnel.ts";

// The dev sign-in service and the read-only candidate-catalogue preview exist ONLY while `vite` serves (npm run dev); neither is part of the production build (apply: "serve").
// devTunnel guards the dev server when it is shared through a tunnel (see devtunnel.ts): remote traffic never reaches the admin and needs the access code.
// `server.proxy` sends /v1 to the local API so a single tunnel carries the page AND the API (same origin); allowedHosts lets the tunnel's host name through.
export default defineConfig({
  plugins: [devTunnel(), react(), devAuth(), devCatalogue(), devAdmin(), devPodPreview(), devMedia()],
  server: {
    allowedHosts: [".ngrok-free.dev", ".ngrok-free.app", ".ngrok.app", ".ngrok.io", ".trycloudflare.com"],
    proxy: { "/v1": { target: "http://127.0.0.1:8787", changeOrigin: false } },
  },
});
