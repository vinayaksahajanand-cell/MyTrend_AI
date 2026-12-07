// Upload -> poster image -> local dev API pair -> media routes (poster + playable video with byte ranges). Synthetic ffmpeg test videos only, a temp admin dir, no API, no browser, no Pod.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, describe, it } from "node:test";
import type { CandidateView } from "../devcatalogue.ts";
import { createAdminHandler, defaultOptions, type AdminOptions } from "../devadmin.ts";
import { createMediaHandler, mediaIndex, parseRange } from "../devmedia.ts";

const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const cand = (id: string, faces: 1 | 2, sort: number): CandidateView => ({ id, title: `Title ${id}`, description: "A description.", category: "dance", faces, slot_labels: null, tier: "t", sort, rights_status: "needs_source",
  validation: { technical: "not_run", faces: "not_run", gpu: "not_planned" }, release: { status: "candidate", active: false }, preview_url: null, preview_kind: null, target: null, origin: "catalogue" });
const LIST = [cand("l_solo", 1, 10), cand("l_duo", 2, 20)];
const hasFfmpeg = (() => { try { execFileSync("ffmpeg", ["-version"], { stdio: "ignore" }); execFileSync("ffprobe", ["-version"], { stdio: "ignore" }); return true; } catch { return false; } })();

let tmp: string, dir: string, server: http.Server, port: number, video: Buffer;
function req(method: string, url: string, body?: Buffer | string, headers: Record<string, string> = {}): Promise<{ status: number; json: any; body: Buffer; headers: http.IncomingHttpHeaders }> {
  return new Promise((resolve, reject) => {
    const r = http.request({ host: "127.0.0.1", port, method, path: url, headers }, (res) => {
      const chunks: Buffer[] = []; res.on("data", (c) => chunks.push(c));
      res.on("end", () => { const b = Buffer.concat(chunks); let j: any = null; try { j = JSON.parse(b.toString()); } catch { /* binary */ } resolve({ status: res.statusCode!, json: j, body: b, headers: res.headers }); });
    });
    r.on("error", reject); if (body !== undefined) r.write(body); r.end();
  });
}
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
async function waitFor<T>(fn: () => T | undefined | false, ms = 8000): Promise<T> { const t = Date.now(); for (;;) { const v = fn(); if (v) return v as T; if (Date.now() - t > ms) throw new Error("timeout"); await sleep(50); } }
const regDoc = () => JSON.parse(readFileSync(path.join(dir, "local_api", "registry.json"), "utf8"));
const catDoc = () => JSON.parse(readFileSync(path.join(dir, "local_api", "catalog.json"), "utf8"));

before(async () => {
  tmp = mkdtempSync(path.join(os.tmpdir(), "devlocal-")); dir = path.join(tmp, "dev_admin");
  if (hasFfmpeg) { const f = path.join(tmp, "v.mp4"); execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", f]); video = readFileSync(f); }
  const opts: AdminOptions = { ...defaultOptions(), dir, maxBytes: 5 * 1024 * 1024, candidates: () => LIST, seedDir: null };
  const admin = createAdminHandler(opts), media = createMediaHandler(() => dir);
  server = http.createServer((q, s) => admin(q, s, () => media(q, s, () => { s.statusCode = 404; s.end("{}"); })));
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r)); port = (server.address() as AddressInfo).port;
});
after(() => { server.close(); rmSync(tmp, { recursive: true, force: true }); });

describe("parseRange", () => {
  it("handles the three forms and refuses nonsense", () => {
    assert.deepEqual(parseRange("bytes=0-99", 1000), { start: 0, end: 99 });
    assert.deepEqual(parseRange("bytes=900-", 1000), { start: 900, end: 999 });
    assert.deepEqual(parseRange("bytes=-100", 1000), { start: 900, end: 999 });
    assert.deepEqual(parseRange("bytes=0-5000", 1000), { start: 0, end: 999 });
    for (const bad of ["bytes=", "bytes=-", "bytes=5-2", "bytes=2000-", "items=0-1", "bytes=0-1,5-6", "garbage"]) assert.equal(parseRange(bad, 1000), null, bad);
  });
});

