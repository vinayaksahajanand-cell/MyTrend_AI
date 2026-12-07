// The API's S3 storage (lib/storage_s3.ts) against a LOOPBACK fake S3 server that verifies AWS Signature V4 independently (test/helpers_fake_s3.ts). No network, no account, no bucket.
// Covers: put / head / delete, "only 404 means missing", the pinned checksum behaviour (no checksum or aws-chunked headers), presigned downloads (bytes, headers, Range, tamper, expiry,
// anonymous refusal), key rules, and the API routes on top of it (upload, video link, 410 vs 503).
import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { createHash } from "node:crypto";
import { Readable } from "node:stream";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import { ApiError } from "../lib/errors";
import { setRuntimeForTests } from "../lib/runtime";
import { S3Storage } from "../lib/storage_s3";
import { FakeS3 } from "./helpers_fake_s3";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const ID = "0123456789abcdef01234567";
const OUT = `outputs/${ID}.mp4`, UP = `uploads/${ID}.png`;
const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const video = (n = 3000) => Buffer.from(Array.from({ length: n }, (_, i) => (i * 7 + 3) & 255));
const fake = new FakeS3();
let s3: S3Storage;
const mk = (over: Partial<ConstructorParameters<typeof S3Storage>[0]> = {}, now?: () => Date) =>
  new S3Storage({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey, ...over }, now);

beforeAll(async () => { await fake.start(); s3 = mk(); });
afterAll(async () => { await fake.stop(); });
beforeEach(() => fake.reset());

describe("S3Storage against a fake S3: objects", () => {
  it("writes an object with a signed payload hash and NO checksum or aws-chunked headers (the pinned checksum behaviour)", async () => {
    const body = video();
    await s3.putBytes(OUT, body);
    expect(fake.objects.get(OUT)!.body.equals(body)).toBe(true);
    const r = fake.last("PUT")!;
    expect(r.auth).toBe("header"); expect(r.status).toBe(200);
    expect(r.headers["x-amz-content-sha256"]).toBe(sha(body));                                  // the server checked this against the bytes (BadDigest otherwise)
    expect(Object.keys(r.headers).filter((h) => /^x-amz-(checksum|sdk-checksum|trailer)/.test(h))).toEqual([]);
    expect(r.headers["content-encoding"] ?? "").not.toMatch(/aws-chunked/);
    expect(Number(r.headers["content-length"])).toBe(body.length);
  });

  it("positive control: with the SDK's DEFAULT checksum settings the same upload carries checksum headers, and a stream upload becomes aws-chunked (which the fake refuses); the pinned setting is what keeps both away", async () => {
    const mkClient = (extra = {}) => new S3Client({ region: "auto", endpoint: fake.url, forcePathStyle: true, credentials: { accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey }, maxAttempts: 1, ...extra });
    await mkClient().send(new PutObjectCommand({ Bucket: fake.bucket, Key: OUT, Body: Buffer.from("hello world") }));
    const h = fake.last("PUT")!.headers;
    expect(h["x-amz-checksum-crc32"]).toBeTruthy(); expect(h["x-amz-sdk-checksum-algorithm"]).toBe("CRC32");          // if a future SDK changes its default, update this control
    fake.reset();
    const streamed = await mkClient().send(new PutObjectCommand({ Bucket: fake.bucket, Key: OUT, Body: Readable.from([Buffer.from("hello world")]), ContentLength: 11 })).then(() => 200, (e) => e.$metadata?.httpStatusCode);
    expect(streamed).toBe(501);
    expect(fake.last("PUT")!.headers["x-amz-content-sha256"]).toMatch(/^STREAMING-/);
    expect(fake.objects.size).toBe(0);
    fake.reset();
    await s3.putBytes(OUT, Buffer.from("hello world"));                                                                  // our client: accepted, nothing of that kind sent
    expect(fake.objects.size).toBe(1);
  });

  it("exists is true for a stored object and false ONLY for HTTP 404; delete is idempotent", async () => {
    expect(await s3.exists(OUT)).toBe(false);
    expect(fake.last("HEAD")!.status).toBe(404);
    fake.put(OUT, video());
    expect(await s3.exists(OUT)).toBe(true);
    await s3.delete(OUT); await s3.delete(OUT);                                                  // the second delete finds nothing and must not throw
    expect(await s3.exists(OUT)).toBe(false);
  });

  it("403 (no permission) is NOT 'missing': exists throws SERVICE_UNAVAILABLE without leaking the endpoint", async () => {
    fake.put(OUT, video());
    fake.denyAll(true);
    const e = await s3.exists(OUT).catch((x) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect([e.code, e.status]).toEqual(["SERVICE_UNAVAILABLE", 503]);
    expect(String(e.message) + String(e.detail)).not.toContain(fake.url);
    expect(String(e.message) + String(e.detail)).not.toContain(fake.secretAccessKey);
    fake.denyAll(false);
    expect(await s3.exists(OUT)).toBe(true);
  });

  it("a wrong secret (SignatureDoesNotMatch) and an unknown key id are service errors, never 'missing'", async () => {
    fake.put(OUT, video());
    for (const bad of [mk({ secretAccessKey: "wrong-secret-wrong-secret-wrong-0000" }), mk({ accessKeyId: "AKIAUNKNOWNUNKNOWN99" })]) {
      await expect(bad.exists(OUT)).rejects.toMatchObject({ code: "SERVICE_UNAVAILABLE", status: 503 });
      await expect(bad.putBytes(UP, png(1))).rejects.toBeTruthy();
    }
    expect(fake.objects.has(UP)).toBe(false);
  });

  it("a storage that keeps failing (5xx, after the SDK's own retries) or does not answer is a service error", async () => {
    fake.failNext("HEAD", 503, 20);
    await expect(s3.exists(OUT)).rejects.toMatchObject({ code: "SERVICE_UNAVAILABLE" });
    fake.reset();
    const down = mk({ endpoint: "http://127.0.0.1:9" });                                         // nothing listens there
    await expect(down.exists(OUT)).rejects.toMatchObject({ code: "SERVICE_UNAVAILABLE" });
  });

  it("a short outage is survived (the SDK retries a 5xx)", async () => {
    fake.put(OUT, video());
    fake.failNext("HEAD", 500, 1);
    expect(await s3.exists(OUT)).toBe(true);
  });

  it("round-trips a multi-megabyte object", async () => {
    const big = Buffer.alloc(6 * 1024 * 1024, 7);
    await s3.putBytes(OUT, big);
    expect(sha(fake.objects.get(OUT)!.body)).toBe(sha(big));
  });

  it("invalid keys never reach the network; credentials never appear in toString", async () => {
    const n = fake.requests.length;
    for (const k of ["../x", "uploads/x.jpg", "outputs/ABC.mp4", "/outputs/" + ID + ".mp4", "outputs/" + ID + ".mp4/x"]) {
      await expect(s3.exists(k)).rejects.toBeTruthy();
      await expect(s3.putBytes(k, Buffer.from("x"))).rejects.toBeTruthy();
      await expect(s3.delete(k)).rejects.toBeTruthy();
    }
    expect(fake.requests.length).toBe(n);
    expect(String(s3)).not.toContain(fake.secretAccessKey); expect(String(s3)).not.toContain(fake.accessKeyId);
  });
});

describe("S3Storage against a fake S3: signed downloads", () => {
  it("a presigned link downloads exactly the object, as video/mp4 with an attachment filename, authenticated by the query only", async () => {
    const body = video(5000);
    fake.put(OUT, body);
    const { url, expiresAt } = await s3.signedGetUrl(OUT, 600, "mytrend-clip.mp4");
    expect(url.startsWith(fake.url)).toBe(true);
    expect(expiresAt).toBeGreaterThan(Date.now() / 1000 + 590); expect(expiresAt).toBeLessThan(Date.now() / 1000 + 610);
    const u = new URL(url);
    expect(u.searchParams.get("X-Amz-Expires")).toBe("600");
    expect([...u.searchParams.keys()].filter((k) => /checksum/i.test(k))).toEqual([]);
    const r = await fetch(url);
    expect(r.status).toBe(200);
    expect(Buffer.from(await r.arrayBuffer()).equals(body)).toBe(true);
    expect(r.headers.get("content-type")).toBe("video/mp4");
    expect(r.headers.get("content-disposition")).toBe('attachment; filename="mytrend-clip.mp4"');
    expect(fake.last("GET")!.auth).toBe("query");
  });

  it("supports Range requests (what a <video> element sends)", async () => {
    const body = video(5000);
    fake.put(OUT, body);
    const { url } = await s3.signedGetUrl(OUT, 600, "c.mp4");
    const a = await fetch(url, { headers: { range: "bytes=10-19" } });
    expect(a.status).toBe(206); expect(a.headers.get("content-range")).toBe("bytes 10-19/5000");
    expect(Buffer.from(await a.arrayBuffer()).equals(body.subarray(10, 20))).toBe(true);
    const b = await fetch(url, { headers: { range: "bytes=-5" } });
    expect(b.status).toBe(206); expect(Buffer.from(await b.arrayBuffer()).equals(body.subarray(4995))).toBe(true);
    expect((await fetch(url, { headers: { range: "bytes=9000-" } })).status).toBe(416);
  });

  it("a tampered signature, a different key under the same signature, an expired link and an anonymous request are all refused", async () => {
    fake.put(OUT, video()); fake.put(`outputs/${"f".repeat(24)}.mp4`, video(10));
    const { url } = await s3.signedGetUrl(OUT, 600, "c.mp4");
    const u = new URL(url);
    const sig = u.searchParams.get("X-Amz-Signature")!;
    const tampered = new URL(url); tampered.searchParams.set("X-Amz-Signature", sig.replace(/.$/, sig.endsWith("0") ? "1" : "0"));
    expect((await fetch(tampered)).status).toBe(403);
    const other = new URL(url); other.pathname = other.pathname.replace(ID, "f".repeat(24));
    expect((await fetch(other)).status).toBe(403);                                               // a link for one video cannot be reused for another
    const longer = new URL(url); longer.searchParams.set("X-Amz-Expires", "86400");
    expect((await fetch(longer)).status).toBe(403);                                              // the lifetime is part of the signature
    const old = mk({}, () => new Date(Date.now() - 2 * 3600 * 1000));
    const expired = await old.signedGetUrl(OUT, 60, "c.mp4");
    const rExp = await fetch(expired.url);
    expect(rExp.status).toBe(403); expect(await rExp.text()).toContain("expired");
    const anon = await fetch(`${fake.url}/${fake.bucket}/${OUT}`);
    expect(anon.status).toBe(403);                                                               // the bucket is private
  });

  it("only OUTPUT videos can be signed: uploads and templates are refused before anything is signed", async () => {
    for (const k of [UP, `uploads/${ID}_2.jpg`, "templates/registry.json", "templates/clip.mp4"]) {
      await expect(s3.signedGetUrl(k, 600, "x.mp4")).rejects.toMatchObject({ code: "INTERNAL" });
    }
    await expect(s3.signedGetUrl("../outputs/x", 600, "x.mp4")).rejects.toBeTruthy();
  });
});

describe("the API routes on top of S3 storage", () => {
  let env: TestEnv; let tok: string;
  beforeEach(async () => {
    env = makeEnv(); env.rt.storage = s3; env.rt.localStorage = undefined; setRuntimeForTests(env.rt);
    tok = await mint("11111111-1111-4111-8111-111111111111");
  });
  afterEach(() => env.cleanup());
  const submit = (seed = 1) => call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) });
  const finish = (id: string, withObject = true) => {
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 });
    if (withObject) fake.put(`outputs/${id}.mp4`, video(4000));
  };
  const link = (id: string) => call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } });

  it("an upload lands in the bucket under the worker's key (one photo, and both photos of a duo)", async () => {
    const r = await submit(1);
    expect(r.status).toBe(202);
    const id = r.body.job.job_id as string;
    expect(fake.objects.has(`uploads/${id}.png`)).toBe(true);
    const d = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(2), photo_2: png(3) }) });
    const did = d.body.job.job_id as string;
    expect([fake.objects.has(`uploads/${did}.png`), fake.objects.has(`uploads/${did}_2.png`)]).toEqual([true, true]);
  });

  it("a failing bucket makes the upload a 503 and leaves no photo and no job behind", async () => {
    fake.failNext("PUT", 500, 50);
    const r = await submit(4);
    expect(r.status).toBe(503);
    expect([...fake.objects.keys()].filter((k) => k.startsWith("uploads/"))).toEqual([]);
    expect(env.store.rows.size).toBe(0);
  });

  it("the video link is a presigned URL that downloads the object", async () => {
    const id = (await submit(5)).body.job.job_id as string;
    finish(id);
    const r = await link(id);
    expect(r.status).toBe(200);
    expect(r.body.download_url.startsWith(fake.url)).toBe(true);
    expect(r.body.content_type).toBe("video/mp4");
    const bytes = Buffer.from(await (await fetch(r.body.download_url)).arrayBuffer());
    expect(bytes.equals(fake.objects.get(`outputs/${id}.mp4`)!.body)).toBe(true);
  });

  it("a missing object is 410 VIDEO_UNAVAILABLE, but a bucket the API cannot read is 503, never 410", async () => {
    const id = (await submit(6)).body.job.job_id as string;
    finish(id, false);
    expect((await link(id)).status).toBe(410);                                                   // 404: the object really is gone
    finish(id);
    fake.denyAll(true);
    const denied = await link(id);
    expect(denied.status).toBe(503); expect(denied.body.error.code).toBe("SERVICE_UNAVAILABLE");
    fake.denyAll(false);
    fake.failNext("HEAD", 503, 20);
    expect((await link(id)).status).toBe(503);
    fake.reset(); fake.put(`outputs/${id}.mp4`, video(10));
    expect((await link(id)).status).toBe(200);
  });
});
