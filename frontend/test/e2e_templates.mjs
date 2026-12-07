// End-to-end check of TEMPLATE SELECTION and the whole USER JOURNEY with SIMULATED rendering, in a REAL headless Edge/Chrome, against the owner's localhost servers: the frontend (default :5173) and the API started with
// `npm run dev:local-templates` (default :8787). No account is created (a session token is injected); only synthetic gradient images are uploaded; nothing real is rendered: the result is the SAMPLE CLIP. DEBUG_PORT default 9347.
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { deflateSync } from "node:zlib";

const APP = process.env.APP_URL || "http://localhost:5173/";
const debugPort = Number(process.env.DEBUG_PORT || 9347);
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

  const API = (process.env.API_URL || "http://localhost:8787").replace(/\/+$/, "");
  const webDir = path.resolve(import.meta.dirname, "..", "..", "web"), repoDir = path.resolve(webDir, "..");
  const mint = spawnSync(process.execPath, ["--env-file=.env.local", "scripts/mint-dev-token.mjs", "templates-e2e-" + Date.now(), "--no-check"], { cwd: webDir, encoding: "utf8" });
  const token = (mint.stdout || "").trim().split("\n").pop();
  if (!/^[\w-]+\.[\w-]+\.[\w-]+$/.test(token)) throw new Error("could not mint a token (web/.env.local missing?)");
  const sampleSha = createHash("sha256").update(readFileSync(path.join(repoDir, "docs", "API_HANDOFF", "mock_server", "sample_mock_video.mp4"))).digest("hex");
  const api = async (method, p) => { const r = await fetch(API + p, { method, headers: { Authorization: "Bearer " + token } }); const t = await r.text(); let j = null; try { j = JSON.parse(t); } catch {} return { status: r.status, json: j }; };

  // ---- 0. what the API serves and what the overlay says (no browser yet)
  const served = (await api("GET", "/v1/templates")).json.templates;
  const MAIN = ["m3_ironman_labelled", "duo_couch_talk_1", "drishyam_solo_01", "mock_solo_1", "mock_solo_2", "mock_duo_1"], DEV = ["mock_fail_no_face", "mock_fail_duo", "mock_fail_service"];
  check("the API serves the 9 templates of the local overlay (6 selectable, including m3_ironman_labelled, + 3 developer tests)", JSON.stringify(served.map((t) => t.id).sort()) === JSON.stringify([...MAIN, ...DEV].sort()), served.map((t) => t.id).join(","));
  const byId = Object.fromEntries(served.map((t) => [t.id, t]));
  const ov = path.join(repoDir, "out", "local_templates");
  const ovReg = JSON.parse(readFileSync(path.join(ov, "api_registry.json"), "utf8")), ovCat = JSON.parse(readFileSync(path.join(ov, "api_catalog.json"), "utf8"));
  const RESTRICTED = /third.?party|private technical test|technical testing only|not for (public|commercial)|never public/i;
  check("restricted-footage metadata is preserved in the overlay: all three private entries carry the restriction note, their catalog text says 'Private technical test only', nothing was made public", ["m3_ironman_labelled", "drishyam_solo_01", "duo_couch_talk_1"].every((id) => RESTRICTED.test(ovReg.templates.find((t) => t.id === id).note || "") && /Private technical test only/.test(ovCat.templates[id].description) && !ovCat.templates[id].preview_url));

  // ---- 1. open localhost, view templates
  await ev(`localStorage.setItem('mytrend.session', JSON.stringify({ token: ${JSON.stringify(token)}, expiresAt: Math.floor(Date.now()/1000)+3600, email: 'templates-e2e@example.invalid' })); location.hash = '#/'; location.reload(); true`);
  check("localhost opens on the template gallery for a signed-in session", await waitFor("document.querySelectorAll('.tcard').length >= 5 && /Choose a trend/.test(document.body.innerText)", "gallery"));
  const ids = (sel) => ev(`[...document.querySelectorAll(${JSON.stringify(sel)})].map(a => decodeURIComponent(a.getAttribute('href').split('/').pop()))`);
  const mainIds = await ids(".tcard:not(details *)"), devIds = await ids("details.dev .tcard");
  check("the main gallery shows exactly the 6 templates and the developer panel exactly the 3 test templates (isolated, collapsed)", JSON.stringify([...mainIds].sort()) === JSON.stringify([...MAIN].sort()) && JSON.stringify([...devIds].sort()) === JSON.stringify([...DEV].sort()) && (await ev("document.querySelector('details.dev').open === false")), `main=${mainIds.join(",")} dev=${devIds.join(",")}`);
  check("the private cards state that they are private technical tests (restricted footage is labelled in the UI)", await ev("[...document.querySelectorAll('.tcard:not(details *)')].filter(a => /Private test:/.test(a.innerText)).every(a => /Private technical test only/.test(a.innerText)) && [...document.querySelectorAll('.tcard')].filter(a => /Private test:/.test(a.innerText)).length === 3"));
  check("the filters work: 'Two people' shows the 2 duo templates, 'One person' the 4 solo ones", await (async () => { await clickText("button", "Two people"); const two = (await ids(".tcard:not(details *)")).sort().join(); await clickText("button", "One person"); const one = (await ids(".tcard:not(details *)")).sort().join(); await clickText("button", "All"); return two === "duo_couch_talk_1,mock_duo_1" && one === "drishyam_solo_01,m3_ironman_labelled,mock_solo_1,mock_solo_2"; })());

  // ---- 2. every main template can be selected and its id reaches the job-creation request (the request is BLOCKED here: no job is created)
  const hook = (block) => ev(`(() => { window.__sent = []; window.__block = ${block};
    if (!window.__hooked) { window.__hooked = true;
      const send = XMLHttpRequest.prototype.send; XMLHttpRequest.prototype.send = function (b) { if (b instanceof FormData) { window.__sent.push({ via: 'xhr', tid: b.get('template_id'), age: b.get('age_confirmed'), age2: b.get('age_confirmed_2'), photo: b.get('photo') instanceof Blob, photo2: b.get('photo_2') instanceof Blob }); if (window.__block) { this.abort(); return; } } return send.apply(this, arguments); };
      const f = window.fetch; window.fetch = function (u, i) { if (i && i.body instanceof FormData) { const b = i.body; window.__sent.push({ via: 'fetch', tid: b.get('template_id'), age: b.get('age_confirmed'), age2: b.get('age_confirmed_2'), photo: b.get('photo') instanceof Blob, photo2: b.get('photo_2') instanceof Blob }); if (window.__block) return Promise.reject(new DOMException('blocked', 'AbortError')); } return f.apply(this, arguments); }; }
    return true; })()`);
  const prepare = async (id) => {                                                    // select the card, give the photos and the 18+ ticks, return the template facts shown
    await click(`a.tcard[href$="#/create/${id}"]`);
    const faces = byId[id].faces;
    const ok = await waitFor(`location.hash === '#/create/${id}' && document.querySelectorAll('input[type=file]').length === ${faces} && document.querySelector('h1')`, "create " + id);
    const shown = await ev("document.querySelector('h1').innerText");
    await setFiles(0, P1); if (faces === 2) await setFiles(1, P2);
    await waitFor(`document.querySelectorAll('.shot img').length === ${faces}`, "previews " + id);
    for (let n = 1; n <= faces; n++) await tickBoth(`.slot:nth-child(${n})`);
    return { ok, shown, ready: await ev("!document.querySelector('button.big').disabled") };
  };
  for (const id of MAIN) {
    await ev("location.hash = '#/'"); await waitFor("document.querySelectorAll('.tcard').length >= 5", "gallery again");
    const faces = byId[id].faces;
    const pre = await prepare(id);
    await hook(true); await click("button.big");
    await waitFor("window.__sent.length >= 1", "request for " + id, 10000);
    const sent = (await ev("window.__sent"))[0] ?? {};
    check(`select ${id}: opens its create screen (title "${byId[id].title}", ${faces} photo slot${faces > 1 ? "s" : ""}) and the request carries template_id=${id}, age_confirmed=true${faces === 2 ? ", age_confirmed_2=true, two photos" : ", one photo"}`,
      pre.ok && pre.shown === byId[id].title && pre.ready && sent.tid === id && sent.age === "true" && sent.photo === true && (faces === 2 ? sent.age2 === "true" && sent.photo2 === true : sent.age2 === null && sent.photo2 === false), JSON.stringify(sent));
  }
  const jobsAfterBlocked = (await api("GET", "/v1/jobs")).json.jobs.length;
  check("blocked requests created no job (selection test only)", jobsAfterBlocked === 0, String(jobsAfterBlocked));

  // ---- 3. the user journey with SIMULATED rendering: select, upload a permitted (synthetic) image, submit, poll, view, download
  async function journey(id, label) {
    await ev("location.hash = '#/'"); await waitFor("document.querySelectorAll('.tcard').length >= 5", "gallery for " + label);
    const pre = await prepare(id); await hook(false);
    const jobsBefore = (await api("GET", "/v1/jobs")).json.jobs.length;
    await click("button.big");
    check(`${label}: submit -> the job screen opens and shows progress (polling the job status)`, await waitFor("/#\\/job\\//.test(location.hash) && /(in line|Creating your video)/.test(document.body.innerText) && !!document.querySelector('progress')", "job screen " + id, 20000));
    const sent = (await ev("window.__sent"))[0] ?? {};
    const jobId = (await ev("location.hash")).split("/").pop();
    const seen = new Set(); const t0 = Date.now();
    while (Date.now() - t0 < 60000) { const j = (await api("GET", "/v1/jobs/" + jobId)).json; if (j) seen.add(j.state); if (j && (j.state === "completed" || j.state === "failed")) break; await sleep(700); }
    check(`${label}: the job goes ${[...seen].join(" > ")} and ends completed; the server's job has template_id=${id} (what the request carried)`, seen.has("completed") && sent.tid === id && (await api("GET", "/v1/jobs/" + jobId)).json.template_id === id && (await api("GET", "/v1/jobs")).json.jobs.length === jobsBefore + 1);
    check(`${label}: the result screen shows the video and a Download link`, await waitFor("document.querySelector('video') && document.querySelector('a[download]')", "result " + id, 30000));
    const href = await ev("document.querySelector('a[download]').href");
    const dl = await fetch(href); const body = Buffer.from(await dl.arrayBuffer());
    check(`${label}: the download is the SAMPLE CLIP (video/mp4, SHA-256 equals docs/API_HANDOFF/mock_server/sample_mock_video.mp4): simulated, not a face swap`, dl.status === 200 && dl.headers.get("content-type") === "video/mp4" && createHash("sha256").update(body).digest("hex") === sampleSha, `${dl.status} ${body.length} bytes`);
    check(`${label}: the screen says it is a demo (a sample clip, not made from the photo)`, await ev("/Demo mode: this is a sample clip, not a video made from your photo/.test(document.body.innerText) && !!document.querySelector('[role=note]')"));
    return jobId;
  }
  await journey("drishyam_solo_01", "SOLO (private template)");
  await journey("duo_couch_talk_1", "DUO (private template)");
  await journey("m3_ironman_labelled", "SOLO (M3 close-up, the template chosen for the real test)");
  await ev("location.hash = '#/history'"); await waitFor("document.querySelectorAll('.history li').length >= 3", "history");
  check("My videos lists the three jobs under their template titles", await ev("(() => { const t = document.body.innerText; return /Private test: movie scene/.test(t) && /Private test: couch talk/.test(t) && /Private test: close-up scene/.test(t); })()"));

  // ---- 4. the developer-only test templates stay isolated and work only when opened on purpose
  await ev("location.hash = '#/'"); await waitFor("document.querySelectorAll('.tcard').length >= 5", "gallery for dev");
  await click("details.dev summary");
  check("opening the developer panel reveals the 3 test templates; the main grid is unchanged", (await waitFor("document.querySelector('details.dev').open", "dev open")) && JSON.stringify((await ids(".tcard:not(details *)")).sort()) === JSON.stringify([...MAIN].sort()));
  await click(`a.tcard[href$="#/create/mock_fail_no_face"]`); await waitFor("location.hash === '#/create/mock_fail_no_face' && document.querySelector('input[type=file]')", "dev create");
  await setFiles(0, P3); await waitFor("document.querySelector('.shot img')", "dev preview"); await tickBoth(".slot"); await hook(false); await click("button.big");
  check("a developer test template runs end to end and ends FAILED with the photo message (simulated failure, as designed)", await waitFor("/couldn't make this video/.test(document.body.innerText)", "dev failure", 60000) && (await ev("window.__sent[0]?.tid")) === "mock_fail_no_face");

  // ---- 5. clean up this test's jobs (the in-memory store of a dev API; no other user's data is touched) and report
  const del = await api("DELETE", "/v1/jobs");
  check("the test's jobs were deleted again (delete all my videos)", del.status === 200 && (await api("GET", "/v1/jobs")).json.jobs.length === 0, JSON.stringify(del.json));
  check("no uncaught page errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`\n${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("e2e aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }
