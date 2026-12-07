// Smoke test of the RUNNING Docker Compose stack (infra/compose, docs/COMPOSE.md): the complete MOCK generation workflow through every service. Local and free; nothing leaves this computer.
//   node infra/compose/mytrend.mjs up      then      node infra/compose/mytrend.mjs smoke [--down] [--no-persistence]        (or: cd web; npm run compose:smoke -- --down)
// Covers: all five services healthy; the API, its docs and the PRIVATE storage stand-in; the frontend and its local dev sign-in (register, login, wrong password); authentication against the
// API with that token; solo and duo generation through PostgreSQL -> worker -> storage -> signed download (bytes equal the sample clip, Range works, the uploaded photos are gone afterwards);
// failed jobs (photo and service side); history; video-only delete (link 410, job stays), job delete, delete-all (409 while a job runs); and persistence: after `down` + `up` the database,
// the stored video and the test account are still there. Synthetic images only (gradients, no person). Secrets are read from infra/compose/.env and never printed.
import { spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { HeadObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { deflateSync } from "node:zlib";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const composeDir = path.join(repo, "infra", "compose");
const argv = process.argv.slice(2);
const flag = (n) => argv.includes(n);
const envPath = path.join(composeDir, ".env");
if (!existsSync(envPath)) { console.error("infra/compose/.env not found: start the stack first (node infra/compose/mytrend.mjs up)."); process.exit(2); }
const E = Object.fromEntries(readFileSync(envPath, "utf8").split(/\r?\n/).filter((l) => l && !l.startsWith("#") && l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]));
const API = `http://localhost:${E.API_PORT}`, APP = `http://localhost:${E.FRONTEND_PORT}`, S3 = `http://localhost:${E.S3_PORT}`;
const SECRETS = [E.DB_ADMIN_PASSWORD, E.MYTREND_API_PASSWORD, E.MYTREND_WORKER_PASSWORD, E.AUTH_JWT_SECRET, E.S3_SECRET_ACCESS_KEY, E.S3_ACCESS_KEY_ID].filter(Boolean);
const redact = (t) => SECRETS.reduce((x, v) => x.split(v).join("***"), String(t));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sampleSha = createHash("sha256").update(readFileSync(path.join(repo, "docs", "API_HANDOFF", "mock_server", "sample_mock_video.mp4"))).digest("hex");

const results = [];
async function check(name, fn) {
  const t0 = Date.now(); let ok = false, note = "";
  try { const r = await fn(); ok = r === true || (r && r.ok === true); note = r && r.note ? r.note : ""; } catch (e) { note = redact(e?.message ?? e); }
  results.push(ok);
  console.log(redact(`${ok ? "PASS" : "FAIL"}  ${name.padEnd(100)} ${String(Date.now() - t0).padStart(6)} ms${ok ? (note ? "  " + note : "") : "   <- " + (note || "failed")}`));
  return ok;
}

// ---- synthetic photos (gradients: never a person)
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function png(seed, w = 300, h = 300) {
  const rows = []; for (let y = 0; y < h; y++) { const r = Buffer.alloc(1 + w * 3); for (let x = 0; x < w * 3; x++) r[1 + x] = (x + y + seed) & 255; rows.push(r); }
  const ch = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(h, 4); ih[8] = 8; ih[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), ch("IHDR", ih), ch("IDAT", deflateSync(Buffer.concat(rows))), ch("IEND", Buffer.alloc(0))]);
}
let seed = Math.floor(Math.random() * 200);
const photo = () => new Blob([new Uint8Array(png((seed += 37)))], { type: "image/png" });

// ---- HTTP helpers
let token = "";
const call = async (method, p, { body, headers = {}, auth = true } = {}) => {
  const r = await fetch(API + p, { method, body, headers: { ...(auth && token ? { Authorization: "Bearer " + token } : {}), ...headers }, signal: AbortSignal.timeout(30000) });
  const text = await r.text(); let json = null; try { json = JSON.parse(text); } catch { /* not JSON */ }
  return { status: r.status, json, text, headers: r.headers };
};
const submit = (template, { duo = false } = {}) => {
  const fd = new FormData(); fd.append("template_id", template); fd.append("age_confirmed", "true"); fd.append("photo", photo(), "photo.png");
  if (duo) { fd.append("age_confirmed_2", "true"); fd.append("photo_2", photo(), "photo2.png"); }
  return call("POST", "/v1/jobs", { body: fd });
};
async function waitJob(id, ms = 90000) {
  const end = Date.now() + ms; let j;
  while (Date.now() < end) { j = (await call("GET", `/v1/jobs/${id}`)).json; if (j && (j.state === "completed" || j.state === "failed")) return j; await sleep(700); }
  throw new Error(`job did not finish in ${ms / 1000} s (last state ${j?.state})`);
}
const compose = (args, o = {}) => spawnSync("docker", ["compose", ...args], { cwd: composeDir, encoding: "utf8", ...o });
const s3 = new S3Client({ region: "auto", endpoint: S3, forcePathStyle: true, credentials: { accessKeyId: E.S3_ACCESS_KEY_ID, secretAccessKey: E.S3_SECRET_ACCESS_KEY }, requestChecksumCalculation: "WHEN_REQUIRED", responseChecksumValidation: "WHEN_REQUIRED" });
const objectStatus = async (key) => { try { await s3.send(new HeadObjectCommand({ Bucket: "mytrend-local", Key: key })); return 200; } catch (e) { return e?.$metadata?.httpStatusCode ?? 0; } };

