// End-to-end check of the real app in a REAL headless Edge/Chrome: the dev server (npm run dev, :5173) against the real local API (:8787, mock generation).
// usage: node test/e2e.mjs        needs: both servers running, Edge or Chrome installed, Node 22+. Free: no GPU, nothing external. Uses a throwaway account and synthetic photos (no faces).
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";

const APP = process.env.APP_URL || "http://localhost:5173/";
const debugPort = Number(process.env.DEBUG_PORT || 9344);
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

  const email = `e2e-${Date.now()}@example.com`, pw = "e2e-password-1";
  // ---- 1. registration + login
  await waitFor("document.querySelector('form')", "auth form");
  check("signed-out visitor sees the sign-in screen", /Sign in/.test(await text()) && !(await text()).includes("Choose a trend"));
  await clickText("button", "Create an account");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw);
  check("registration cannot be submitted without the 18+ confirmation", await ev("document.querySelector('button.primary').disabled"));
  await click("input[type=checkbox]");
  await clickText("button", "Create account");
  check("registered and signed in: the template gallery appears", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery"));
  await clickText("button", "Sign out");
  await waitFor("document.querySelector('form')", "auth form after sign-out");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", "wrong-password-1");
  await clickText("button", "Sign in");
  check("wrong password is refused with a clear message", await waitFor("document.body.innerText.includes('Wrong email or password')", "wrong password message"));
  await typeInto("input[type=password]", pw);
  await clickText("button", "Sign in");
  check("login with the right password works", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery after login"));

  // ---- 2. gallery
  const g = await text();
  check("gallery lists the mock templates from the API", /Mock solo dance 1/.test(g) && /Mock duo scene/.test(g));
  check("developer failure templates are in the collapsed developer section, not the main list", await ev("(() => { const d=document.querySelector('details.dev'); return !!d && !d.open && !document.querySelector('.grid .tcard[href*=mock_solo_1]')?.closest('details'); })()"));
  await clickText("button", "Two people");
  check("filter 'Two people' shows the duo and hides solo templates", await ev("(() => { const t=[...document.querySelectorAll('main > .grid .tcard')].map(x=>x.innerText); return t.length>0 && t.every(x=>/Two people/.test(x)); })()"));
  await clickText("button", "All");

  // ---- 3. single-person workflow
  await ev("location.hash = '#/create/mock_solo_1'");
  await waitFor("document.querySelector('input[type=file]')", "create screen");
  check("create button is disabled until a photo exists", await ev("document.querySelector('button.big').disabled"));
  await setFiles(0, path.join(tmp, "notes.txt"));
  check("a non-image file is refused with a message", await waitFor("document.body.innerText.includes('JPEG or PNG')", "file type message"));
  await setFiles(0, path.join(tmp, "broken.png"));
  check("a damaged file with a .png name is refused after the browser fails to open it", await waitFor("document.body.innerText.includes(\"can't be opened\") && !document.querySelector('.shot img')", "undecodable message"));
  await setFiles(0, P1);
  check("the chosen photo is previewed", await waitFor("document.querySelector('.shot img')", "preview"));
  check("the two statements are unlocked once a photo exists (two per person)", await ev("document.querySelectorAll('.slot .check input').length === 2 && [...document.querySelectorAll('.slot .check input')].every(i => !i.disabled && !i.checked)"));
  await click("button.big");
  check("clicking Create without ticking both statements shows a clear message and stays on the screen", await waitFor("document.body.innerText.includes('Please tick both statements to continue') && !/#\/job\//.test(location.hash)", "missing declarations message"));
  await click(".slot label:nth-of-type(2) input");
  await click("button.big");
  check("ONE statement is not enough", await ev("document.body.innerText.includes('Please tick both statements to continue') && !/#\/job\//.test(location.hash)"));
  await click(".slot label:nth-of-type(3) input");
  check("create button enables with photo + confirmation", await ev("!document.querySelector('button.big').disabled"));
  await click("button.big");
  check("job screen opens and shows progress", await waitFor("/#\\/job\\//.test(location.hash) && /(in line|Creating your video)/.test(document.body.innerText)", "job screen"));
  const sawProgress = await waitFor("(() => { const p=document.querySelector('progress[aria-label=\"Video progress\"]'); return !!p && p.value > 0 && p.value < 100; })()", "mid-progress", 25000);
  check("progress bar advances while processing", sawProgress);
  check("video appears when completed, with a Download link", await waitFor("document.querySelector('video') && document.querySelector('a[download]')", "video", 60000));
  check("completed screen says it is a demo sample clip (mock mode)", /Demo mode: this is a sample clip/.test(await text()));
  const media = await ev("(async () => { const v=document.querySelector('video'); await new Promise(r=>{ if (v.readyState>=1) r(); else v.addEventListener('loadedmetadata', r, {once:true}); setTimeout(r, 8000); }); return { dur: v.duration, w: v.videoWidth, src: v.src.replace(/media\\/.*/, 'media/<token>'), dl: document.querySelector('a[download]').getAttribute('download') }; })()");
  check("the signed link plays in a real <video> (metadata loaded)", media.dur > 0 && media.w > 0, JSON.stringify(media));
  const hashSolo = await ev("location.hash");

  // ---- 4. two-person workflow
  await ev("location.hash = '#/create/mock_duo_1'");
  await waitFor("document.querySelectorAll('input[type=file]').length === 2", "two slots");
  check("two-person template shows two labelled slots", /Person on the left/.test(await text()) && /Person on the right/.test(await text()));
  await setFiles(0, P2); await setFiles(1, P3);
  await waitFor("document.querySelectorAll('.shot img').length === 2", "two previews");
  check("duo: two statements per person, each ONE text block (no broken columns), under the slot heading that names the person", await ev("[...document.querySelectorAll('.slot .check')].length === 4 && [...document.querySelectorAll('.slot .check')].every(l => l.children.length === 2)") && /Person on the left/.test(await text()));
  await tickBoth(".slot:nth-child(1)");
  await click("button.big");
  check("with only the FIRST person's statements ticked the message names the second person and nothing is sent", await ev("document.body.innerText.includes('Please tick both statements for “Person on the right”') && !/#\/job\//.test(location.hash)"));
  await clickText("button", "Swap the two photos");
  check("swapping the photos clears both 18+ ticks (they belong to the person)", await ev("[...document.querySelectorAll('.slot .check input')].every(i=>!i.checked)"));
  await tickBoth(".slot:nth-child(1)"); await tickBoth(".slot:nth-child(2)");
  check("all four statements ticked: the button is enabled", await ev("!document.querySelector('button.big').disabled"));
  await click("button.big");
  check("two-person job completes with a video", await waitFor("document.querySelector('video') && document.querySelector('a[download]')", "duo video", 60000));
  const hashDuo = await ev("location.hash");

  // ---- 5. same photo twice -> API refuses (SAME_PHOTO), screen asks for new photos
  await ev("location.hash = '#/create/mock_duo_1'");
  await waitFor("document.querySelectorAll('input[type=file]').length === 2", "two slots again");
  await setFiles(0, P1); await setFiles(1, P1);
  await waitFor("document.querySelectorAll('.shot img').length === 2", "two previews again");
  await tickBoth(".slot:nth-child(1)"); await tickBoth(".slot:nth-child(2)");
  await click("button.big");
  check("the same photo twice: the API's message is shown and the photos are cleared", await waitFor("document.querySelector('[role=alert].box') && document.querySelectorAll('.shot img').length === 0", "SAME_PHOTO error"), JSON.stringify((await ev("document.querySelector('[role=alert].box')?.innerText || ''")).slice(0, 120)));

  // ---- 6. failure handling (mock failing templates)
  for (const [tpl, expect, label] of [["mock_fail_no_face", /couldn't make this video/, "photo failure"], ["mock_fail_service", /couldn't make this video/, "service failure"]]) {
    await ev(`location.hash = '#/create/${tpl}'`);
    await waitFor("document.querySelector('input[type=file]')", "create " + tpl);
    await setFiles(0, P1);
    await waitFor("document.querySelector('.shot img')", "preview " + tpl);
    await tickBoth(".slot"); await click("button.big");
    const failed = await waitFor("/couldn't make this video/.test(document.body.innerText)", label, 60000);
    const t = await text();
    check(`${label}: failure screen with the API's message and a next step`, failed && (tpl === "mock_fail_no_face" ? /new photo/i.test(t) : /Try again/.test(t)), JSON.stringify(t.split("\n").filter((l) => /face|problem|sorry|wrong|try/i.test(l)).slice(0, 2)));
  }

  // ---- 7. history
  await ev("location.hash = '#/history'");
  await waitFor("document.querySelectorAll('.history li').length >= 4", "history rows");
  const rows = await ev("[...document.querySelectorAll('.history li')].map(l=>l.innerText.replace(/\\s+/g,' ').slice(0,90))");
  check("history lists every job, newest first, with titles and states", rows.length === 4 && rows.some((r) => /Mock solo dance 1.*Ready/.test(r)) && rows.some((r) => /Failed/.test(r)) && /Test:|always fails/i.test(rows[0]), JSON.stringify(rows.slice(0, 2)));
  await ev(`location.hash = ${JSON.stringify(hashSolo)}`);
  check("opening a past job shows its video again (fresh signed link)", await waitFor("document.querySelector('video')", "reopened video"));

  // ---- 8. isolation + expired/invalid session
  await ev("localStorage.setItem('mytrend.session', JSON.stringify({ ...JSON.parse(localStorage.getItem('mytrend.session')), token: 'tampered.token.value' })); location.reload()");
  await sleep(1500);
  await waitFor("document.body.innerText.includes('Choose a trend') || document.querySelector('form')", "after tamper");
  await ev("location.hash = '#/history'");
  check("a rejected token signs the user out (login screen), no crash", await waitFor("document.querySelector('form') && /Sign in/.test(document.body.innerText)", "sign-out after 401", 15000));
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw); await clickText("button", "Sign in");
  await waitFor("document.body.innerText.includes('My videos')", "signed in again");
  const second = `e2e2-${Date.now()}@example.com`;
  await clickText("button", "Sign out"); await waitFor("document.querySelector('form')", "auth");
  await ev("location.hash = '#/'");                           // the route survives sign-out: start the next user on the gallery
  await clickText("button", "Create an account"); await typeInto("input[type=email]", second); await typeInto("input[type=password]", pw); await click("input[type=checkbox]"); await clickText("button", "Create account");
  await waitFor("document.body.innerText.includes('Choose a trend')", "second user gallery");
  await ev("location.hash = '#/history'");
  await waitFor("document.body.innerText.includes('No videos yet')", "empty history", 15000);
  check("another user sees none of the first user's videos", (await text()).includes("No videos yet"));
  await ev(`location.hash = ${JSON.stringify(hashDuo)}`);
  check("another user cannot open the first user's job by its link", await waitFor("/not found/i.test(document.body.innerText)", "404 for foreign job", 15000));

  check("no uncaught page errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`\n${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("e2e aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }
