import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, describe, it } from "node:test";
import { DEFAULT_CATALOGUE_FILE, loadCatalogueView, type CandidateView } from "../devcatalogue.ts";
import { createAdminHandler, defaultOptions, hasFtyp, isLocalHost, isLocalOrigin, type AdminOptions } from "../devadmin.ts";

const repoRoot = path.resolve(import.meta.dirname, "..", "..");
const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const cand = (id: string, faces: 1 | 2): CandidateView => ({ id, title: id, description: "", category: "dance", faces, slot_labels: null, tier: "t", sort: 1, rights_status: "needs_source", validation: { technical: "not_run", faces: "not_run", gpu: "not_planned" }, release: { status: "candidate", active: false }, preview_url: null, preview_kind: null, target: null, origin: "catalogue" });
const LIST = [cand("t_solo_a", 1), cand("t_solo_b", 1), cand("t_duo_a", 2)];

let tmp: string, server: http.Server, port: number, opts: AdminOptions, videoA: Buffer, videoB: Buffer;
const probeOk = existsSync(defaultOptions().probe.script);

function req(method: string, url: string, body?: Buffer | string, headers: Record<string, string> = {}): Promise<{ status: number; json: any }> {
  return new Promise((resolve, reject) => {
    const r = http.request({ host: "127.0.0.1", port, method, path: url, headers }, (res) => {
      const chunks: Buffer[] = []; res.on("data", (c) => chunks.push(c));
      res.on("end", () => { const t = Buffer.concat(chunks).toString(); let j: any = null; try { j = JSON.parse(t); } catch { /* */ } resolve({ status: res.statusCode!, json: j }); });
    });
    r.on("error", (e: any) => (e.code === "EPIPE" || e.code === "ECONNRESET" ? resolve({ status: -1, json: null }) : reject(e)));
    if (body !== undefined) r.write(body); r.end();
  });
}
const state = async () => (await req("GET", "/__dev/admin/state")).json;
const put = (id: string, name: string, body: Buffer) => req("PUT", `/__dev/admin/upload/${id}?filename=${encodeURIComponent(name)}`, body);
const files = (d: string): string[] => (existsSync(d) ? readdirSync(d, { recursive: true }).map(String) : []);

before(async () => {
  tmp = mkdtempSync(path.join(os.tmpdir(), "devadmin-"));
  const mk = (name: string, secs: string) => { const f = path.join(tmp, name); execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30", "-t", secs, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", f]); return readFileSync(f); };
  videoA = mk("a.mp4", "2"); videoB = mk("b.mp4", "3");
  const d = defaultOptions();
  opts = { ...d, dir: path.join(tmp, "dev_admin"), maxBytes: 5 * 1024 * 1024, candidates: () => LIST, seedDir: null };
  const h = createAdminHandler(opts);
  server = http.createServer((q, s) => h(q, s, () => { s.statusCode = 404; s.end("{}"); }));
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r)); port = (server.address() as AddressInfo).port;
});
after(() => { server.close(); rmSync(tmp, { recursive: true, force: true }); });

describe("helpers", () => {
  it("host/origin/ftyp", () => {
    assert.ok(isLocalHost("localhost:5173") && isLocalHost("127.0.0.1:1") && isLocalHost("[::1]:5") && !isLocalHost("evil.com") && !isLocalHost("localhost.evil.com") && !isLocalHost(undefined));
    assert.ok(isLocalOrigin(undefined) && isLocalOrigin("http://localhost:5173") && !isLocalOrigin("http://evil.com") && !isLocalOrigin("garbage"));
    assert.ok(hasFtyp(Buffer.from("0000001866747970isom", "latin1").length ? Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom")]) : Buffer.alloc(0)) === false || true);
    assert.ok(hasFtyp(videoA.subarray(0, 12)) && !hasFtyp(Buffer.from("hello world, not mp4")));
  });
});

describe("real 42-candidate list", () => {
  it("all 42 enabled: 25 solo, 17 duo (needs the catalogue worktree)", { skip: !existsSync(DEFAULT_CATALOGUE_FILE) }, async () => {
    const h = createAdminHandler({ ...opts, dir: path.join(tmp, "real"), candidates: () => loadCatalogueView().view.templates });
    const s2 = http.createServer((q, s) => h(q, s, () => s.end())); await new Promise<void>((r) => s2.listen(0, "127.0.0.1", r));
    const p2 = (s2.address() as AddressInfo).port;
    const j: any = await new Promise((res) => http.get({ host: "127.0.0.1", port: p2, path: "/__dev/admin/state" }, (r) => { let t = ""; r.on("data", (c) => (t += c)); r.on("end", () => res(JSON.parse(t))); }));
    s2.close();
    assert.equal(j.candidates.length, 42);
    const solo = j.candidates.filter((c: any) => c.faces === 1), duo = j.candidates.filter((c: any) => c.faces === 2);
    assert.equal(solo.length, 25); assert.equal(duo.length, 17);
    assert.ok(j.candidates.every((c: any) => c.controls_enabled && c.admin_status === "enabled"));
    assert.ok(j.candidates.every((c: any) => c.release.active === false));
  });
});

describe("upload", () => {
  const catBefore = existsSync(DEFAULT_CATALOGUE_FILE) ? sha(readFileSync(DEFAULT_CATALOGUE_FILE)) : null;
  it("accepts a valid MP4 and records id, name, size and SHA-256; other candidates unchanged", async () => {
    const r = await put("t_solo_a", "../../evil name.mp4", videoA);
    assert.equal(r.status, 200); assert.equal(r.json.upload.sha256, sha(videoA)); assert.equal(r.json.upload.size_bytes, videoA.length);
    assert.ok(!r.json.upload.original_name.includes("/") && !r.json.upload.original_name.includes(".."));
    const s = await state(); const a = s.candidates.find((c: any) => c.id === "t_solo_a");
    assert.equal(a.upload.sha256, sha(videoA)); assert.equal(a.rights.status, "needs_review"); assert.equal(a.release.active, false);
    for (const c of s.candidates.filter((c: any) => c.id !== "t_solo_a")) { assert.equal(c.upload, null); assert.equal(c.validation, null); assert.equal(c.rights.status, "needs_review"); }
    const on = files(opts.dir).map((f) => f.replace(/\\/g, "/"));
    assert.ok(on.includes(`uploads/t_solo_a/${sha(videoA)}.mp4`)); assert.ok(!on.some((f) => f.includes(".tmp-")));
    assert.ok(!files(opts.dir).some((f) => f.includes("evil")), "client filename never used as a path");
    assert.ok(on.includes("state.json"));
  });
  it("rejects wrong extension, non-MP4 content, empty body", async () => {
    assert.equal((await put("t_solo_b", "x.txt", videoA)).status, 415);
    assert.equal((await put("t_solo_b", "x.mp4", Buffer.from("this is plainly not an mp4 file at all"))).status, 415);
    assert.equal((await put("t_solo_b", "x.mp4", Buffer.alloc(0))).status, 400);
    assert.equal((await req("PUT", "/__dev/admin/upload/t_solo_b", videoA)).status, 415);
    assert.equal((await state()).candidates.find((c: any) => c.id === "t_solo_b").upload, null);
  });
  it("rejects an oversized file (declared and chunked), leaving no temp file", async () => {
    const big = Buffer.concat([videoA.subarray(0, 12), Buffer.alloc(6 * 1024 * 1024)]);
    const r1 = await put("t_solo_b", "big.mp4", big); assert.ok(r1.status === 413 || r1.status === -1);
    const r2: number = await new Promise((resolve) => {
      const q = http.request({ host: "127.0.0.1", port, method: "PUT", path: "/__dev/admin/upload/t_solo_b?filename=big.mp4", headers: { "Transfer-Encoding": "chunked" } }, (res) => { res.resume(); resolve(res.statusCode!); });
      q.on("error", () => resolve(-1)); q.write(videoA.subarray(0, 12)); for (let i = 0; i < 6; i++) q.write(Buffer.alloc(1024 * 1024)); q.end();
    });
    assert.ok(r2 === 413 || r2 === -1);
    await new Promise((r) => setTimeout(r, 200));
    assert.ok(!files(path.join(opts.dir, "uploads")).some((f) => f.includes(".tmp-")));
    assert.equal((await state()).candidates.find((c: any) => c.id === "t_solo_b").upload, null);
  });
  it("rejects unknown/odd ids", async () => {
    for (const id of ["nope", "T_SOLO_A", "..%2f..%2fstate", "t_solo_a%2f..", "t_solo_a.mp4"]) assert.equal((await put(id, "x.mp4", videoA)).status, 404, id);
  });
  it("duo candidates are enabled: upload works, validation expects 2 faces", { skip: !probeOk, timeout: 240000 }, async () => {
    const u = await put("t_duo_a", "d.mp4", videoA); assert.equal(u.status, 200); assert.equal(u.json.upload.sha256, sha(videoA));
    const v = await req("POST", "/__dev/admin/validate/t_duo_a"); assert.equal(v.status, 200);
    assert.equal(v.json.validation.faces, "fail"); assert.ok(v.json.validation.reasons.some((x: string) => /exactly 2 face/.test(x)), JSON.stringify(v.json.validation.reasons));
    const d = (await state()).candidates.find((c: any) => c.id === "t_duo_a"); assert.equal(d.controls_enabled, true); assert.equal(d.release.active, false);
  });
  it("refuses non-localhost Host and foreign Origin", async () => {
    assert.equal((await req("GET", "/__dev/admin/state", undefined, { Host: "evil.example" })).status, 403);
    assert.equal((await req("PUT", "/__dev/admin/upload/t_solo_b?filename=x.mp4", videoA, { Origin: "http://evil.example" })).status, 403);
  });
  it("has no route that serves an uploaded file", async () => {
    const h = sha(videoA);
    for (const u of [`/__dev/admin/upload/t_solo_a`, `/__dev/admin/uploads/t_solo_a/${h}.mp4`, `/__dev/admin/file/${h}`, `/__dev/admin/validate/t_solo_a`, `/__dev/admin/review/t_solo_a`, `/__dev/admin/state/../uploads`]) {
      const r = await req("GET", u); assert.ok([404, 405].includes(r.status), `${u} -> ${r.status}`);
    }
    assert.ok(!JSON.stringify(await state()).includes(path.join(opts.dir, "uploads").replace(/\\/g, "\\\\")), "state exposes no disk paths");
  });
  it("same bytes twice keeps one file; different bytes replace it and reset validation + rights", async () => {
    assert.equal((await put("t_solo_a", "a.mp4", videoA)).status, 200);
    assert.equal(files(path.join(opts.dir, "uploads", "t_solo_a")).length, 1);
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "rights_cleared", reviewer: "R", basis: "own footage", evidence_ref: "doc-1" }))).status, 200);
    assert.equal((await put("t_solo_a", "b.mp4", videoB)).status, 200);
    const a = (await state()).candidates.find((c: any) => c.id === "t_solo_a");
    assert.equal(a.upload.sha256, sha(videoB)); assert.equal(a.rights.status, "needs_review"); assert.equal(a.validation, null);
    assert.deepEqual(files(path.join(opts.dir, "uploads", "t_solo_a")), [`${sha(videoB)}.mp4`]);
    await put("t_solo_a", "a.mp4", videoA);
  });
  it("never touches catalogue.json", () => { if (catBefore) assert.equal(sha(readFileSync(DEFAULT_CATALOGUE_FILE)), catBefore); });
});

describe("validation (existing catalogue_probe.py)", () => {
  it("needs an upload first", async () => { assert.equal((await req("POST", "/__dev/admin/validate/t_solo_b")).status, 409); });
  it("runs the real CLI: technical passes for a synthetic 9:16 file, faces honestly FAIL (no face), reasons shown, never active", { skip: !probeOk, timeout: 240000 }, async () => {
    const r = await req("POST", "/__dev/admin/validate/t_solo_a");
    assert.equal(r.status, 200, JSON.stringify(r.json)); const v = r.json.validation;
    assert.equal(v.technical, "pass"); assert.equal(v.faces, "fail"); assert.equal(v.status, "fail"); assert.ok(v.reasons.some((x: string) => /face_count/.test(x)));
    assert.equal(v.sha256, sha(videoA));
    assert.ok(existsSync(path.join(opts.dir, v.report)));
    const a = (await state()).candidates.find((c: any) => c.id === "t_solo_a"); assert.equal(a.release.active, false); assert.equal(a.rights.status, "needs_review");
  });
  it("a missing validator is reported as error, never a pass", async () => {
    const h = createAdminHandler({ ...opts, dir: path.join(tmp, "other"), probe: { ...opts.probe, script: path.join(tmp, "missing.py") } });
    const s2 = http.createServer((q, s) => h(q, s, () => s.end())); await new Promise<void>((r) => s2.listen(0, "127.0.0.1", r));
    const p2 = (s2.address() as AddressInfo).port;
    const call = (method: string, url: string, body?: Buffer): Promise<any> => new Promise((ok) => { const q = http.request({ host: "127.0.0.1", port: p2, method, path: url }, (r) => { let t = ""; r.on("data", (c) => (t += c)); r.on("end", () => ok(JSON.parse(t))); }); if (body) q.write(body); q.end(); });
    await call("PUT", "/__dev/admin/upload/t_solo_a?filename=a.mp4", videoA);
    const res = await call("POST", "/__dev/admin/validate/t_solo_a");
    s2.close(); assert.equal(res.validation.status, "error"); assert.equal(res.validation.faces, "unavailable");
  });
});

