// End-to-end check of DELETING videos in the real app, in a REAL headless Edge/Chrome: the dev server (vite) against the MOCK API (docs/API_HANDOFF/mock_server, MOCK_SPEED=10), on their OWN ports.
// usage: see the header comment of frontend/README.md section 'Delete test'; env: APP_URL (default http://localhost:5199/), API_URL (default http://localhost:8798), DEBUG_PORT. Free: no GPU, nothing external, synthetic photos.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";

const APP = process.env.APP_URL || "http://localhost:5199/";
const debugPort = Number(process.env.DEBUG_PORT || 9345);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path>."); process.exit(2); }

const tmp = mkdtempSync(path.join(tmpdir(), "mytrend-e2e-"));
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function png(seed, file) {                                  // a synthetic gradient, never a face
  const w = 300, h = 300, rows = [];
  for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x + y + seed) & 255; rows.push(r); }
  const ch = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(h, 4); ih[8] = 8; ih[9] = 2;
  const p = path.join(tmp, file);
  writeFileSync(p, Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), ch("IHDR", ih), ch("IDAT", deflateSync(Buffer.concat(rows))), ch("IEND", Buffer.alloc(0))]));
  return p;
}
const P1 = png(1, "p1.png"), P2 = png(77, "p2.png"), P3 = png(150, "p3.png");
writeFileSync(path.join(tmp, "notes.txt"), "not an image");
writeFileSync(path.join(tmp, "broken.png"), "this is not a png at all");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", "--autoplay-policy=no-user-gesture-required", `--user-data-dir=${path.join(tmp, "profile")}`, `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*", "--window-size=1100,900", "about:blank"], { stdio: "ignore" });
const results = [];
const check = (name, ok, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  " + extra : ""}`); };
let code = 1;
try {
  let up = false;
  for (let i = 0; i < 60 && !up; i++) { try { up = (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).ok; } catch { await sleep(500); } }
  if (!up) throw new Error("the browser did not start");
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(APP)}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("DevTools connection failed")); });
  let id = 0; const waiting = new Map(); const consoleErrors = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); } else if (d.method === "Runtime.exceptionThrown") consoleErrors.push(d.params.exceptionDetails.text + " " + (d.params.exceptionDetails.exception?.description || "").slice(0, 200)); };
  const cdp = (method, params = {}) => new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); setTimeout(() => { if (waiting.has(i)) { waiting.delete(i); res({ result: { error: "cdp timeout " + method } }); } }, 15000); });
  const ev = async (expression) => { const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); if (r.result?.exceptionDetails) throw new Error("page error: " + JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result?.result?.value; };
  const waitFor = async (expr, label, ms = 30000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await ev(`!!(${expr})`)) return true; } catch { /* page navigating */ } await sleep(250); } console.log(`  (timeout waiting for: ${label})`); return false; };
  const text = () => ev("document.body.innerText");
  const click = (sel) => ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return false; e.click(); return true; })()`);
  // two statements per person (18+ and "I own this face / have permission"): tick both inside the given slot
  const tickBoth = async (slot) => { await click(`${slot} label:nth-of-type(2) input`); await click(`${slot} label:nth-of-type(3) input`); };
  const clickText = (tag, t) => ev(`(() => { const e=[...document.querySelectorAll(${JSON.stringify(tag)})].find(x=>x.innerText.trim().includes(${JSON.stringify(t)})); if(!e) return false; e.click(); return true; })()`);
  const typeInto = (sel, v) => ev(`(() => { const e=document.querySelector(${JSON.stringify(sel)}); const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; set.call(e,${JSON.stringify(v)}); e.dispatchEvent(new Event('input',{bubbles:true})); return true; })()`);
  async function setFiles(nth, file) {
    const { result: { root } } = await cdp("DOM.getDocument");
    const { result: { nodeIds } } = await cdp("DOM.querySelectorAll", { nodeId: root.nodeId, selector: "input[type=file]" });
    await cdp("DOM.setFileInputFiles", { files: [file], nodeId: nodeIds[nth] });
  }
  await cdp("Runtime.enable"); await cdp("DOM.enable"); await cdp("Page.enable");

  const API = process.env.API_URL || "http://localhost:8798";
  const email = `e2e-del-${Date.now()}@example.com`, pw = "e2e-password-1";
  await waitFor("document.querySelector('form')", "auth form");
  await clickText("button", "Create an account");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw);
  await click("input[type=checkbox]"); await clickText("button", "Create account");
  check("registered and signed in", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery"));

  const hashes = [];
  for (const [n, photo] of [["A", P1], ["B", P2], ["C", P3]]) {                       // three finished videos, one at a time (the API allows two active jobs)
    await ev("location.hash = '#/create/mock_solo_1'");
    await waitFor("document.querySelector('input[type=file]')", "create " + n);
    await setFiles(0, photo);
    await waitFor("document.querySelector('.shot img')", "preview " + n);
    await tickBoth(".slot"); await click("button.big");
    check(`video ${n} is created`, await waitFor("document.querySelector('video') && document.querySelector('a[download]')", "video " + n, 60000));
    hashes.push(await ev("location.hash"));
  }
  const [hashA, hashB, hashC] = hashes;
  const idOf = (h) => h.split("/").pop();
  const rows = () => ev("[...document.querySelectorAll('.history li')].map(l=>l.innerText.replace(/\\s+/g,' ').trim())");
  const rowClick = (i, label) => ev(`(() => { const b=[...document.querySelectorAll('.history li')[${i}].querySelectorAll('button')].find(x=>x.innerText.trim()===${JSON.stringify(label)}); if(!b) return false; b.click(); return true; })()`);
  const linkIds = () => ev("[...document.querySelectorAll('.history li a')].map(a=>a.getAttribute('href').split('/').pop())");

  // ---- history: confirm step, Keep it, then delete
  await ev("location.hash = '#/history'");
  await waitFor("document.querySelectorAll('.history li').length === 3", "3 history rows");
  check("history lists the three videos, newest first", JSON.stringify(await linkIds()) === JSON.stringify([idOf(hashC), idOf(hashB), idOf(hashA)]));
  await rowClick(0, "Delete");
  check("Delete asks for confirmation first (nothing is deleted yet)", await waitFor("document.querySelector('.history li [role=group]')", "confirm") && (await rows()).length === 3);
  await rowClick(0, "Keep it");
  check("'Keep it' cancels: the row stays and the confirmation closes", (await rows()).length === 3 && await ev("!document.querySelector('.history li [role=group]')"));
  await rowClick(0, "Delete"); await rowClick(0, "Yes, delete");
  check("confirmed delete removes exactly that row from the history", await waitFor("document.querySelectorAll('.history li').length === 2", "row removed") && JSON.stringify(await linkIds()) === JSON.stringify([idOf(hashB), idOf(hashA)]));
  await ev("location.reload()"); await waitFor("document.querySelectorAll('.history li').length === 2", "history after reload");
  check("after a reload the deleted video is still gone (the server deleted it)", JSON.stringify(await linkIds()) === JSON.stringify([idOf(hashB), idOf(hashA)]));
  await ev(`location.hash = ${JSON.stringify(hashC)}`);
  check("opening the deleted video's link shows 'not found', not a video", await waitFor("/not found/i.test(document.body.innerText) && !document.querySelector('video')", "deleted job page", 15000));

  // ---- a failing delete (mock: storage down) keeps the row and says so
  await ev("location.hash = '#/history'");
  await waitFor("document.querySelectorAll('.history li').length === 2", "2 rows again");
  await ev("window.__realFetch = window.fetch; window.fetch = (u, i = {}) => window.__realFetch(u, i.method === 'DELETE' ? { ...i, headers: { ...(i.headers || {}), 'X-Mock-Delete-Failure': 'storage' } } : i); true");
  await rowClick(0, "Delete"); await rowClick(0, "Yes, delete");
  check("a storage failure shows the service message and KEEPS the row", await waitFor("document.querySelector('.history li [role=alert]')", "503 message") && (await rows()).length === 2 && /temporarily unavailable/i.test(await ev("document.querySelector('.history li [role=alert]').innerText")), JSON.stringify((await rows())[0]?.slice(0, 120)));
  await ev("window.fetch = window.__realFetch; true");
  await rowClick(0, "Keep it");
  check("'Keep it' after a failed delete closes the confirmation and clears the error; the row is still there", await ev("!document.querySelector('.history li [role=alert]') && !document.querySelector('.history li [role=group]')") && (await rows()).length === 2);

  // ---- job screen: delete the video only; the completed job stays in the history
  await ev(`location.hash = ${JSON.stringify(hashA)}`);
  check("video A opens", await waitFor("document.querySelector('video')", "video A"));
  await clickText("button", "Delete...");
  check("the job screen offers the choices", await waitFor("[...document.querySelectorAll('button')].some(b=>/Delete the video only/.test(b.innerText)) && [...document.querySelectorAll('button')].some(b=>/remove it from My videos/.test(b.innerText))", "choices"));
  await clickText("button", "Delete the video only");
  check("video-only delete: confirmation card, no video on screen", await waitFor("/Video deleted/.test(document.body.innerText) && !document.querySelector('video')", "video deleted card", 15000));
  await ev("location.hash = '#/history'");
  await waitFor("document.querySelectorAll('.history li').length === 2", "history after video-only delete");
  const afterVideoOnly = await rows();
  check("the job with the deleted video is STILL in My videos, still completed", afterVideoOnly.length === 2 && afterVideoOnly.some((r) => /Ready/.test(r)) && (await linkIds()).includes(idOf(hashA)), JSON.stringify(afterVideoOnly));
  await ev(`location.hash = ${JSON.stringify(hashA)}`);
  check("opening it later says the video is no longer available (expired state)", await waitFor("/no longer available/i.test(document.body.innerText) && !document.querySelector('video')", "expired card", 15000));

  // ---- job screen: delete the video AND the history entry
  await ev(`location.hash = ${JSON.stringify(hashB)}`);
  await waitFor("document.querySelector('video')", "video B");
  await clickText("button", "Delete...");
  await clickText("button", "remove it from My videos");
  check("delete-all returns to My videos and the entry is gone", await waitFor("location.hash === '#/history' && document.querySelectorAll('.history li').length === 1", "history without B", 15000) && (await linkIds()).join() === idOf(hashA));

  // ---- 404 means 'already gone': removed from the list without an error
  const token = await ev("JSON.parse(localStorage.getItem('mytrend.session')).token");
  await ev(`fetch(${JSON.stringify(API)} + '/v1/jobs/' + ${JSON.stringify(idOf(hashA))}, { method: 'DELETE', headers: { Authorization: 'Bearer ' + ${JSON.stringify(token)} } }).then(r => r.status)`);
  await rowClick(0, "Delete"); await rowClick(0, "Yes, delete");
  check("deleting a job that was already deleted elsewhere just removes the row (no error)", await waitFor("document.body.innerText.includes('No videos yet')", "empty history", 15000) && await ev("!document.querySelector('[role=alert]')"));

  check("no uncaught page errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`\n${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("e2e aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }
