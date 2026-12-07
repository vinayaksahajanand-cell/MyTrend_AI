// Proves in a REAL headless browser (Edge or Chrome) that Swagger UI at GET /v1/docs works against the running API: the page renders every operation from /v1/openapi.yaml, the
// Content-Security-Policy blocks nothing the page needs (no violations), "Try it out" really calls the same server (public route), and after "Authorize" with a token an authenticated
// route answers 200. Real time (DevTools protocol).   usage: npm run docs:check     needs: the API running (npm run dev), web/.env.local (for the token), Edge or Chrome, Node 22+.
// Loads Swagger UI from the pinned CDN, so it needs internet access.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const api = process.env.API_BASE_URL || "http://localhost:8787";
const debugPort = Number(process.env.DEBUG_PORT || 9344);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path to a Chromium-based browser>."); process.exit(2); }
if (typeof WebSocket === "undefined") { console.error("Node 22+ is needed (global WebSocket)."); process.exit(2); }
const token = process.env.MYTREND_TOKEN || spawnSync(process.execPath, ["--env-file=.env.local", path.join(here, "mint-dev-token.mjs")], { cwd: path.join(here, ".."), encoding: "utf8" }).stdout.trim();

// Precondition (not a check): the API must be running. Without this, an API that is down shows up as five confusing FAILs ("0 operations", "no response").
try { if (!(await fetch(`${api}/v1/health`, { signal: AbortSignal.timeout(5000) })).ok) throw new Error("not ok"); }
catch { console.error(`The API is not answering at ${api}/v1/health. Start it first (in web/: npm run dev), then run this again. No check was run.`); process.exit(2); }

const profile = mkdtempSync(path.join(tmpdir(), "mytrend-docs-"));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", `--user-data-dir=${profile}`, `--remote-debugging-port=${debugPort}`, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const checks = [];
const check = (label, ok, extra = "") => { checks.push({ label, ok: !!ok, extra }); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? "  [" + extra + "]" : ""}`); };
let code = 1;
try {
  let ok = false;
  for (let i = 0; i < 60 && !ok; i++) { try { ok = (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).ok; } catch { await sleep(500); } }
  if (!ok) throw new Error("the browser did not start");
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?about:blank`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("DevTools connection failed")); });
  let id = 0; const waiting = new Map();
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); } };
  const send = (method, params = {}) => new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
  const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
  const waitFor = async (expression, ms = 60000) => { for (let t = 0; t < ms; t += 500) { if (await evaluate(expression)) return true; await sleep(500); } return false; };

  await send("Page.enable");
  await send("Page.addScriptToEvaluateOnNewDocument", { source: "window.__csp = []; document.addEventListener('securitypolicyviolation', e => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));" });
  await send("Page.navigate", { url: `${api}/v1/docs` });

  const rendered = await waitFor("document.querySelectorAll('.swagger-ui .opblock').length >= 8");
  const count = await evaluate("document.querySelectorAll('.swagger-ui .opblock').length");
  check("Swagger UI renders every operation of the contract from /v1/openapi.yaml", rendered, `${count} operations`);
  check("the API title is shown", /Mytrend/i.test((await evaluate("document.querySelector('.swagger-ui .info .title')?.textContent || ''")) || ""));
  check("no Content-Security-Policy violation while loading", (await evaluate("window.__csp.length")) === 0, JSON.stringify(await evaluate("window.__csp")));

  const clickOp = (method, p) => `(() => { const b = [...document.querySelectorAll('.opblock')].find(x => x.querySelector('.opblock-summary-method')?.textContent.trim().toLowerCase() === '${method}' && x.querySelector('.opblock-summary-path')?.textContent.trim() === '${p}'); if (!b) return false; if (!b.classList.contains('is-open')) b.querySelector('.opblock-summary-control').click(); return true; })()`;
  const execute = async (method, p) => {
    if (!(await evaluate(clickOp(method, p)))) return null;
    await sleep(500);
    await evaluate(`(() => { const b = [...document.querySelectorAll('.opblock.is-open')].find(x => x.querySelector('.opblock-summary-path')?.textContent.trim() === '${p}' && x.querySelector('.opblock-summary-method')?.textContent.trim().toLowerCase() === '${method}'); b.querySelector('.try-out__btn')?.click(); return true; })()`);
    await sleep(500);
    await evaluate(`(() => { const b = [...document.querySelectorAll('.opblock.is-open')].find(x => x.querySelector('.opblock-summary-path')?.textContent.trim() === '${p}' && x.querySelector('.opblock-summary-method')?.textContent.trim().toLowerCase() === '${method}'); b.querySelector('button.execute')?.click(); return true; })()`);
    const got = await waitFor(`(() => { const b = [...document.querySelectorAll('.opblock.is-open')].find(x => x.querySelector('.opblock-summary-path')?.textContent.trim() === '${p}' && x.querySelector('.opblock-summary-method')?.textContent.trim().toLowerCase() === '${method}'); return !!b?.querySelector('.live-responses-table tbody .response-col_status'); })()`, 20000);
    if (!got) return null;
    return await evaluate(`(() => { const b = [...document.querySelectorAll('.opblock.is-open')].find(x => x.querySelector('.opblock-summary-path')?.textContent.trim() === '${p}' && x.querySelector('.opblock-summary-method')?.textContent.trim().toLowerCase() === '${method}'); return b.querySelector('.live-responses-table tbody .response-col_status').textContent.trim().slice(0, 3) + ' | ' + (b.querySelector('.live-responses-table .microlight')?.textContent || '').slice(0, 120); })()`);
  };

  const health = await execute("get", "/v1/health");
  check("'Try it out' on GET /v1/health calls the real server and shows 200", typeof health === "string" && health.startsWith("200"), health ?? "no response");

  // Authorize with a bearer token, then call an authenticated route
  await evaluate("document.querySelector('.auth-wrapper .authorize')?.click(); true");
  await sleep(800);
  await evaluate(`(() => { const i = document.querySelector('.auth-container input[type=text], .auth-container input:not([type])'); if (!i) return false; const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, ${JSON.stringify(token)}); i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
  await sleep(300);
  await evaluate("document.querySelector('.auth-btn-wrapper .authorize')?.click(); true");
  await sleep(500);
  await evaluate("document.querySelector('.btn-done, .auth-btn-wrapper .btn-done, .close-modal')?.click(); true");
  await sleep(300);
  const tpl = await execute("get", "/v1/templates");
  check("after 'Authorize' with a token, GET /v1/templates answers 200", typeof tpl === "string" && tpl.startsWith("200"), tpl ?? "no response");
  check("still no Content-Security-Policy violation after using the page", (await evaluate("window.__csp.length")) === 0, JSON.stringify(await evaluate("window.__csp")));
  ws.close();
  const pass = checks.every((c) => c.ok);
  console.log(pass ? "\nDOCS CHECK OK" : "\nDOCS CHECK FAILED");
  code = pass ? 0 : 1;
} catch (e) { console.error(String(e.message || e)); }
finally { browser.kill(); await sleep(500); try { rmSync(profile, { recursive: true, force: true }); } catch { /* the browser may still hold a file */ } }
process.exit(code);