describe("the list starts empty and safe", () => {
  it("the local API pair exists from the start with no templates, and no media is served", async () => {
    await waitFor(() => existsSync(path.join(dir, "local_api", "catalog.json")));
    assert.deepEqual(regDoc().templates, []); assert.deepEqual(catDoc().templates, {});
    assert.deepEqual((await req("GET", "/__dev/media/index")).json, {});
    assert.equal((await req("GET", "/__dev/media/l_solo/video")).status, 404);
  });
});

describe("upload -> poster + local gallery listing + playable media", { skip: !hasFfmpeg }, () => {
  it("a solo upload gets a poster (a real JPEG) and is listed in the local API pair with the file's real numbers", async () => {
    const u = await req("PUT", "/__dev/admin/upload/l_solo?filename=clip.mp4", video); assert.equal(u.status, 200);
    assert.deepEqual({ w: u.json.upload.facts.width, h: u.json.upload.facts.height, f: u.json.upload.facts.frames }, { w: 1080, h: 1920, f: 60 });
    const reg = await waitFor(() => regDoc().templates.find((t: any) => t.id === "l_solo"));
    assert.deepEqual({ ...reg, note: undefined }, { id: "l_solo", file: `uploads/l_solo/${sha(video)}.mp4`, sha256: sha(video), frames: 60, fps: 30, width: 1080, height: 1920, mask: "box", faces: 1, active: true, note: undefined });
    const c = catDoc().templates.l_solo; assert.equal(c.title, "Title l_solo"); assert.equal(c.sort, 10); assert.match(c.description, /local demo/); assert.equal(c.slot_labels, undefined); assert.equal(c.preview_url, undefined);
    const poster = path.join(dir, "previews", "l_solo", `${sha(video)}.jpg`); assert.ok(existsSync(poster));
    const head = readFileSync(poster).subarray(0, 3); assert.deepEqual([...head], [0xff, 0xd8, 0xff]);
    const row = (await req("GET", "/__dev/admin/state")).json.candidates.find((x: any) => x.id === "l_solo");
    assert.equal(row.local_gallery, true); assert.equal(row.poster, true);
  });
  it("a duo upload is listed with two different slot labels; the registry says faces 2", async () => {
    assert.equal((await req("PUT", "/__dev/admin/upload/l_duo?filename=d.mp4", video)).status, 200);
    const reg = await waitFor(() => regDoc().templates.find((t: any) => t.id === "l_duo")); assert.equal(reg.faces, 2);
    const c = catDoc().templates.l_duo; assert.equal(c.slot_labels.length, 2); assert.notEqual(c.slot_labels[0], c.slot_labels[1]);
  });
  it("serves the poster and the video, with byte ranges, from localhost only", async () => {
    const idx = (await req("GET", "/__dev/media/index")).json; assert.deepEqual(Object.keys(idx).sort(), ["l_duo", "l_solo"]); assert.equal(idx.l_solo.poster, true);
    const p = await req("GET", "/__dev/media/l_solo/poster"); assert.equal(p.status, 200); assert.equal(p.headers["content-type"], "image/jpeg");
    const v = await req("GET", "/__dev/media/l_solo/video"); assert.equal(v.status, 200); assert.equal(v.headers["content-type"], "video/mp4"); assert.ok(v.body.equals(video));
    const r = await req("GET", "/__dev/media/l_solo/video", undefined, { Range: "bytes=0-99" }); assert.equal(r.status, 206); assert.equal(r.body.length, 100); assert.equal(r.headers["content-range"], `bytes 0-99/${video.length}`);
    assert.equal((await req("GET", "/__dev/media/l_solo/video", undefined, { Range: "bytes=99999999-" })).status, 416);
    assert.equal((await req("HEAD", "/__dev/media/l_solo/video")).status, 200);
    assert.equal((await req("POST", "/__dev/media/l_solo/video")).status, 405);
    assert.equal((await req("GET", "/__dev/media/l_solo/poster", undefined, { Host: "evil.example.com" })).status, 403);
  });
  it("only known ids and fixed names: traversal, odd ids and unknown ids are 404", async () => {
    for (const u of ["/__dev/media/nope/video", "/__dev/media/..%2f..%2fstate.json/video", "/__dev/media/l_solo/../state.json", "/__dev/media/l_solo/video.mp4", "/__dev/media/L_SOLO/video", "/__dev/media/l_solo%2f..%2fl_duo/video"])
      assert.equal((await req("GET", u)).status, 404, u);
  });
  it("delete removes it from the local API pair and the media; restore brings both back", async () => {
    assert.equal((await req("POST", "/__dev/admin/delete/l_solo")).status, 200);
    await waitFor(() => !regDoc().templates.some((t: any) => t.id === "l_solo")); assert.equal(catDoc().templates.l_solo, undefined);
    assert.equal((await req("GET", "/__dev/media/l_solo/video")).status, 404); assert.ok(!("l_solo" in (await req("GET", "/__dev/media/index")).json));
    assert.equal((await req("POST", "/__dev/admin/restore/l_solo")).status, 200);
    await waitFor(() => regDoc().templates.some((t: any) => t.id === "l_solo")); assert.equal((await req("GET", "/__dev/media/l_solo/video")).status, 200);
  });
  it("replacing the file replaces the poster and the registry hash; the old ones are removed", async () => {
    const f = path.join(tmp, "w.mp4"); execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30", "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", f]);
    const v2 = readFileSync(f); assert.equal((await req("PUT", "/__dev/admin/upload/l_solo?filename=w.mp4", v2)).status, 200);
    const reg = await waitFor(() => regDoc().templates.find((t: any) => t.id === "l_solo" && t.sha256 === sha(v2))); assert.deepEqual({ w: reg.width, h: reg.height, n: reg.frames }, { w: 720, h: 1280, n: 90 });
    assert.ok(existsSync(path.join(dir, "previews", "l_solo", `${sha(v2)}.jpg`))); assert.ok(!existsSync(path.join(dir, "previews", "l_solo", `${sha(video)}.jpg`)));
  });
  it("an upload that is not a readable video is stored but NOT listed and has no poster", async () => {
    const fake = Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(40, 7)]);
    assert.equal((await req("PUT", "/__dev/admin/upload/l_duo?filename=bad.mp4", fake)).status, 200);
    await sleep(400);
    assert.ok(!regDoc().templates.some((t: any) => t.id === "l_duo")); assert.ok(!existsSync(path.join(dir, "previews", "l_duo", `${sha(fake)}.jpg`)));
  });
});

describe("guards", () => {
  it("mediaIndex ignores unreadable state, odd ids and bad hashes", () => {
    const d = mkdtempSync(path.join(os.tmpdir(), "devmedia-idx-"));
    try {
      assert.equal(mediaIndex(d).size, 0);
      writeFileSync(path.join(d, "state.json"), "not json"); assert.equal(mediaIndex(d).size, 0);
      writeFileSync(path.join(d, "state.json"), JSON.stringify({ entries: { "../x": { upload: { sha256: "a".repeat(64) } }, ok_id: { upload: { sha256: "zz" } }, other: { upload: { sha256: "b".repeat(64) } } } })); assert.equal(mediaIndex(d).size, 0);
    } finally { rmSync(d, { recursive: true, force: true }); }
  });
  it("the media plugin is dev-server only and registered", () => {
    const src = readFileSync(path.join(import.meta.dirname, "..", "devmedia.ts"), "utf8");
    assert.match(src, /apply: "serve"/); assert.match(readFileSync(path.join(import.meta.dirname, "..", "vite.config.ts"), "utf8"), /devMedia\(\)/);
    assert.ok(!/writeFile|rmSync|renameSync|mkdirSync/.test(src), "the media plugin never writes");
  });
});
