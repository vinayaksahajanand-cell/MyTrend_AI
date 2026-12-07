// CROSS-LANGUAGE storage contract: the API's S3 client (TypeScript, AWS SDK) and the worker's S3 client (Python, standard library, REAL worker code) use the SAME bucket on a loopback fake S3 server
// that verifies AWS Signature V4 independently. Proves, without any account, bucket or network: the photo the API writes is the photo the worker reads, the video the worker writes is the video the API
// signs and serves, deletes agree, paging and the key rules agree, and both clients authenticate correctly and send no checksum or streaming headers. Skipped when no Python 3 is found.
import { execFile, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { promisify } from "node:util";
import path from "node:path";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { S3Storage } from "../../lib/storage_s3";
import { FakeS3 } from "../helpers_fake_s3";
import { jpeg } from "../helpers";

function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) {
    try { return execFileSync(cmd, [...pre, "-c", "import sys;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ }
  }
  return null;
}
const PY = findPython();
const execFileAsync = promisify(execFile);          // ASYNC on purpose: the fake S3 server lives in this process, a blocking child process would starve it
const d = PY ? describe : describe.skip;
const HELPER = path.resolve(__dirname, "s3_worker_side.py");
const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
const idn = (n: number) => n.toString(16).padStart(24, "0");

d("API (TypeScript) <-> worker (Python) storage contract over S3", () => {
  const fake = new FakeS3({ pageSize: 2 });
  let api: S3Storage; let tmp: string;
  beforeAll(async () => { await fake.start(); api = new S3Storage({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey }); tmp = mkdtempSync(path.join(tmpdir(), "s3c-")); });
  afterAll(async () => { await fake.stop(); rmSync(tmp, { recursive: true, force: true }); });
  beforeEach(() => fake.reset());

  const run = async (env: NodeJS.ProcessEnv, op: string, args: string[]) => (await execFileAsync(PY!, ["-I", HELPER, op, ...args], { env, encoding: "utf8", timeout: 60000 })).stdout;
  const goodEnv = () => ({ ...process.env, S3_ENDPOINT: fake.url, S3_BUCKET: fake.bucket, S3_ACCESS_KEY_ID: fake.accessKeyId, S3_SECRET_ACCESS_KEY: fake.secretAccessKey, S3_REGION: "auto" });
  const worker = async (op: string, ...args: string[]) => JSON.parse((await run(goodEnv(), op, args)).trim().split("\n").pop()!) as Record<string, any>;

  it("the photo the API writes is exactly the photo the worker reads; the worker's delete is seen by the API", async () => {
    const photo = jpeg(640, 480, 5000, 3), key = `uploads/${idn(1)}.jpg`;
    await api.putBytes(key, photo);
    const dest = path.join(tmp, "photo.jpg");
    expect(await worker("get", key, dest)).toMatchObject({ ok: true, bytes: photo.length });
    expect(sha(readFileSync(dest))).toBe(sha(photo));
    expect(await worker("exists", key)).toMatchObject({ ok: true, exists: true });
    const listed = await worker("list", "uploads");
    expect(listed.keys.map((k: [string, number]) => k[0])).toEqual([key]);
    expect(Math.abs(listed.keys[0][1] - Date.now() / 1000)).toBeLessThan(120);                    // LastModified parsed into a sane timestamp
    expect(await worker("delete", key)).toMatchObject({ ok: true, existed: true });
    expect(await api.exists(key)).toBe(false);
    expect(await worker("delete", key)).toMatchObject({ ok: true, existed: false });                     // idempotent on both sides
  });

  it("the video the worker writes is exactly the video the API signs and serves (including Range)", async () => {
    const video = Buffer.from(Array.from({ length: 300_000 }, (_, i) => (i * 13 + 5) & 255)), key = `outputs/${idn(2)}.mp4`;
    const src = path.join(tmp, "out.mp4"); writeFileSync(src, video);
    expect(await worker("put-file", key, src)).toMatchObject({ ok: true });
    expect(await api.exists(key)).toBe(true);
    const { url } = await api.signedGetUrl(key, 600, "mytrend-test.mp4");
    const r = await fetch(url);
    expect(r.status).toBe(200); expect(r.headers.get("content-type")).toBe("video/mp4");
    expect(sha(Buffer.from(await r.arrayBuffer()))).toBe(sha(video));
    const part = await fetch(url, { headers: { range: "bytes=1000-1999" } });
    expect(part.status).toBe(206); expect(Buffer.from(await part.arrayBuffer()).equals(video.subarray(1000, 2000))).toBe(true);
    await api.delete(key);
    expect(await worker("exists", key)).toMatchObject({ ok: true, exists: false });
    expect(await worker("get", key, path.join(tmp, "gone.mp4"))).toMatchObject({ ok: false, error: "StorageNotFound" });
  });

  it("paging and the key rules agree: the worker lists every key the API wrote across pages and ignores foreign objects", async () => {
    const keys = [1, 2, 3, 4, 5].map((n) => `uploads/${idn(n)}.png`);
    for (const k of keys) await api.putBytes(k, Buffer.from("x" + k));
    fake.put("uploads/readme.txt", Buffer.from("not ours")); fake.put("templates/clip.mp4", Buffer.from("t"));
    const out = await worker("list", "uploads");
    expect(out.keys.map((k: [string, number]) => k[0])).toEqual(keys);                             // 5 keys over 3 pages of 2, sorted, nothing foreign
    expect(fake.requests.filter((q) => q.method === "GET" && q.query["list-type"] === "2").length).toBe(3);
    expect((await worker("list", "outputs")).keys).toEqual([]);
    expect(await worker("list", "templates")).toMatchObject({ ok: false, error: "StorageError" });     // the worker only lists uploads and outputs
  });

  it("both clients authenticate correctly and neither sends a checksum or streaming header", async () => {
    const key = `uploads/${idn(9)}.png`, src = path.join(tmp, "p.png"); writeFileSync(src, Buffer.from("png-bytes"));
    await api.putBytes(key, Buffer.from("api-bytes"));
    await worker("put-file", `uploads/${idn(10)}.png`, src); await worker("get", key, path.join(tmp, "g.png")); await worker("exists", key); await worker("list", "uploads"); await worker("delete", `uploads/${idn(10)}.png`);
    await api.exists(key); await api.delete(key);
    expect(fake.requests.length).toBeGreaterThanOrEqual(8);
    for (const q of fake.requests) {
      expect(q.auth, `${q.method} ${q.path}`).toBe("header");
      expect([200, 204].includes(q.status), `${q.method} ${q.path} -> ${q.status}`).toBe(true);
      expect(Object.keys(q.headers).filter((h) => /^x-amz-(checksum|sdk-checksum|trailer)/.test(h)), `${q.method} ${q.path}`).toEqual([]);
      expect(q.headers["x-amz-content-sha256"]).toMatch(/^([0-9a-f]{64})$/);                       // a signed payload hash, never STREAMING-* or UNSIGNED
    }
  });

  it("a wrong secret is refused for the worker too, without printing any credential", async () => {
    fake.put(`uploads/${idn(11)}.png`, Buffer.from("x"));
    const raw = await run({ ...goodEnv(), S3_SECRET_ACCESS_KEY: "wrong-secret-wrong-secret-0000000000" }, "exists", [`uploads/${idn(11)}.png`]);
    const out = JSON.parse(raw.trim().split("\n").pop()!);
    expect(out).toMatchObject({ ok: false, error: "StorageError" });
    expect(raw).not.toContain("wrong-secret"); expect(raw).not.toContain(fake.secretAccessKey);
    expect(fake.last()!.status).toBe(403);
  });

  it("the worker sees a 403 as an error too (a token without permission is never 'missing')", async () => {
    fake.put(`uploads/${idn(12)}.png`, Buffer.from("x"));
    fake.denyAll(true);
    expect(await worker("exists", `uploads/${idn(12)}.png`)).toMatchObject({ ok: false, error: "StorageError" });
    await expect(api.exists(`uploads/${idn(12)}.png`)).rejects.toMatchObject({ code: "SERVICE_UNAVAILABLE" });   // both sides agree
    fake.denyAll(false);
  });
});
