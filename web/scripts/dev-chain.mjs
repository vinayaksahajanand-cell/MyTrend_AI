// Starts the development API wired to the LOCAL worker (see docs/LOCAL_WORKER_INTEGRATION.md): loads ../out/local_chain/api.env (written by scripts/local_chain_setup.py; no secrets: shared SQLite file,
// shared storage folder, loopback notifier) into the environment and runs `next dev`. Variables already set in the environment win; web/.env.local still supplies the auth secret and the rest.
// usage: npm run dev:chain [-- --port 8788] [--env ../out/pod_session/api.pod.env]        (default port 8787, the one the frontend expects; default env file: the stand-in chain's api.env)
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ei = process.argv.indexOf("--env");
const envFile = ei > 0 ? path.resolve(process.cwd(), process.argv[ei + 1] ?? "") : path.resolve(webDir, "..", "out", "local_chain", "api.env");
if (!existsSync(envFile)) { console.error(`${path.relative(path.resolve(webDir, ".."), envFile)} is missing: run py -3.12 scripts/local_chain_setup.py (stand-in) or scripts/pod_templates_prepare.py (real templates) first.`); process.exit(2); }
const extra = {};
for (const line of readFileSync(envFile, "utf8").split(/\r?\n/)) {
  const t = line.trim();
  if (!t || t.startsWith("#") || !t.includes("=")) continue;
  const i = t.indexOf("=");
  extra[t.slice(0, i).trim()] = t.slice(i + 1).trim().replace(/^["']|["']$/g, "");
}
const pi = process.argv.indexOf("--port");
const port = pi > 0 ? process.argv[pi + 1] : "8787";
if (!/^\d{2,5}$/.test(port)) { console.error("--port must be a number"); process.exit(2); }
const env = { ...extra, ...process.env };            // the real environment wins
env.PUBLIC_BASE_URL = env.PUBLIC_BASE_URL_CHAIN || `http://localhost:${port}`;           // signed video links must point at THIS server
console.log(`API on :${port}  store=${env.API_STORE}  notifier=${env.WORKER_NOTIFIER} -> ${env.WORKER_NOTIFY_URL}`);
const child = spawn(process.execPath, [path.join(webDir, "node_modules", "next", "dist", "bin", "next"), "dev", "-p", port], { cwd: webDir, env, stdio: "inherit" });
child.on("exit", (code) => process.exit(code ?? 0));
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
