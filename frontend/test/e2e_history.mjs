// End-to-end check of 'Delete all my videos' and the retention display in the real app, in a REAL headless Edge/Chrome: vite dev server against the MOCK API started with MOCK_RETENTION_S=14 and MOCK_SPEED=10, on their own ports.
// usage: env APP_URL (default http://localhost:5199/), DEBUG_PORT (default 9346). See frontend/README.md. Free: no GPU, nothing external, synthetic photos.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";

const APP = process.env.APP_URL || "http://localhost:5199/";
const debugPort = Number(process.env.DEBUG_PORT || 9346);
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

  const email = `e2e-hist-${Date.now()}@example.com`, pw = "e2e-password-1";
  await waitFor("document.querySelector('form')", "auth form");
  await clickText("button", "Create an account");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw);
  await click("input[type=checkbox]"); await clickText("button", "Create account");
  check("registered and signed in", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery"));
  const hashes = [];
  for (const [n, photo] of [["A", P1], ["B", P2]]) {
    await ev("location.hash = '#/create/mock_solo_1'");
    await waitFor("document.querySelector('input[type=file]')", "create " + n);
    await setFiles(0, photo); await waitFor("document.querySelector('.shot img')", "preview " + n);
    await tickBoth(".slot"); await click("button.big");
    check(`video ${n} is created`, await waitFor("document.querySelector('video') && document.querySelector('a[download]')", "video " + n, 60000));
    if (n === "A") check("the video screen says until when the video is available", await waitFor("document.querySelector('[data-testid=expiry]')", "expiry text", 10000) && /Available until/.test(await ev("document.querySelector('[data-testid=expiry]').innerText")));
    hashes.push(await ev("location.hash"));
  }
  const rows = () => ev("[...document.querySelectorAll('.history li')].map(l=>l.innerText.replace(/\\s+/g,' ').trim())");
  await ev("location.hash = '#/history'");
  await waitFor("document.querySelectorAll('.history li').length === 2", "2 history rows");
  check("while the videos are available the rows say Ready (not Expired)", (await rows()).every((r) => /Ready/.test(r) && !/Expired/.test(r)), JSON.stringify((await rows())[0]?.slice(0, 80)));
  await sleep(15000);                                                                  // past MOCK_RETENTION_S = 14 s after the jobs finished
  await ev("location.reload()"); await waitFor("document.querySelectorAll('.history li').length === 2", "history after retention");
  check("after the retention period the rows say Expired", (await rows()).every((r) => /Expired/.test(r)), JSON.stringify((await rows())[0]?.slice(0, 80)));
  await ev(`location.hash = ${JSON.stringify(hashes[0])}`);
  check("opening an expired video says it is no longer available", await waitFor("/no longer available/i.test(document.body.innerText) && !document.querySelector('video')", "expired card", 15000));

  // ---- delete ALL: confirmation, a failing delete keeps everything, then success
  await ev("location.hash = '#/history'"); await waitFor("document.querySelectorAll('.history li').length === 2", "2 rows again");
  const bulkBtn = (label) => ev(`(() => { const b=[...document.querySelectorAll('button')].find(x=>x.innerText.trim()===${JSON.stringify(label)}); if(!b) return false; b.click(); return true; })()`);
  await bulkBtn("Delete all my videos");
  check("Delete all asks for confirmation first", await waitFor("document.querySelector('[aria-label=\"Confirm delete all\"]')", "confirm all") && (await rows()).length === 2);
  await bulkBtn("Keep them");
  check("'Keep them' cancels", await ev("!document.querySelector('[aria-label=\"Confirm delete all\"]')") && (await rows()).length === 2);
  await ev("window.__realFetch = window.fetch; window.fetch = (u, i = {}) => window.__realFetch(u, i.method === 'DELETE' ? { ...i, headers: { ...(i.headers || {}), 'X-Mock-Delete-Failure': 'storage' } } : i); true");
  await bulkBtn("Delete all my videos"); await bulkBtn("Yes, delete all");
  check("a storage failure keeps every row and shows the service message", await waitFor("document.querySelector('p.small [role=alert]')", "bulk 503") && (await rows()).length === 2 && /temporarily unavailable/i.test(await ev("document.querySelector('p.small [role=alert]').innerText")));
  await ev("window.fetch = window.__realFetch; true");
  await bulkBtn("Delete all my videos"); await bulkBtn("Yes, delete all");
  check("confirmed delete-all empties My videos", await waitFor("document.body.innerText.includes('No videos yet')", "empty history", 15000));
  await ev("location.reload()"); await waitFor("document.body.innerText.includes('No videos yet')", "empty after reload", 15000);
  check("after a reload My videos is still empty (the server deleted them)", (await text()).includes("No videos yet") && !(await text()).includes("Delete all my videos"));

  check("no uncaught page errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`\n${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("e2e aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }
