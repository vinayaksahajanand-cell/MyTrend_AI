import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { devAuth } from "./devauth.ts";
import { devAdmin } from "./devadmin.ts";
import { devCatalogue } from "./devcatalogue.ts";
import { devMedia } from "./devmedia.ts";

// The dev sign-in service and the read-only candidate-catalogue preview exist ONLY while `vite` serves (npm run dev); neither is part of the production build (apply: "serve").
export default defineConfig({ plugins: [react(), devAuth(), devCatalogue(), devAdmin(), devMedia()] });