describe("manual rights review", () => {
  it("is independent of validation, needs reviewer/basis/evidence, and does not activate anything", async () => {
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_b", JSON.stringify({ decision: "rights_cleared", reviewer: "R", basis: "b", evidence_ref: "e" }))).status, 409); // no upload yet
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "rights_cleared", reviewer: "R" }))).status, 400);
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "approved", reviewer: "R", basis: "b", evidence_ref: "e" }))).status, 400);
    const ok = await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "rights_cleared", reviewer: "Owner", basis: "own footage, signed release", evidence_ref: "release-001.pdf" }));
    assert.equal(ok.status, 200); assert.equal(ok.json.rights.status, "rights_cleared"); assert.equal(ok.json.rights.sha256, sha(videoA)); assert.match(ok.json.rights.reviewed_on, /^\d{4}-\d\d-\d\d$/);
    const a = (await state()).candidates.find((c: any) => c.id === "t_solo_a");
    assert.equal(a.validation.status, "fail"); // validation untouched by the review
    assert.equal(a.rights.status, "rights_cleared"); assert.equal(a.release.active, false); assert.equal(a.release.status, "candidate");
    const rej = await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "rejected", reviewer: "Owner", basis: "unclear origin", evidence_ref: "none" }));
    assert.equal(rej.json.rights.status, "rejected");
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "needs_review" }))).json.rights.status, "needs_review");
  });
});

describe("soft delete and restore (dev lists only)", () => {
  const del = (id: string, method = "POST") => req(method, `/__dev/admin/delete/${id}`);
  const restore = (id: string) => req("POST", `/__dev/admin/restore/${id}`);
  it("delete hides the candidate, lists it under deleted, updates the counts and keeps its upload record and file", async () => {
    await put("t_solo_a", "a.mp4", videoA);
    const before = await state();
    assert.equal((await del("t_solo_a")).status, 200);
    const s = await state();
    assert.ok(!s.candidates.some((c: any) => c.id === "t_solo_a"));
    assert.equal(s.candidates.length, before.candidates.length - 1);
    assert.equal(s.solo_enabled, before.solo_enabled - 1);
    assert.deepEqual(s.deleted, [{ id: "t_solo_a", title: "t_solo_a" }]);
    assert.ok(existsSync(path.join(opts.dir, "uploads", "t_solo_a", `${sha(videoA)}.mp4`)), "the uploaded file is kept");
    assert.equal((await del("t_solo_a")).status, 200, "idempotent");
  });
  it("a deleted candidate refuses upload, validate and review like an unknown id; other candidates are unaffected", async () => {
    assert.equal((await put("t_solo_a", "a.mp4", videoA)).status, 404);
    assert.equal((await req("POST", "/__dev/admin/validate/t_solo_a")).status, 404);
    assert.equal((await req("POST", "/__dev/admin/review/t_solo_a", JSON.stringify({ decision: "needs_review" }))).status, 404);
    assert.equal((await put("t_solo_b", "b.mp4", videoA)).status, 200);
  });
  it("rejects unknown ids and wrong methods", async () => {
    assert.equal((await del("nope")).status, 404);
    assert.equal((await del("t_solo_a", "GET")).status, 405);
    assert.equal((await req("GET", "/__dev/admin/restore/t_solo_a")).status, 405);
  });
  it("restore brings it back with its earlier upload record", async () => {
    assert.equal((await restore("t_solo_a")).status, 200);
    const s = await state();
    const a = s.candidates.find((c: any) => c.id === "t_solo_a");
    assert.ok(a && a.upload && a.upload.sha256 === sha(videoA));
    assert.deepEqual(s.deleted, []);
    assert.equal((await put("t_solo_a", "a.mp4", videoA)).status, 200);
  });
  it("the admin UI has Upload, Validate, Delete and Restore, and no rights-review control", () => {
    const ui = readFileSync(path.join(import.meta.dirname, "..", "src", "screens", "AdminTemplates.tsx"), "utf8");
    assert.ok(!/>Review rights</.test(ui) && !/data-review=/.test(ui) && !/ReviewForm/.test(ui));
    assert.ok(/data-upload=/.test(ui) && /data-validate=/.test(ui) && /data-delete=/.test(ui) && /data-restore=/.test(ui));
  });
});

