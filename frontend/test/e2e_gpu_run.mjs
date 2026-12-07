// Drives the FIRST REAL GPU TEST through the real frontend in a real headless Edge/Chrome: one SOLO job, then one DUO job, each with the given photo file(s); waits for the finished video, checks that it
// plays, downloads it through the signed link into out/pod_session/results/ and records its SHA-256 and the time each job took. It only automates what a person would click; it starts nothing on
// RunPod (the worker and the approved Pod do the work). Stops at the first failure and prints the app's own message.
// usage: node test/e2e_gpu_run.mjs
// env (all optional): APP_URL (http://localhost:5173/), SOLO_ID (drishyam_solo_01), DUO_ID (duo_couch_talk_1), SOLO_PHOTO (selfies/consent/P002_virat.jpg), LEFT_PHOTO (P002_virat.jpg), RIGHT_PHOTO (P003_rohit.jpg),
//      JOB_WAIT_MS (480000), RESULT_DIR (out/pod_session/results), DEBUG_PORT (9366), BROWSER
//      SOLO_IDS (comma list of solo template ids run one after the other with the same photo, for the enhancer variant test; default: just SOLO_ID), SKIP_DUO=1 (do not run the duo job)
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const REPO = path.resolve(import.meta.dirname, "..", "..");
const APP = process.env.APP_URL || "http://localhost:5173/";
const SOLO_ID = process.env.SOLO_ID || "drishyam_solo_01", DUO_ID = process.env.DUO_ID || "duo_couch_talk_1";
const photo = (v, d) => path.resolve(process.env[v] || path.join(REPO, "selfies", "consent", d));
const SOLO_PHOTO = photo("SOLO_PHOTO", "P002_virat.jpg"), LEFT_PHOTO = photo("LEFT_PHOTO", "P002_virat.jpg"), RIGHT_PHOTO = photo("RIGHT_PHOTO", "P003_rohit.jpg");
const SOLO_IDS = (process.env.SOLO_IDS || SOLO_ID).split(",").map((x) => x.trim()).filter(Boolean), SKIP_DUO = process.env.SKIP_DUO === "1";
const WAIT = Number(process.env.JOB_WAIT_MS || 480000);
const RESULT_DIR = path.resolve(process.env.RESULT_DIR || path.join(REPO, "out", "pod_session", "results"));
const debugPort = Number(process.env.DEBUG_PORT || 9366);
const candidates = [process.env.BROWSER, "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean);
const browserPath = candidates.find((p) => existsSync(p));
if (!browserPath) { console.error("No Edge/Chrome found. Set BROWSER=<path>."); process.exit(2); }
for (const f of [SOLO_PHOTO, LEFT_PHOTO, RIGHT_PHOTO]) if (!existsSync(f)) { console.error("photo not found: " + f); process.exit(2); }
if (statSync(LEFT_PHOTO).size === statSync(RIGHT_PHOTO).size && createHash("sha256").update(readBytes(LEFT_PHOTO)).digest("hex") === createHash("sha256").update(readBytes(RIGHT_PHOTO)).digest("hex")) { console.error("the left and right photos are the same file"); process.exit(2); }
import { readFileSync } from "node:fs";
function readBytes(p) { return readFileSync(p); }

const tmp = mkdtempSync(path.join(tmpdir(), "mytrend-gpu-run-"));
mkdirSync(RESULT_DIR, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = spawn(browserPath, ["--headless=new", "--disable-gpu", "--no-first-run", "--autoplay-policy=no-user-gesture-required", `--user-data-dir=${path.join(tmp, "profile")}`, `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*", "--window-size=1100,900", "about:blank"], { stdio: "ignore" });
const results = [];
const check = (name, ok, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  " + extra : ""}`); return ok; };
let code = 1;
try {
  let up = false;
  for (let i = 0; i < 60 && !up; i++) { try { up = (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).ok; } catch { await sleep(500); } }
  if (!up) throw new Error("the browser did not start");
  const target = await (await fetch(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(APP)}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error("DevTools connection failed")); });
  let id = 0; const waiting = new Map(); const pageErrors = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && waiting.has(d.id)) { waiting.get(d.id)(d); waiting.delete(d.id); } else if (d.method === "Runtime.exceptionThrown") pageErrors.push(d.params.exceptionDetails.text + " " + (d.params.exceptionDetails.exception?.description || "").slice(0, 200)); };
  const cdp = (method, params = {}) => new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); setTimeout(() => { if (waiting.has(i)) { waiting.delete(i); res({ result: { error: "cdp timeout " + method } }); } }, 20000); });
  const ev = async (expression) => { const r = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); if (r.result?.exceptionDetails) throw new Error("page error: " + JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result?.result?.value; };
  const waitFor = async (expr, label, ms = 30000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await ev(`!!(${expr})`)) return true; } catch { /* page navigating */ } await sleep(500); } console.log(`  (timeout waiting for: ${label})`); return false; };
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

  // ---- local dev account
  const email = `gpu-${Date.now()}@example.com`, pw = "gpu-test-password-1";
  await waitFor("document.querySelector('form')", "auth form");
  await clickText("button", "Create an account");
  await typeInto("input[type=email]", email); await typeInto("input[type=password]", pw);
  await click("input[type=checkbox]"); await clickText("button", "Create account");
  if (!check("signed in", await waitFor("document.body.innerText.includes('Choose a trend')", "gallery"))) throw new Error("not signed in");
  check("the real-mode frontend does not show the demo wording", !(await text()).includes("Demo mode"));

  // ---- one job: open the template, choose the file(s), tick, create, wait for the video, play it, download it
  async function runJob(label, templateId, files, outName) {
    await ev(`location.hash = '#/create/${templateId}'`);
    await waitFor(`document.querySelectorAll('input[type=file]').length === ${files.length}`, label + " create screen");
    for (let i = 0; i < files.length; i++) await setFiles(i, files[i]);
    await waitFor(`document.querySelectorAll('.shot img').length === ${files.length}`, label + " previews");
    for (let i = 1; i <= files.length; i++) await tickBoth(`.slot:nth-child(${i})`);
    if (!check(`${label}: button enabled with ${files.length} photo(s) and ${files.length} 18+ tick(s)`, await ev("!document.querySelector('button.big').disabled"))) return false;
    const t0 = Date.now();
    await click("button.big");
    if (!check(`${label}: job screen opened`, await waitFor("/#\\/job\\//.test(location.hash)", label + " job screen", 60000))) { console.log("  page says: " + JSON.stringify((await text()).slice(0, 300))); return false; }
    const jobHash = await ev("location.hash");
    let last = "";
    const end = Date.now() + WAIT;
    while (Date.now() < end) {
      const done = await ev("!!(document.querySelector('video') && document.querySelector('a[download]'))");
      const failed = await ev("/couldn't make this video/.test(document.body.innerText)");
      const state = await ev("(() => { const p=document.querySelector('progress[aria-label=\"Video progress\"]'); const h=document.querySelector('h1'); return (h?h.innerText:'') + (p ? ' ' + p.value + '%' : ''); })()");
      if (state !== last) { console.log(`  [${((Date.now() - t0) / 1000).toFixed(0)} s] ${label}: ${state}`); last = state; }
      if (done) break;
      if (failed) { console.log(`  ${label} FAILED, the app says: ` + JSON.stringify((await text()).split("\n").filter((l) => l.trim()).slice(0, 6).join(" | "))); return check(`${label}: finished`, false); }
      await sleep(1500);
    }
    const seconds = (Date.now() - t0) / 1000;
    if (!check(`${label}: video ready`, await ev("!!(document.querySelector('video') && document.querySelector('a[download]'))"), `${seconds.toFixed(0)} s from Create to video`)) return false;
    const media = await ev("(async () => { const v=document.querySelector('video'); await new Promise(r=>{ if (v.readyState>=1) r(); else v.addEventListener('loadedmetadata', r, {once:true}); setTimeout(r, 10000); }); return { dur: v.duration, w: v.videoWidth, h: v.videoHeight, link: document.querySelector('a[download]').href }; })()");
    check(`${label}: plays in a real <video>`, media.dur > 0 && media.w > 0, `${media.w}x${media.h}, ${media.dur.toFixed(2)} s`);
    const res = await fetch(media.link);
    const bytes = Buffer.from(await res.arrayBuffer());
    const file = path.join(RESULT_DIR, outName);
    writeFileSync(file, bytes);
    const sha = createHash("sha256").update(bytes).digest("hex");
    check(`${label}: downloaded through the signed link`, res.status === 200 && bytes.length > 1000 && /video\/mp4/.test(res.headers.get("content-type") || ""), `${bytes.length} bytes, sha256 ${sha.slice(0, 16)}..., saved ${path.relative(REPO, file)}`);
    check(`${label}: finished screen is not the demo`, !(await text()).includes("Demo mode"));
    return { hash: jobHash, seconds, sha };
  }
  const soloResults = [];
  for (const sid of SOLO_IDS) {                                          // one job per id, strictly one after the other (the worker renders one job at a time)
    const r = await runJob(SOLO_IDS.length > 1 ? "SOLO " + sid : "SOLO", sid, [SOLO_PHOTO], "solo_" + sid + ".mp4");
    if (!r) throw new Error(`the solo job ${sid} did not complete; stopping before anything else is started`);
    soloResults.push({ id: sid, ...r });
  }
  let duo = null;
  if (!SKIP_DUO) {
    duo = await runJob("DUO", DUO_ID, [LEFT_PHOTO, RIGHT_PHOTO], "duo_" + DUO_ID + ".mp4");
    if (!duo) throw new Error("the duo job did not complete");
  }
  console.log("\nsummary (Create to video, including the SSH transfers):");
  for (const r of soloResults) console.log(`  solo ${r.id}: ${r.seconds.toFixed(0)} s, sha256 ${r.sha.slice(0, 16)}...`);
  if (duo) console.log(`  duo ${DUO_ID}: ${duo.seconds.toFixed(0)} s, sha256 ${duo.sha.slice(0, 16)}...`);
  check("no uncaught page errors", pageErrors.length === 0, pageErrors.slice(0, 2).join(" | "));
  ws.close();
  const failedCount = results.filter((x) => !x).length;
  console.log(`${results.length - failedCount}/${results.length} checks passed`);
  code = failedCount === 0 ? 0 : 1;
} catch (e) { console.error("run aborted:", e.message); }
finally { browser.kill(); await sleep(500); try { rmSync(tmp, { recursive: true, force: true }); } catch { /* browser may still hold files */ } process.exit(code); }