let exitCode = 1;
try {
  // ------------------------------------------------------------------ services
  await check("all five services are running and healthy (db, s3, api, worker, frontend)", async () => {
    const r = compose(["ps", "-a", "--format", "json"]);
    const rows = r.stdout.trim().split("\n").filter(Boolean).map((l) => JSON.parse(l));
    const want = ["db", "s3", "api", "worker", "frontend"];
    const bad = want.filter((s) => { const x = rows.find((y) => y.Service === s); return !x || x.State !== "running" || x.Health !== "healthy"; });
    return bad.length === 0 ? true : { ok: false, note: "not healthy: " + bad.join(", ") };
  });
  await check("API: GET /v1/health -> 200 {status: ok}; /v1/openapi.yaml and /v1/docs are served", async () => {
    const h = await call("GET", "/v1/health", { auth: false }), o = await call("GET", "/v1/openapi.yaml", { auth: false }), d = await call("GET", "/v1/docs", { auth: false });
    return h.status === 200 && h.json?.status === "ok" && o.status === 200 && d.status === 200;
  });
  await check("storage stand-in is PRIVATE: an anonymous request is refused (403) and the API's address is the storage address", async () => {
    const a = await fetch(`${S3}/mytrend-local/uploads/x.png`), b = await fetch(`${S3}/mytrend-local?list-type=2`);
    return a.status === 403 && b.status === 403;
  });
  // ------------------------------------------------------------------ frontend + dev sign-in
  const email = `smoke-${randomBytes(4).toString("hex")}@example.com`, pw = "smoke-" + randomBytes(6).toString("hex");
  await check("frontend: the app is served (HTML with the React root) at the published port", async () => { const r = await fetch(APP + "/"); const t = await r.text(); return r.status === 200 && t.includes('id="root"'); });
  const authPost = (kind, body) => fetch(`${APP}/dev-auth/${kind}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  await check("frontend dev sign-in: register (18+ required), login, wrong password refused; the token is a JWT", async () => {
    const noAge = await authPost("register", { email, password: pw, adult18: false });
    const reg = await authPost("register", { email, password: pw, adult18: true }); const rj = await reg.json();
    const login = await authPost("login", { email, password: pw }); const lj = await login.json();
    const bad = await authPost("login", { email, password: "wrong-password" });
    token = lj.token;
    return noAge.status === 400 && reg.status === 200 && login.status === 200 && bad.status === 401 && /^[\w-]+\.[\w-]+\.[\w-]+$/.test(String(token)) && rj.token ? true : { ok: false, note: `${noAge.status}/${reg.status}/${login.status}/${bad.status}` };
  });
  await check("API accepts that token and refuses none or garbage: GET /v1/templates 200 (6 demo templates) / 401 / 401", async () => {
    const ok = await call("GET", "/v1/templates"), none = await call("GET", "/v1/templates", { auth: false }), bad = await call("GET", "/v1/templates", { auth: false, headers: { Authorization: "Bearer garbage" } });
    const ids = (ok.json?.templates ?? []).map((t) => t.id).sort();
    return ok.status === 200 && none.status === 401 && bad.status === 401 && ids.join() === "demo_duo_1,demo_fail_duo,demo_fail_no_face,demo_fail_service,demo_solo_1,demo_solo_2" ? true : { ok: false, note: `${ok.status}/${none.status}/${bad.status} ids=${ids.join(",")}` };
  });

  // ------------------------------------------------------------------ solo
  let soloId = "";
  await check("SOLO: create (202) -> queued/processing -> completed through PostgreSQL, the mock worker and the storage stand-in", async () => {
    const c = await submit("demo_solo_1"); soloId = c.json?.job?.job_id;
    if (c.status !== 202 || !/^[0-9a-f]{24}$/.test(soloId)) return { ok: false, note: `create ${c.status} ${c.text.slice(0, 80)}` };
    const states = new Set([c.json.job.state]); const end = Date.now() + 60000; let j;
    while (Date.now() < end) { j = (await call("GET", `/v1/jobs/${soloId}`)).json; states.add(j.state); if (j.state === "completed" || j.state === "failed") break; await sleep(500); }
    return j.state === "completed" && j.progress === 100 && typeof j.video_expires_at === "number" ? { ok: true, note: `states seen: ${[...states].join(" > ")}` } : { ok: false, note: `final ${j.state} ${j.message}` };
  });
  await check("SOLO: the signed link points at the published storage address and downloads the exact sample clip (video/mp4, SHA-256 equal); Range answers 206", async () => {
    const l = await call("GET", `/v1/jobs/${soloId}/video`);
    if (l.status !== 200 || !String(l.json.download_url).startsWith(S3 + "/mytrend-local/outputs/")) return { ok: false, note: `link ${l.status} ${String(l.json?.download_url).slice(0, 40)}` };
    const v = await fetch(l.json.download_url); const body = Buffer.from(await v.arrayBuffer());
    const part = await fetch(l.json.download_url, { headers: { range: "bytes=0-99" } });
    return v.status === 200 && v.headers.get("content-type") === "video/mp4" && createHash("sha256").update(body).digest("hex") === sampleSha && part.status === 206 && (await part.arrayBuffer()).byteLength === 100 ? { ok: true, note: `${body.length} bytes` } : { ok: false, note: `status ${v.status} type ${v.headers.get("content-type")} range ${part.status}` };
  });
  await check("SOLO: the uploaded photo was deleted by the worker after the job (privacy), the output exists in storage", async () => {
    const photoKeys = await Promise.all([objectStatus(`uploads/${soloId}.png`), objectStatus(`uploads/${soloId}.jpg`)]);
    return photoKeys.every((s) => s === 404) && (await objectStatus(`outputs/${soloId}.mp4`)) === 200 ? true : { ok: false, note: `photo statuses ${photoKeys.join("/")}` };
  });
  await check("history lists the completed job with video_expires_at (the retention period announced to the app)", async () => {
    const h = await call("GET", "/v1/jobs"); const j = h.json?.jobs?.find((x) => x.job_id === soloId);
    return h.status === 200 && j?.state === "completed" && j.video_expires_at > Date.now() / 1000 ? true : { ok: false, note: JSON.stringify(j) };
  });

  // ------------------------------------------------------------------ duo
  let duoId = "";
  await check("DUO: two photos, two 18+ confirmations -> completed; the second photo is deleted too; the video downloads", async () => {
    const c = await submit("demo_duo_1", { duo: true }); duoId = c.json?.job?.job_id;
    if (c.status !== 202) return { ok: false, note: `create ${c.status} ${c.text.slice(0, 100)}` };
    const j = await waitJob(duoId, 60000); if (j.state !== "completed") return { ok: false, note: `final ${j.state} ${j.message}` };
    const l = await call("GET", `/v1/jobs/${duoId}/video`); const v = await fetch(l.json.download_url);
    const gone = await Promise.all([objectStatus(`uploads/${duoId}.png`), objectStatus(`uploads/${duoId}_2.png`)]);
    return v.status === 200 && gone.every((s) => s === 404) ? true : { ok: false, note: `video ${v.status} photos ${gone.join("/")}` };
  });

  // ------------------------------------------------------------------ failures
  await check("FAILED jobs end with the fixed user-safe messages: no face (photo), second photo (photo), our side (service, can_retry)", async () => {
    const out = [];
    for (const [tpl, duo] of [["demo_fail_no_face", false], ["demo_fail_duo", true], ["demo_fail_service", false]]) {
      const c = await submit(tpl, { duo }); if (c.status !== 202) return { ok: false, note: `${tpl} create ${c.status}` };
      const j = await waitJob(c.json.job.job_id, 120000); out.push(`${j.state}/${j.category}/${j.can_retry}/${j.message.slice(0, 22)}`);
      await call("DELETE", `/v1/jobs/${j.job_id}`);
    }
    return out[0].startsWith("failed/photo/true/We couldn't find a") && out[1].startsWith("failed/photo/true/We couldn't find a") && out[2].startsWith("failed/service/true/We couldn't create") ? { ok: true, note: "3 failed as designed" } : { ok: false, note: out.join(" | ") };
  });

  // ------------------------------------------------------------------ deletion
  await check("DELETE video only: 204, the job stays completed in history, its link is 410, a repeat is 204; then DELETE job: 204 and the job is 404", async () => {
    const a = await call("DELETE", `/v1/jobs/${soloId}/video`), link = await call("GET", `/v1/jobs/${soloId}/video`), st = await call("GET", `/v1/jobs/${soloId}`), again = await call("DELETE", `/v1/jobs/${soloId}/video`);
    const gone = (await objectStatus(`outputs/${soloId}.mp4`)) === 404;
    const del = await call("DELETE", `/v1/jobs/${soloId}`), after = await call("GET", `/v1/jobs/${soloId}`);
    return a.status === 204 && a.text === "" && link.status === 410 && st.json?.state === "completed" && again.status === 204 && gone && del.status === 204 && after.status === 404 ? true : { ok: false, note: `${a.status}/${link.status}/${st.json?.state}/${again.status}/${gone}/${del.status}/${after.status}` };
  });
  await check("DELETE all while a job runs -> 409 and nothing deleted; after it finishes -> 200 {deleted, remaining: false} and the history is empty", async () => {
    const c = await submit("demo_solo_2"); const busy = await call("DELETE", "/v1/jobs");
    const still = (await call("GET", "/v1/jobs")).json.jobs.length;
    await waitJob(c.json.job.job_id, 60000);
    const done = await call("DELETE", "/v1/jobs"); const empty = (await call("GET", "/v1/jobs")).json.jobs.length;
    return busy.status === 409 && still >= 2 && done.status === 200 && done.json.deleted >= 2 && done.json.remaining === false && empty === 0 ? { ok: true, note: `deleted ${done.json.deleted}` } : { ok: false, note: `${busy.status} still=${still} ${done.status} ${done.text.slice(0, 60)} empty=${empty}` };
  });
  await check("the API refuses another user's job: a second account sees an empty history and 404 on the first user's ids", async () => {
    const e2 = `smoke2-${randomBytes(4).toString("hex")}@example.com`;
    const c = await submit("demo_solo_1"); const id = c.json.job.job_id; await waitJob(id, 60000);
    const reg = await (await authPost("register", { email: e2, password: pw, adult18: true })).json();
    const mine = token; token = reg.token;
    const hist = await call("GET", "/v1/jobs"), foreign = await call("GET", `/v1/jobs/${id}`), delf = await call("DELETE", `/v1/jobs/${id}`);
    token = mine;
    const kept = (await call("GET", `/v1/jobs/${id}`)).status === 200;
    return hist.json.jobs.length === 0 && foreign.status === 404 && delf.status === 404 && kept ? true : { ok: false, note: `${hist.json?.jobs?.length}/${foreign.status}/${delf.status}/${kept}` };
  });

  // ------------------------------------------------------------------ persistence
  if (!flag("--no-persistence")) {
    const keepId = (await submit("demo_solo_1")).json.job.job_id; await waitJob(keepId, 60000);
    await check("PERSISTENCE: after `docker compose down` + `up`, the job, its stored video and the test account are still there", async () => {
      const before = (await call("GET", `/v1/jobs/${keepId}`)).json.state;
      const down = compose(["down", "--remove-orphans"]); if (down.status !== 0) return { ok: false, note: "down failed" };
      const up = compose(["up", "-d", "--wait", "--wait-timeout", "240"]); if (up.status !== 0) return { ok: false, note: "up failed: " + redact(up.stderr).slice(-200) };
      const login = await (await authPost("login", { email, password: pw })).json(); token = login.token;
      const st = await call("GET", `/v1/jobs/${keepId}`); const l = await call("GET", `/v1/jobs/${keepId}/video`); const v = await fetch(l.json?.download_url ?? "http://invalid.invalid");
      const body = Buffer.from(await v.arrayBuffer());
      return before === "completed" && login.token && st.json?.state === "completed" && v.status === 200 && createHash("sha256").update(body).digest("hex") === sampleSha ? true : { ok: false, note: `${st.status} ${st.json?.state} video ${v.status}` };
    });
    await call("DELETE", `/v1/jobs`);
  }
  exitCode = results.every(Boolean) ? 0 : 1;
} catch (e) {
  console.error("smoke test stopped:", redact(e?.message ?? e));
} finally {
  if (flag("--down")) { compose(["down", "--remove-orphans"]); console.log("stack stopped (volumes kept)"); }
  console.log(`\n${results.filter(Boolean).length}/${results.length} checks passed`);
  process.exit(exitCode);
}
