// Runs the sample page (docs/API_HANDOFF/examples/browser) in a REAL headless browser (Edge or Chrome) against a running API and prints every check. REAL time (DevTools protocol), no virtual clock.
// usage: npm run browser:check        needs: the API running (npm run dev or npm run mock), web/.env.local (for the token), Edge or Chrome installed, Node 22+ (global WebSocket).
// Proves what unit tests cannot: CORS from another origin (incl. the preflight with an Authorization header), XHR upload progress, <video> playback of the signed link, Blob download.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const api = process.env.API_BASE_URL || "http://localhost:8787";
const pagePort = Number(process.env.PAGE_PORT || 3000), debugPort = Number(process.env.DEBUG_PORT || 9333);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path to a Chromium-based browser>."); process.exit(2); }
if (typeof WebSocket === "undefined") { console.error("Node 22+ is needed (global WebSocket)."); process.exit(2); }

const token = process.env.MYTREND_TOKEN || spawnSync(process.execPath, ["--env-file=.env.local", path.join(here, "mint-dev-token.mjs")], { cwd: path.join(here, ".."), encoding: "utf8" }).stdout.trim() || "mock-token";
const server = spawn(process.execPath, [path.resolve(here, "..", "..", "docs", "API_HANDOFF", "examples", "browser", "serve.mjs"), String(pagePort)], { stdio: "ignore" });
const profile = mkdtempSync(path.join(tmpdir(), "mytrend-browser-"));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", "--autoplay-policy=no-user-gesture-required", `--user-data-dir=${profile}`, `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let code = 1;
try {
  let ok = false;
  for (let i = 0; i < 60 && !ok; i++) { try { ok = (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).ok; } catch { await sleep(500); } }
  if (!ok) throw new Error("the browser did not start");
  const url = `http://localhost:${pagePort}/browser/index.html?base=${encodeURIComponent(api)}&token=${encodeURIComponent(token)}`;
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(url)}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("DevTools connection failed")); });
  let id = 0; const waiting = new Map();
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); } };
  const evaluate = (expression) => new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method: "Runtime.evaluate", params: { expression, returnByValue: true } })); });
  let title = "";
  for (let i = 0; i < 240; i++) { title = (await evaluate("document.title")).result?.result?.value || ""; if (title.startsWith("DONE")) break; await sleep(500); }
  const raw = (await evaluate("document.getElementById('result') && document.getElementById('result').textContent")).result?.result?.value;
  ws.close();
  if (!raw) console.error("The page produced no result (is the API running at " + api + " and is http://localhost:" + pagePort + " in API_CORS_ORIGINS?)");
  else {
    const res = JSON.parse(raw);
    for (const c of res.checks) console.log(`${c.ok ? "PASS" : "FAIL"}  ${c.label}${c.extra ? "  [" + c.extra + "]" : ""}`);
    console.log(res.pass ? "\nBROWSER CHECK OK" : "\nBROWSER CHECK FAILED");
    code = res.pass ? 0 : 1;
  }
} catch (e) { console.error(String(e.message || e)); }
finally { browser.kill(); server.kill(); await sleep(500); try { rmSync(profile, { recursive: true, force: true }); } catch { /* the browser may still hold a file */ } }
process.exit(code);
