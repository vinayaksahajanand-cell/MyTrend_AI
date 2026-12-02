import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { devAuth } from "./devauth.ts";

// The dev sign-in service exists ONLY while `vite` serves (npm run dev); it is not part of the production build (apply: "serve").
export default defineConfig({ plugins: [react(), devAuth()] });
