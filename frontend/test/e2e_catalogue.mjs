// End-to-end check of the DEVELOPMENT-ONLY candidate catalogue in the localhost gallery, in a REAL headless Edge/Chrome, against the owner's localhost servers: the frontend (default :5173, `npm run dev` in frontend/)
// and the API (default :8787, `npm run dev` in web/). No account is created (a session token is injected), nothing is uploaded or rendered, no Pod. DEBUG_PORT default 9348.
// Checks: exactly 34 candidates (24 from Session 3's catalogue + 10 proposed romance/kissing), the seven filters, solo/duo labels, "Preview pending", the three status badges, NO way into the create flow, the existing gallery unchanged, responsive layout, no console error.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const APP = process.env.APP_URL || "http://localhost:5173/";
const API = (process.env.API_URL || "http://localhost:8787").replace(/\/+$/, "");
const debugPort = Number(process.env.DEBUG_PORT || 9348);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path>."); process.exit(2); }
for (const [name, url] of [["frontend", APP], ["API", API + "/v1/health"]]) { try { if (!(await fetch(url)).ok) throw new Error(); } catch { console.error(`The ${name} is not answering at ${url}. Start it first (frontend/: npm run dev; web/: npm run dev). No check was run.`); process.exit(2); } }

const tmp = mkdtempSync(path.join(tmpdir(), "mytrend-cat-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", `--user-data-dir=${path.join(tmp, "profile")}`, `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*", "--window-size=1100,900", "about:blank"], { stdio: "ignore" });
const results = [];
const check = (name, ok, extra = "") => { results.push(!!ok); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  [" + extra + "]" : ""}`); };
let code = 1;
try {
  let up = false;
  for (let i = 0; i < 60 && !up; i++) { try { up = (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).ok; } catch { await sleep(500); } }
  if (!up) throw new Error("the browser did not start");
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(APP)}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("DevTools connection failed")); });
  let id = 0; const waiting = new Map(); const consoleErrors = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); } else if (d.method === "Runtime.exceptionThrown") consoleErrors.push(d.params.exceptionDetails.text + " " + (d.params.exceptionDetails.exception?.description || "").slice(0, 200)); else if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") consoleErrors.push("console.error " + JSON.stringify(d.params.args?.map((a) => a.value ?? a.description)).slice(0, 200)); };
  const cdp = (method, params = {}) => new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); setTimeout(() => { if (waiting.has(i)) { waiting.delete(i); res({ result: { error: "cdp timeout " + method } }); } }, 15000); });
  const ev = async (expression) => { const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); if (r.result?.exceptionDetails) throw new Error("page error: " + JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result?.result?.value; };
  const waitFor = async (expr, label, ms = 30000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await ev(`!!(${expr})`)) return true; } catch { /* navigating */ } await sleep(250); } console.log(`  (timeout waiting for: ${label})`); return false; };
  await cdp("Runtime.enable"); await cdp("Page.enable");

  const webDir = path.resolve(import.meta.dirname, "..", "..", "web");
  const mint = spawnSync(process.execPath, ["--env-file=.env.local", "scripts/mint-dev-token.mjs", "catalogue-e2e-" + Date.now(), "--no-check"], { cwd: webDir, encoding: "utf8" });
  const token = (mint.stdout || "").trim().split("\n").pop();
  if (!/^[\w-]+\.[\w-]+\.[\w-]+$/.test(token)) throw new Error("could not mint a token (web/.env.local missing?)");
  const served = (await (await fetch(API + "/v1/templates", { headers: { Authorization: "Bearer " + token } })).json()).templates;
  const isTest = (t) => /^test:/i.test(t.title) || t.id.startsWith("mock_fail_");
  const apiMain = served.filter((t) => !isTest(t)), apiTests = served.filter(isTest);

  await ev(`localStorage.setItem('mytrend.session', JSON.stringify({ token: ${JSON.stringify(token)}, expiresAt: Math.floor(Date.now()/1000)+3600, email: 'catalogue-e2e@example.invalid' })); location.hash = '#/'; location.reload(); true`);
  const appeared = await waitFor("document.querySelector('[data-testid=candidates]') && document.querySelectorAll('.cand-card').length > 0", "candidates");
  check("the gallery opens for a signed-in session and the candidate section appears", appeared);
  if (!appeared) console.log("  page text: " + JSON.stringify(((await ev("document.body.innerText").catch(() => "")) || "").slice(0, 300)) + "  errors: " + JSON.stringify(consoleErrors.slice(0, 2)));

  // 1. exactly 24
  const cards = await ev("[...document.querySelectorAll('.cand-card')].map(c => ({ id: c.dataset.id, cat: c.dataset.category, faces: c.dataset.faces, text: c.innerText }))");
  check("exactly 34 candidate cards (24 from Session 3 + 10 proposed romance), 34 distinct ids", cards.length === 34 && new Set(cards.map((c) => c.id)).size === 34, `${cards.length} cards`);
  const proposedCards = await ev("[...document.querySelectorAll('.cand-card')].filter(c => c.querySelector('.pill.proposed')).map(c => c.dataset.category)");
  check("exactly 10 cards carry the 'Proposed' badge, all romance; the other 24 carry none", proposedCards.length === 10 && proposedCards.every((c) => c === "romance_kissing") && cards.filter((c) => c.cat === "romance_kissing").length === 10, `${proposedCards.length} proposed`);
  check("the section says 34 and that these are not templates yet", /Catalogue candidates \(34\)/.test(await ev("document.querySelector('[data-testid=candidates] h2').innerText")) && /not templates yet/i.test(await ev("document.querySelector('[data-testid=candidates]').innerText")));

  // 2. the six filters
  const chips = await ev("[...document.querySelectorAll('[data-testid=candidates] .chips button')].map(b => ({ cat: b.dataset.cat, label: b.innerText.replace(/\\s*\\d+$/, '').trim() }))");
  check("the seven filters, in order: All, Trending, Bollywood, Dance, Action, Dialogue, Romance", JSON.stringify(chips.map((c) => c.label)) === JSON.stringify(["All", "Trending", "Bollywood", "Dance", "Action", "Dialogue", "Romance"]), chips.map((c) => c.label).join(","));
  const expect = { all: 34, trending_reels: 5, bollywood_movie_scene: 5, dance: 5, action_hero_entry: 5, dialogue_reaction: 4, romance_kissing: 10 };
  for (const c of chips) {
    await ev(`document.querySelector('[data-testid=candidates] .chips button[data-cat="${c.cat}"]').click(); true`);
    await sleep(150);
    const shown = await ev("[...document.querySelectorAll('.cand-card')].map(c => c.dataset.category)");
    const selected = await ev(`document.querySelector('[data-testid=candidates] .chips button[data-cat="${c.cat}"]').getAttribute('aria-selected')`);
    check(`filter "${c.label}" shows ${expect[c.cat]} and only its category`, shown.length === expect[c.cat] && (c.cat === "all" || shown.every((x) => x === c.cat)) && selected === "true", `${shown.length} shown`);
  }
  await ev("document.querySelector('[data-testid=candidates] .chips button[data-cat=all]').click(); true"); await sleep(150);

  // 3. solo / duo, 4. preview pending, 5. status badges
  const all = await ev("[...document.querySelectorAll('.cand-card')].map(c => ({ id: c.dataset.id, faces: c.dataset.faces, text: c.innerText, media: c.querySelectorAll('img, video').length }))");
  const solo = all.filter((c) => /Solo \(1 person\)/.test(c.text)), duo = all.filter((c) => /Duo \(2 people\)/.test(c.text));
  check("25 cards say Solo and 9 say Duo; every duo card shows the left/right labels", solo.length === 25 && duo.length === 9 && duo.every((c) => c.faces === "2" && /Person on the left \/ Person on the right/.test(c.text)) && solo.every((c) => c.faces === "1"), `${solo.length} solo, ${duo.length} duo`);
  check("every card shows 'Preview pending' and none shows an image or video", all.every((c) => /Preview pending/.test(c.text) && c.media === 0));
  check("every card is marked Needs source, Not validated and Inactive (none claims Active, Validated or Rights cleared)", all.every((c) => /Needs source/.test(c.text) && /Not validated/.test(c.text) && /Inactive/.test(c.text) && !/\bActive\b/.test(c.text.replace(/Inactive/g, "")) && !/Validated|Rights cleared/.test(c.text)));
  check("every card shows its category and title", all.every((c) => /Trending|Bollywood|Dance|Action|Dialogue|Romance/.test(c.text)) && (await ev("[...document.querySelectorAll('.cand-card strong')].every(e => e.innerText.trim().length > 0)")));

  // 6. cannot start generation from a candidate
  const links = await ev("document.querySelectorAll('[data-testid=candidates] a, [data-testid=candidates] [href], [data-testid=candidates] input[type=file]').length");
  const before = await ev("location.hash");
  await ev("document.querySelector('.cand-card').click(); document.querySelector('.cand-card strong').click(); true"); await sleep(300);
  check("no link, href or file input inside the candidates, and clicking a card does not open the create flow", links === 0 && (await ev("location.hash")) === before && !/Create my video/.test(await ev("document.body.innerText")), `hash ${await ev("location.hash")}`);
  const apiHasCandidate = served.some((t) => cards.some((c) => c.id === t.id));
  check("none of the 34 candidate ids is served by the API (they cannot be submitted)", !apiHasCandidate);

  // 7. the existing gallery is unchanged
  const prod = await ev("[...document.querySelectorAll('main > .grid > a.tcard')].map(a => a.getAttribute('href'))");
  check(`the existing gallery still lists the API's ${apiMain.length} template(s), each linking into the create flow`, prod.length === apiMain.length && prod.every((h) => /^#\/create\//.test(h)), `${prod.length} cards`);
  check("the existing One person / Two people tabs are still there", await ev("[...document.querySelectorAll('.tabs:not(.chips) button')].map(b => b.innerText.trim()).join('|')") === "All|One person|Two people");
  check("the developer test templates panel is unchanged", apiTests.length === 0 || (await ev("!!document.querySelector('details.dev')")));

  // 8. responsive
  const layout = async (w) => { await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: 900, deviceScaleFactor: 1, mobile: w < 600 }); await sleep(300); return ev(`(() => { const g = document.querySelector('[data-testid=candidates] .grid'); const cols = getComputedStyle(g).gridTemplateColumns.split(' ').length; return { cols, overflow: document.documentElement.scrollWidth - innerWidth, chipsWrap: document.querySelector('[data-testid=candidates] .chips').getBoundingClientRect().height > 0 }; })()`); };
  const wide = await layout(1100), narrow = await layout(375);
  check("responsive: at 1100 px several columns, at 375 px two columns, no sideways scrolling", wide.cols >= 3 && narrow.cols >= 2 && narrow.cols < wide.cols && narrow.overflow <= 1 && wide.overflow <= 1, `cols ${wide.cols} -> ${narrow.cols}, overflow ${narrow.overflow}`);
  await cdp("Emulation.clearDeviceMetricsOverride");

  check("no console error or exception in the page", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  const pass = results.every(Boolean);
  console.log(pass ? `\nCATALOGUE E2E OK (${results.length} checks)` : "\nCATALOGUE E2E FAILED");
  code = pass ? 0 : 1;
  ws.close();
} catch (e) { console.error(String(e.message || e)); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* the browser may still hold a file */ } }
process.exit(code);
