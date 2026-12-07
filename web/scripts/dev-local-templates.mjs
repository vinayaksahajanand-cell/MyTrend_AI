// Starts the localhost API (the same `next dev` as `npm run dev`) with the LOCAL TEMPLATE OVERLAY: the six mock templates PLUS every eligible private real template.   npm run dev:local-templates [-- --port 8787] [--variants] [--check]
// `npm run dev` is unchanged and stays mock-only. Why two modes: docs/LOCAL_TEMPLATES.md. The overlay is regenerated on every start (scripts/local_templates_overlay.py: read-only on its sources, writes only out/local_templates/),
// the API is pointed at it with TEMPLATE_REGISTRY_PATH / CATALOG_PATH (a value you already set in your shell wins), and the usual web/.env.local supplies everything else.
// ONE API at a time: it refuses to start when something already answers on the port or when its own pid file names a live process, and says what to stop. It runs in the FOREGROUND (Ctrl+C stops it): no background process is left behind.
// --check  does everything except starting the server (generates the overlay, validates it, reports the port) and exits 0/1: for tests and for "will this start?".   --variants also includes the enhancer variants.
// Localhost development only: the plain dev API only SIMULATES jobs (the sample clip); real rendering needs the Pod-mode stack. Refused when NODE_ENV=production.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const webDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repo = path.resolve(webDir, "..");
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(n);
const pi = argv.indexOf("--port");
const port = pi >= 0 ? argv[pi + 1] : process.env.PORT || "8787";
const outDir = process.env.LOCAL_TEMPLATES_OUT || path.join(repo, "out", "local_templates");
const pidFile = path.join(outDir, "api.pid");
const fail = (m, code = 2) => { console.error(m); process.exit(code); };

if (process.env.NODE_ENV === "production") fail("refused: the local template overlay is for development only (NODE_ENV=production).");
if (!/^\d{2,5}$/.test(port)) fail("--port must be a number");

// ---- 1. the overlay (regenerated every time: cheap, and never stale)
const pythons = [["py", ["-3.12"]], ["py", ["-3"]], ["python3", []], ["python", []]];
const python = pythons.find(([c, pre]) => { const r = spawnSync(c, [...pre, "-c", "import sys;assert sys.version_info>=(3,9)"], { stdio: "ignore" }); return r.status === 0; });
if (!python) fail("Python 3.9+ was not found (tried py, python3, python): it is needed once to build the overlay (scripts/local_templates_overlay.py).");
const gen = spawnSync(python[0], [...python[1], "-I", path.join(repo, "scripts", "local_templates_overlay.py"), "--out", outDir, ...(flag("--variants") ? ["--variants"] : []), ...(flag("--admin") ? ["--admin"] : [])], { encoding: "utf8" });
if (gen.status !== 0) fail("could not build the template overlay:\n" + (gen.stdout || "") + (gen.stderr || ""), 1);
const registryPath = path.join(outDir, "api_registry.json"), catalogPath = path.join(outDir, "api_catalog.json");
let ids;
try {
  const reg = JSON.parse(readFileSync(registryPath, "utf8")), cat = JSON.parse(readFileSync(catalogPath, "utf8"));
  ids = reg.templates.map((t) => t.id);
  const missing = ids.filter((i) => !cat.templates[i]);
  if (!ids.length || missing.length) throw new Error("registry and catalog disagree: " + missing.join(", "));
} catch (e) { fail("the generated overlay is not usable: " + e.message, 1); }
const fwd = (p) => p.replace(/\\/g, "/");
const env = { ...process.env };
env.TEMPLATE_REGISTRY_PATH ||= fwd(registryPath);           // a value already set in the shell wins (the same rule as every other setting)
env.CATALOG_PATH ||= fwd(catalogPath);
env.PUBLIC_BASE_URL = process.env.PUBLIC_BASE_URL || `http://localhost:${port}`;       // signed video links must point at THIS server

// ---- 2. one API at a time
const answers = (p, host) => new Promise((res) => { const c = net.connect({ port: Number(p), host, timeout: 800 }); c.once("connect", () => { c.destroy(); res(true); }); c.once("timeout", () => { c.destroy(); res(false); }); c.once("error", () => res(false)); });
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === "EPERM"; } };
function owner() {
  if (process.platform === "win32") { const r = spawnSync("netstat", ["-ano"], { encoding: "utf8" }); const m = new RegExp(`:${port}\\s+\\S+\\s+LISTENING\\s+(\\d+)`).exec(r.stdout || ""); return m ? m[1] : null; }
  const r = spawnSync("lsof", ["-ti", `tcp:${port}`, "-sTCP:LISTEN"], { encoding: "utf8" }); return (r.stdout || "").trim().split("\n")[0] || null;
}
const busy = (await answers(port, "127.0.0.1")) || (await answers(port, "::1"));
let stale = null;
if (existsSync(pidFile)) { const old = Number(readFileSync(pidFile, "utf8")); if (old && alive(old) && old !== process.pid) stale = old; else rmSync(pidFile, { force: true }); }
const summary = `${ids.length} template(s): ${ids.join(", ")}`;
if (flag("--check")) {
  console.log(`overlay OK: ${summary}\nTEMPLATE_REGISTRY_PATH=${env.TEMPLATE_REGISTRY_PATH}\nCATALOG_PATH=${env.CATALOG_PATH}\nport ${port}: ${busy ? `IN USE${owner() ? " by PID " + owner() : ""} (the server would refuse to start)` : "free"}${stale ? `; pid file names a live process (${stale})` : ""}`);
  process.exit(busy || stale ? 1 : 0);
}
if (busy || stale) {
  const pid = owner();
  fail(`Port ${port} is already in use${pid ? ` (PID ${pid})` : ""}${stale ? `; ${path.relative(repo, pidFile)} names a running API (PID ${stale})` : ""}. Only ONE localhost API may run.\n`
    + `Stop it first (Ctrl+C in its terminal, or ${process.platform === "win32" ? `taskkill /PID ${pid ?? "<pid>"} /T /F` : `kill ${pid ?? "<pid>"}`}), then start this command again. Nothing was started.`);
}

// ---- 3. start (foreground)
mkdirSync(outDir, { recursive: true });
console.log(`[local-templates] ${summary}\n[local-templates] mode: LOCAL TEMPLATES (mock + private real templates). Jobs are SIMULATED here (the sample clip, no face swap). Mock-only mode: npm run dev. Real rendering: the Pod-mode stack (docs/REAL_SOLO_READINESS.md).`);
const child = spawn(process.execPath, [path.join(webDir, "node_modules", "next", "dist", "bin", "next"), "dev", "-p", port], { cwd: webDir, env, stdio: "inherit" });
writeFileSync(pidFile, String(child.pid));
const cleanup = () => rmSync(pidFile, { force: true });
child.on("exit", (code) => { cleanup(); process.exit(code ?? 0); });
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
