// Browser check of the REAL-TEST configuration (the two prepared private templates), in a REAL headless Edge/Chrome: the dev server (:5173) against the API started with
//   npm run dev:chain -- --env ../out/pod_session/api.pod.env      (docs/REMOTE_POD_RUNNER.md)
// What it checks: the gallery shows exactly the two templates with the right names, face support, durations and placeholders; each template's create screen has the right slots; the multipart
// payload the app SENDS (captured in the page) has exactly the right fields and the photos in the right slot order; and the API accepted both jobs as queued with the right template ids.
// It never needs a worker, a Pod or a GPU: jobs stay queued. Uses a throwaway account and synthetic gradient photos (no faces, no personal photos).
// usage: node test/e2e_realtest.mjs        (APP_URL, API_URL, DEBUG_PORT, BROWSER are optional)
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";

const APP = process.env.APP_URL || "http://localhost:5173/", API = (process.env.API_URL || "http://localhost:8787").replace(/\/$/, "");
const debugPort = Number(process.env.DEBUG_PORT || 9355);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path>."); process.exit(2); }

const tmp = mkdtempSync(path.join(tmpdir(), "mytrend-e2e-real-"));
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function png(seed, file, w = 300, h = 300) {                // a synthetic gradient, never a face
  const rows = [];
  for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x * seed + y) & 255; rows.push(r); }
  const ch = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(h, 4); ih[8] = 8; ih[9] = 2;
  const p = path.join(tmp, file);
  writeFileSync(p, Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), ch("IHDR", ih), ch("IDAT", deflateSync(Buffer.concat(rows))), ch("IEND", Buffer.alloc(0))]));
  return p;
}
const SOLO_PHOTO = png(3, "solo.png", 300, 300), LEFT = png(5, "left.png", 320, 300), RIGHT = png(11, "right.png", 300, 340);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", `--user-data-dir=${path.join(tmp, "profile")}`, `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*", "--window-size=1100,900", "about:blank"], { stdio: "ignore" });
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
  // record every multipart job request the app sends (field names, values, file names and sizes; never the bytes)
  await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `(() => { const o = XMLHttpRequest.prototype.open, s = XMLHttpRequest.prototype.send; window.__jobs = [];
    XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = u; return o.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function (b) { if (b instanceof FormData && /\\/v1\\/jobs$/.test(this.__u)) { const f = []; for (const [k, v] of b.entries()) f.push(typeof v === 'string' ? [k, v] : [k, { file: true, name: v.name, type: v.type, size: v.size }]); window.__jobs.push({ method: this.__m, url: this.__u, fields: f }); } return s.apply(this, arguments); }; })();` });
  await cdp("Page.reload");
  await sleep(1500);

  const email = `real-${Date.now()}@example.com`, pw = "e2e-password-1";
  await waitFor("document.querySelector('form')", "auth form");
  await clickText("button", "Create an account");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw);
  await click("input[type=checkbox]"); await clickText("button", "Create account");
  check("registered and signed in: the gallery appears", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery"));

  // ---- gallery
  await waitFor("document.querySelectorAll('.tcard').length >= 1", "cards");
  const cards = await ev("[...document.querySelectorAll('.tcard')].map(a => ({ href: a.getAttribute('href'), title: a.querySelector('strong').innerText, meta: a.querySelector('.muted').innerText, desc: [...a.querySelectorAll('.small')].map(x => x.innerText).join(' | '), thumbClass: a.querySelector('.thumb').className, img: !!a.querySelector('.thumb img'), glyph: a.querySelector('.thumb span')?.innerText || null }))");
  console.log("  gallery cards: " + JSON.stringify(cards));
  check("the gallery shows exactly the two real-test templates (no mock templates)", cards.length === 2 && cards.map((c) => c.href).sort().join() === "#/create/drishyam_solo_01,#/create/duo_couch_talk_1");
  const duo = cards.find((c) => c.href.endsWith("duo_couch_talk_1")), solo = cards.find((c) => c.href.endsWith("drishyam_solo_01"));
  check("duo card: name, 'Two people', 5.8 s, portrait", duo?.title === "Private test: couch talk (two people)" && /^Two people · 5\.8 s · portrait$/.test(duo.meta));
  check("solo card: name, 'One person', 7.28 s, portrait", solo?.title === "Private test: movie scene (one person)" && /^One person · 7\.28 s · portrait$/.test(solo.meta));
  check("no preview_url exists, so both cards show the placeholder glyph (no broken image)", cards.every((c) => !c.img && c.glyph) && duo.thumbClass.includes("f2") && solo.thumbClass.includes("f1"), `glyphs ${cards.map((c) => c.glyph).join(" ")}`);
  check("the cards show the 'private technical test' descriptions", /Private technical test only/.test(duo.desc) && /Private technical test only/.test(solo.desc));
  check("no 'Developer test templates' section, and the order is duo then solo (catalog sort)", !(await text()).includes("Developer test templates") && cards[0].href.endsWith("duo_couch_talk_1"));
  await clickText("button", "One person");
  check("filter 'One person' shows only the solo template", await ev("(() => { const t=[...document.querySelectorAll('.tcard')].map(a=>a.getAttribute('href')); return t.length===1 && t[0].endsWith('drishyam_solo_01'); })()"));
  await clickText("button", "Two people");
  check("filter 'Two people' shows only the duo template", await ev("(() => { const t=[...document.querySelectorAll('.tcard')].map(a=>a.getAttribute('href')); return t.length===1 && t[0].endsWith('duo_couch_talk_1'); })()"));
  await clickText("button", "All");

  // ---- solo: select by clicking the card
  await click(`a.tcard[href$="drishyam_solo_01"]`);
  await waitFor("document.querySelector('input[type=file]')", "solo create screen");
  check("solo create screen: ONE photo slot, 'One person', 7.28 s", await ev("document.querySelectorAll('input[type=file]').length === 1") && /One person · 7\.28 s video/.test(await text()) && location_hash(await ev("location.hash")) === "#/create/drishyam_solo_01");
  await setFiles(0, SOLO_PHOTO);
  await waitFor("document.querySelector('.shot img')", "solo preview");
  await tickBoth(".slot");
  const soloSize = statSync(SOLO_PHOTO).size;                 // the app sends the chosen File itself (it clears the input after reading it), so the size on disk is the expected size
  await click("button.big");
  check("solo job screen opens (queued: no worker is running)", await waitFor("/#\\/job\\//.test(location.hash) && /(in line|Creating your video)/.test(document.body.innerText)", "solo job screen"));
  const soloReq = (await ev("window.__jobs"))[0];
  console.log("  solo request: " + JSON.stringify(soloReq));
  const soloKeys = soloReq.fields.map((f) => f[0]);
  check("solo payload: POST /v1/jobs with exactly template_id, age_confirmed, photo", soloReq.method === "POST" && soloKeys.join() === "template_id,age_confirmed,photo" && soloReq.fields[0][1] === "drishyam_solo_01" && soloReq.fields[1][1] === "true" && soloReq.fields[2][1].file === true);
  check("solo payload: the photo is the chosen file (same size), named photo.jpg", soloReq.fields[2][1].size === soloSize && soloReq.fields[2][1].name === "photo.jpg");
  const soloJobHash = await ev("location.hash");

  // ---- duo: select by URL like a deep link, then the slots
  await ev("location.hash = '#/'");
  await waitFor("document.querySelectorAll('.tcard').length === 2", "gallery again");
  await click(`a.tcard[href$="duo_couch_talk_1"]`);
  await waitFor("document.querySelectorAll('input[type=file]').length === 2", "duo create screen");
  const t = await text();
  check("duo create screen: TWO slots captioned 'Person on the left' / 'Person on the right'", /Person on the left/.test(t) && /Person on the right/.test(t) && /Two people · 5\.8 s video/.test(t));
  await setFiles(0, LEFT); await setFiles(1, RIGHT);
  await waitFor("document.querySelectorAll('.shot img').length === 2", "duo previews");
  const leftSize = statSync(LEFT).size, rightSize = statSync(RIGHT).size;
  check("the two chosen files differ (so the slot order can be proven)", leftSize !== rightSize, `left ${leftSize} B, right ${rightSize} B`);
  await tickBoth(".slot:nth-child(1)");
  await click("button.big");
  check("with only the LEFT person's statements ticked the message names the right person and nothing is sent", await ev("document.body.innerText.includes('Please tick both statements for') && !/#\/job\//.test(location.hash)"));
  await tickBoth(".slot:nth-child(2)");
  check("both ticks enable the button", await ev("!document.querySelector('button.big').disabled"));
  await click("button.big");
  check("duo job screen opens (queued)", await waitFor("/#\\/job\\//.test(location.hash) && location.hash !== " + JSON.stringify(soloJobHash) + " && /(in line|Creating your video)/.test(document.body.innerText)", "duo job screen"));
  const duoReq = (await ev("window.__jobs"))[1];
  console.log("  duo request: " + JSON.stringify(duoReq));
  check("duo payload: exactly template_id, age_confirmed, photo, age_confirmed_2, photo_2", duoReq.fields.map((f) => f[0]).join() === "template_id,age_confirmed,photo,age_confirmed_2,photo_2" && duoReq.fields[0][1] === "duo_couch_talk_1" && duoReq.fields[1][1] === "true" && duoReq.fields[3][1] === "true");
  check("duo payload: `photo` is the LEFT slot's file and `photo_2` the RIGHT slot's (sizes match), named photo.jpg / photo2.jpg", duoReq.fields[2][1].size === leftSize && duoReq.fields[4][1].size === rightSize && duoReq.fields[2][1].name === "photo.jpg" && duoReq.fields[4][1].name === "photo2.jpg");

  // ---- what the API says (token from the page's own session; never printed)
  const token = await ev("JSON.parse(localStorage.getItem('mytrend.session')).token");
  const get = async (p) => { const r = await fetch(API + p, { headers: { authorization: "Bearer " + token } }); return { status: r.status, body: await r.json() }; };
  const tpls = await get("/v1/templates");
  console.log("  GET /v1/templates -> " + tpls.status + " " + JSON.stringify(tpls.body));
  const list = await get("/v1/jobs");
  const jobs = (list.body.jobs || []).map((j) => ({ template_id: j.template_id, state: j.state, progress: j.progress, message: j.message }));
  console.log("  GET /v1/jobs -> " + list.status + " " + JSON.stringify(jobs));
  const ids = (tpls.body.templates || []).map((x) => x.id);
  check("API /v1/templates lists exactly the two ids with faces 2 / 1 and the duo slot labels", tpls.status === 200 && ids.join() === "duo_couch_talk_1,drishyam_solo_01" && tpls.body.templates[0].faces === 2 && tpls.body.templates[1].faces === 1
    && tpls.body.templates[0].slot_labels?.join() === "Person on the left,Person on the right" && tpls.body.templates.every((x) => x.preview_url === null));
  check("API accepted both jobs: queued, with the right template ids", list.status === 200 && jobs.length === 2 && jobs.some((j) => j.template_id === "drishyam_solo_01" && j.state === "queued") && jobs.some((j) => j.template_id === "duo_couch_talk_1" && j.state === "queued"));
  check("no uncaught page errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`\n${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("e2e aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }

function location_hash(h) { return typeof h === "string" ? h.split("?")[0] : h; }
