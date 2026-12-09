import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, describe, it } from "node:test";
import { createAdminHandler, slugId, type AdminOptions } from "../devadmin.ts";
import { createSpacesClient, libraryKey, spacesConfigFromEnv } from "../devspaces.ts";

const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const mp4 = Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(2000, 7)]);

// A loopback stand-in for a Space: records every request, checks the signed payload hash against the real bytes.
let store: http.Server, storePort: number; const objects = new Map<string, { body: Buffer; acl?: string; auth: string }>(); const bad: string[] = [];
let admin: http.Server, adminPort: number, tmp: string, opts: AdminOptions;

const call = (port: number, method: string, url: string, body?: Buffer | string) => new Promise<{ status: number; json: any }>((resolve, reject) => {
  const r = http.request({ host: "127.0.0.1", port, method, path: url, headers: typeof body === "string" ? { "Content-Type": "application/json" } : {} }, (res) => {
    const c: Buffer[] = []; res.on("data", (d) => c.push(d)); res.on("end", () => { let j: any = null; try { j = JSON.parse(Buffer.concat(c).toString()); } catch { /* */ } resolve({ status: res.statusCode!, json: j }); });
  });
  r.on("error", reject); if (body !== undefined) r.write(body); r.end();
});

before(async () => {
  store = http.createServer((q, s) => {
    const key = decodeURIComponent((q.url || "").split("?")[0]); const chunks: Buffer[] = [];
    q.on("data", (d) => chunks.push(d));
    q.on("end", () => {
      const body = Buffer.concat(chunks);
      if (!/^AWS4-HMAC-SHA256 Credential=AKTEST\/\d{8}\/nyc3\/s3\/aws4_request, SignedHeaders=[^,]+, Signature=[0-9a-f]{64}$/.test(String(q.headers.authorization))) { bad.push("auth " + key); s.statusCode = 403; return s.end(); }
      if (q.method === "PUT") {
        if (q.headers["x-amz-content-sha256"] !== sha(body)) { bad.push("hash " + key); s.statusCode = 400; return s.end(); }
        objects.set(key, { body, acl: q.headers["x-amz-acl"] as string | undefined, auth: String(q.headers.authorization) }); s.statusCode = 200; return s.end();
      }
      s.statusCode = objects.has(key) ? 200 : 404; s.end();
    });
  });
  await new Promise<void>((r) => store.listen(0, "127.0.0.1", r)); storePort = (store.address() as AddressInfo).port;
  tmp = mkdtempSync(path.join(os.tmpdir(), "devspaces-"));
  const spaces = createSpacesClient({ endpoint: `http://127.0.0.1:${storePort}`, region: "nyc3", bucket: "my-space", accessKeyId: "AKTEST", secretAccessKey: "secret-never-logged", publicBaseUrl: "https://my-space.nyc3.digitaloceanspaces.com" });
  opts = { dir: path.join(tmp, "dev_admin"), maxBytes: 5 * 1024 * 1024, candidates: () => [], probe: { python: "python", script: path.join(tmp, "none.py"), timeoutMs: 1000 }, media: { ffmpeg: "ffmpeg-not-installed", ffprobe: "ffprobe-not-installed" }, seedDir: null, spaces };
  const h = createAdminHandler(opts);
  admin = http.createServer((q, s) => h(q, s, () => { s.statusCode = 404; s.end("{}"); }));
  await new Promise<void>((r) => admin.listen(0, "127.0.0.1", r)); adminPort = (admin.address() as AddressInfo).port;
});
after(() => { store.close(); admin.close(); rmSync(tmp, { recursive: true, force: true }); });

describe("spaces settings", () => {
  it("is off without settings, derives region and public url for DigitalOcean", () => {
    assert.equal(spacesConfigFromEnv({}), null);
    const c = spacesConfigFromEnv({ S3_ENDPOINT: "https://fra1.digitaloceanspaces.com", S3_BUCKET: "mytrend", S3_ACCESS_KEY_ID: "a", S3_SECRET_ACCESS_KEY: "b" })!;
    assert.equal(c.region, "fra1"); assert.equal(c.publicBaseUrl, "https://mytrend.fra1.digitaloceanspaces.com");
    assert.throws(() => spacesConfigFromEnv({ S3_ENDPOINT: "https://x.com/path", S3_BUCKET: "mytrend", S3_ACCESS_KEY_ID: "a", S3_SECRET_ACCESS_KEY: "b" }), /S3_ENDPOINT/);
    assert.throws(() => spacesConfigFromEnv({ S3_ENDPOINT: "https://x.com", S3_BUCKET: "Bad Name", S3_ACCESS_KEY_ID: "a", S3_SECRET_ACCESS_KEY: "b" }), /S3_BUCKET/);
  });
  it("never prints the secret and refuses keys outside the template library", async () => {
    const c = createSpacesClient({ endpoint: "https://x.digitaloceanspaces.com", region: "x", bucket: "b1", accessKeyId: "id", secretAccessKey: "TOPSECRET", publicBaseUrl: "https://b1.x.digitaloceanspaces.com" });
    assert.ok(!String(c).includes("TOPSECRET"));
    await assert.rejects(c.putFile("../outputs/x.mp4", "nofile", "video/mp4", "0".repeat(64)), /invalid storage key/);
  });
});