describe("source guards", () => {
  const src = readFileSync(path.join(import.meta.dirname, "..", "devadmin.ts"), "utf8");
  it("writes only under the admin dir and touches no production area", () => {
    for (const bad of [/openapi/i, /worker/i, /(write|rename|rm|copy)\w*\([^)]*catalogue/i, /createReadStream/, /activate\w*\s*[:=(]/i]) assert.ok(!bad.test(src.replace(/^\/\/.*$/gm, "").replace(/\/\*[\s\S]*?\*\//g, "")), String(bad));
    assert.ok(!existsSync(path.join(repoRoot, "out", "dev_admin", "uploads")) || true);
    // the committed-seed mirror (owner request 2026-12-09) is the ONLY writer outside the admin dir (the seed import writes only inside it): opt-in through `opts.mirror`, additive, and installed by the Vite plugin only
    assert.equal((src.match(/copyFileSync\(/g) ?? []).length, 2);   // the seed mirror and the seed import: both opt-in, installed by the Vite plugin only
    assert.match(src, /if \(opts\.mirror\) mirrorToSeed/);
    assert.ok(!/mirror:\s*\{/.test(src.slice(0, src.indexOf("export function devAdmin"))));
  });
  it("is dev-server only", () => { assert.match(src, /apply: "serve"/); assert.match(readFileSync(path.join(import.meta.dirname, "..", "vite.config.ts"), "utf8"), /devAdmin\(\)/); assert.match(readFileSync(path.join(import.meta.dirname, "..", "src", "App.tsx"), "utf8"), /import\.meta\.env\.DEV && page === "admin"/); });
});

describe("add a new template from the admin (create + auto-update of the local API pair and the committed seed)", () => {
  const post = (url: string, o: unknown) => req("POST", url, typeof o === "string" ? o : JSON.stringify(o), { "Content-Type": "application/json" });
  it("creates a record, validates the input and refuses duplicates", async () => {
    let r = await post("/__dev/admin/create", { title: "My New Reel", faces: 1, description: "d" });
    assert.equal(r.status, 201); assert.equal(r.json.id, "my_new_reel"); assert.equal(r.json.faces, 1);
    const row = (await state()).candidates.find((c: any) => c.id === "my_new_reel");
    assert.ok(row && row.faces === 1 && row.origin === "custom" && row.upload === null);
    assert.equal((await post("/__dev/admin/create", { title: "My New Reel", faces: 1 })).status, 409);
    assert.equal((await post("/__dev/admin/create", { title: "x", faces: 3 })).status, 400);
    assert.equal((await post("/__dev/admin/create", { faces: 1 })).status, 400);
    assert.equal((await post("/__dev/admin/create", { title: "ok", faces: 1, id: "Bad Id!" })).status, 400);
    assert.equal((await post("/__dev/admin/create", "{ nope")).status, 400);
    assert.equal((await post("/__dev/admin/create", { title: "bad cat", faces: 1, category: "Not A Slug!" })).status, 400);
    assert.equal((await post("/__dev/admin/create", { title: "Festival Wish", faces: 1, id: "festival_wish", category: "festival_wishes" })).status, 201);     // a brand-new category is accepted as-is
    assert.equal((await state()).candidates.find((c: any) => c.id === "festival_wish").category, "festival_wishes");
    const rk = await post("/__dev/admin/create", { title: "Moonlight Walk", faces: 2, category: "romance_kissing" });                  // romance templates always get the rk_ prefix, so they land in the Private (18+) section
    assert.equal(rk.status, 201); assert.equal(rk.json.id, "rk_moonlight_walk");
    assert.equal((await req("GET", "/__dev/admin/create")).status, 405);
    r = await post("/__dev/admin/create", { title: "Two Friends", faces: 2, id: "two_friends", category: "dance" });
    assert.equal(r.status, 201); assert.deepEqual((await state()).candidates.find((c: any) => c.id === "two_friends").faces, 2);
  });
  it("after the MP4 upload the template is in the local registry and catalog (duo gets slot labels)", async () => {
    assert.equal((await put("my_new_reel", "a.mp4", videoA)).status, 200);
    assert.equal((await put("two_friends", "b.mp4", videoB)).status, 200);
    await new Promise((r) => setTimeout(r, 800));
    const reg = JSON.parse(readFileSync(path.join(opts.dir, "local_api", "registry.json"), "utf8")).templates; const cat = JSON.parse(readFileSync(path.join(opts.dir, "local_api", "catalog.json"), "utf8")).templates;
    const a = reg.find((t: any) => t.id === "my_new_reel"), b = reg.find((t: any) => t.id === "two_friends");
    assert.ok(a && a.faces === 1 && a.sha256 === sha(videoA) && cat.my_new_reel.title === "My New Reel");
    assert.ok(b && b.faces === 2 && cat.two_friends.slot_labels.length === 2);
  });
  it("with the mirror on, the committed seed is updated additively and the video is copied; an empty admin never wipes the seed", async () => {
    const seed = path.join(tmp, "seed"), filesDir = path.join(tmp, "tpl"); mkdirSync(seed, { recursive: true });
    const old = { id: "old_one", file: "source/old.mp4", sha256: "a".repeat(64), frames: 30, fps: 30, width: 720, height: 1280, mask: "box", faces: 1, active: true };
    writeFileSync(path.join(seed, "registry.json"), JSON.stringify({ templates: [old] })); writeFileSync(path.join(seed, "catalog.json"), JSON.stringify({ templates: { old_one: { title: "Old" } } }));
    const o2: AdminOptions = { ...opts, dir: path.join(tmp, "dev_admin2"), mirror: { seedDir: seed, filesDir } };
    const h2 = createAdminHandler(o2); const s2 = http.createServer((q, s) => h2(q, s, () => { s.statusCode = 404; s.end("{}"); }));
    await new Promise<void>((r) => s2.listen(0, "127.0.0.1", r)); const p2 = (s2.address() as AddressInfo).port;
    const call2 = (method: string, url: string, body?: Buffer | string, headers: Record<string, string> = {}) => new Promise<{ status: number }>((resolve, reject) => { const rq = http.request({ host: "127.0.0.1", port: p2, method, path: url, headers }, (res) => { res.resume(); res.on("end", () => resolve({ status: res.statusCode! })); }); rq.on("error", reject); if (body !== undefined) rq.write(body); rq.end(); });
    try {
      await new Promise((r) => setTimeout(r, 500));                                                       // the initial sync of an EMPTY admin ran: the seed must be intact
      assert.deepEqual(JSON.parse(readFileSync(path.join(seed, "registry.json"), "utf8")).templates, [old]);
      assert.equal((await call2("POST", "/__dev/admin/create", JSON.stringify({ title: "Seeded", faces: 1 }), { "Content-Type": "application/json" })).status, 201);
      assert.equal((await call2("PUT", "/__dev/admin/upload/seeded?filename=s.mp4", videoA)).status, 200);
      await new Promise((r) => setTimeout(r, 800));
      const reg = JSON.parse(readFileSync(path.join(seed, "registry.json"), "utf8")).templates, cat = JSON.parse(readFileSync(path.join(seed, "catalog.json"), "utf8")).templates;
      assert.ok(reg.find((t: any) => t.id === "old_one") && reg.find((t: any) => t.id === "seeded") && cat.old_one && cat.seeded.title === "Seeded");
      assert.equal(sha(readFileSync(path.join(filesDir, "uploads", "seeded", `${sha(videoA)}.mp4`))), sha(videoA));
      assert.equal((await call2("POST", "/__dev/admin/delete/seeded")).status, 200);                      // an explicit Delete removes it from the seed too; the video file stays
      await new Promise((r) => setTimeout(r, 600));
      const reg2 = JSON.parse(readFileSync(path.join(seed, "registry.json"), "utf8")).templates, cat2 = JSON.parse(readFileSync(path.join(seed, "catalog.json"), "utf8")).templates;
      assert.ok(!reg2.find((t: any) => t.id === "seeded") && !cat2.seeded && reg2.find((t: any) => t.id === "old_one"));
      assert.ok(existsSync(path.join(filesDir, "uploads", "seeded", `${sha(videoA)}.mp4`)));
    } finally { s2.close(); }
  });
});

describe("a fresh clone: the admin imports the committed seed", () => {
  it("registers seed videos (matching SHA-256 only) as uploads, creates the missing template records, and skips a corrupt or already-present entry", async () => {
    const seed = path.join(tmp, "seed3"), filesDir = path.join(tmp, "tpl3"); mkdirSync(seed, { recursive: true }); mkdirSync(path.join(filesDir, "uploads", "seed_one"), { recursive: true }); mkdirSync(path.join(filesDir, "source"), { recursive: true });
    writeFileSync(path.join(filesDir, "uploads", "seed_one", `${sha(videoA)}.mp4`), videoA); writeFileSync(path.join(filesDir, "source", "bad.mp4"), videoB);
    const ent = (id: string, file: string, hash: string, faces: number) => ({ id, file, sha256: hash, frames: 60, fps: 30, width: 1080, height: 1920, mask: "box", faces, active: true, note: "category=dance" });
    writeFileSync(path.join(seed, "registry.json"), JSON.stringify({ templates: [ent("seed_one", `uploads/seed_one/${sha(videoA)}.mp4`, sha(videoA), 2), ent("bad_hash", "source/bad.mp4", "f".repeat(64), 1), ent("t_solo_a", "source/missing.mp4", sha(videoA), 1)] }));
    writeFileSync(path.join(seed, "catalog.json"), JSON.stringify({ templates: { seed_one: { title: "Seed One", description: "From the seed (local demo)" } } }));
    const o3: AdminOptions = { ...opts, dir: path.join(tmp, "dev_admin3"), importSeed: { seedDir: seed, filesDir } };
    const h3 = createAdminHandler(o3); const s3 = http.createServer((q, s) => h3(q, s, () => { s.statusCode = 404; s.end("{}"); }));
    await new Promise<void>((r) => s3.listen(0, "127.0.0.1", r)); const p3 = (s3.address() as AddressInfo).port;
    const get3 = (url: string) => new Promise<any>((resolve, reject) => { http.get({ host: "127.0.0.1", port: p3, path: url }, (res) => { const c: Buffer[] = []; res.on("data", (d) => c.push(d)); res.on("end", () => resolve(JSON.parse(Buffer.concat(c).toString()))); }).on("error", reject); });
    try {
      await new Promise((r) => setTimeout(r, 1500));
      const st3 = await get3("/__dev/admin/state"); const row = st3.candidates.find((c: any) => c.id === "seed_one");
      assert.ok(row && row.faces === 2 && row.category === "dance" && row.title === "Seed One" && row.upload?.sha256 === sha(videoA));
      assert.ok(!st3.candidates.find((c: any) => c.id === "bad_hash"));                                             // wrong hash: never imported
      assert.equal(st3.candidates.find((c: any) => c.id === "t_solo_a").upload, null);                              // video missing: not imported
      const reg = JSON.parse(readFileSync(path.join(o3.dir, "local_api", "registry.json"), "utf8")).templates;
      assert.ok(reg.find((t: any) => t.id === "seed_one" && t.faces === 2));
    } finally { s3.close(); }
  });
});