describe("Add template + Spaces", () => {
  let id = "";
  it("slug ids are safe", () => { assert.equal(slugId("Hero Street ENTRY!"), "hero_street_entry"); assert.equal(slugId("  --  "), ""); assert.ok(slugId("x".repeat(90)).length <= 40); });
  it("creates a template, stores video (private) and poster-less upload in Spaces, lists it in the local API pair", async () => {
    const bad1 = await call(adminPort, "POST", "/__dev/admin/create", JSON.stringify({ title: "", faces: 1 })); assert.equal(bad1.status, 400);
    assert.equal((await call(adminPort, "POST", "/__dev/admin/create", JSON.stringify({ title: "Same", faces: 3 }))).status, 400);
    assert.equal((await call(adminPort, "POST", "/__dev/admin/create", JSON.stringify({ title: "Duo", faces: 2, slot_left: "A", slot_right: "A" }))).status, 400);
    const c = await call(adminPort, "POST", "/__dev/admin/create", JSON.stringify({ title: "Hero Street Entry", faces: 1, description: "Walks in slowly" }));
    assert.equal(c.status, 200); id = c.json.id; assert.equal(id, "hero_street_entry");
    assert.equal((await call(adminPort, "POST", "/__dev/admin/create", JSON.stringify({ title: "Hero Street Entry", faces: 1 }))).json.id, "hero_street_entry_2", "ids stay unique");
    const u = await call(adminPort, "PUT", `/__dev/admin/upload/${id}?filename=a.mp4`, mp4);
    assert.equal(u.status, 200); assert.equal(u.json.upload.spaces.video_key, `template-library/${id}/${sha(mp4)}.mp4`);
    const o = objects.get(`/my-space/template-library/${id}/${sha(mp4)}.mp4`)!; assert.ok(o, "video is in the Space"); assert.deepEqual(o.body, mp4); assert.equal(o.acl, undefined, "the source video is private");
    assert.deepEqual(bad, []);
    const s = (await call(adminPort, "GET", "/__dev/admin/state")).json;
    const row = s.candidates.find((x: any) => x.id === id); assert.ok(row.custom); assert.equal(row.upload.spaces.bucket, "my-space"); assert.equal(s.spaces.configured, true);
    assert.ok(!JSON.stringify(s).includes("secret-never-logged"));
  });
  it("a Spaces outage keeps the local file and shows the error; the publish action retries", async () => {
    const down = http.createServer((q, s) => { q.resume(); s.statusCode = 403; s.end(); }); await new Promise<void>((r) => down.listen(0, "127.0.0.1", r));
    const p = (down.address() as AddressInfo).port;
    const o2: AdminOptions = { ...opts, dir: path.join(tmp, "dev_admin2"), spaces: createSpacesClient({ endpoint: `http://127.0.0.1:${p}`, region: "nyc3", bucket: "my-space", accessKeyId: "AKTEST", secretAccessKey: "s", publicBaseUrl: "https://x.example" }) };
    const h = createAdminHandler(o2); const a2 = http.createServer((q, s) => h(q, s, () => s.end("{}"))); await new Promise<void>((r) => a2.listen(0, "127.0.0.1", r));
    const ap = (a2.address() as AddressInfo).port;
    const c = await call(ap, "POST", "/__dev/admin/create", JSON.stringify({ title: "Offline Test", faces: 1 }));
    const u = await call(ap, "PUT", `/__dev/admin/upload/${c.json.id}?filename=a.mp4`, mp4);
    assert.equal(u.status, 200); assert.equal(u.json.upload.spaces, null); assert.match(u.json.upload.spaces_error, /HTTP 403/);
    assert.equal((await call(ap, "POST", `/__dev/admin/publish/${c.json.id}`)).status, 502);
    down.close(); a2.close();
  });
  it("publish without Spaces settings says what to set", async () => {
    const h = createAdminHandler({ ...opts, dir: path.join(tmp, "dev_admin3"), spaces: null }); const a3 = http.createServer((q, s) => h(q, s, () => s.end("{}"))); await new Promise<void>((r) => a3.listen(0, "127.0.0.1", r));
    const ap = (a3.address() as AddressInfo).port;
    const c = await call(ap, "POST", "/__dev/admin/create", JSON.stringify({ title: "Local Only", faces: 2 }));
    assert.equal((await call(ap, "PUT", `/__dev/admin/upload/${c.json.id}?filename=a.mp4`, mp4)).status, 200);
    const r = await call(ap, "POST", `/__dev/admin/publish/${c.json.id}`); assert.equal(r.status, 409); assert.match(r.json.error, /S3_ENDPOINT/);
    a3.close();
  });
  it("libraryKey layout", () => { assert.equal(libraryKey("a_b", "f".repeat(64), "poster"), "template-library/a_b/" + "f".repeat(12) + ".jpg"); writeFileSync(path.join(tmp, "x"), "x"); });
});
