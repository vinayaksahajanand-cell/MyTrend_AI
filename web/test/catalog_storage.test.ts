import { mkdtempSync, rmSync, writeFileSync, utimesSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { Catalog, build } from "../lib/catalog";
import { ApiError } from "../lib/errors";
import { LocalStorage, validateKey } from "../lib/storage";
import { S3Storage } from "../lib/storage_s3";
import { BASE, FIXTURES, TEST_SECRET } from "./helpers";

const reg = (over: object = {}) => ({ id: "t1", frames: 100, fps: 25, width: 720, height: 1280, ...over });

describe("catalog", () => {
  it("lists only templates that are in BOTH the registry (active) and the catalog, in catalog order, without internals", () => {
    const c = new Catalog(path.join(FIXTURES, "registry.json"), path.join(FIXTURES, "catalog.json"));
    expect(c.list().map((t) => t.id)).toEqual(["solo_a", "solo_b", "duo_a"]);          // hidden_x (registry only) and off_y (inactive) are invisible
    expect(c.get("hidden_x")).toBeNull();
    expect(c.get("off_y")).toBeNull();
    expect(c.get("nope")).toBeNull();
    const a = c.get("solo_a")!;
    expect(a).toEqual({ id: "solo_a", title: "Solo A", description: "A one-person test template.", faces: 1, type: "solo", category: null, duration_s: 5.4, width: 720, height: 1280, preview_url: "https://example.invalid/previews/solo_a.jpg", section: "main" });
    expect(Object.keys(a)).not.toContain("sha256");                                       // no file path, hash or mask ever reaches the app
    expect(c.get("duo_a")).toMatchObject({ faces: 2, duration_s: 10, slot_labels: ["Person on the left", "Person on the right"] });
    expect(c.get("solo_b")).toMatchObject({ faces: 1, preview_url: null });
  });

  it("refuses an inconsistent catalog (fails closed)", () => {
    const cat = (t: any) => ({ templates: { t1: t } });
    expect(() => build({ templates: [reg({ faces: 2 })] }, cat({ title: "x" }))).toThrow(/slot_labels/);                           // duo without labels
    expect(() => build({ templates: [reg({ faces: 2 })] }, cat({ title: "x", slot_labels: ["a", "a"] }))).toThrow(/slot_labels/);   // identical labels
    expect(() => build({ templates: [reg()] }, cat({ title: "x", slot_labels: ["a", "b"] }))).toThrow(/only belong/);              // labels on a one-person template
    expect(() => build({ templates: [reg({ faces: 3 })] }, cat({ title: "x" }))).toThrow(/faces/);
    expect(() => build({ templates: [reg({ id: "Bad Id!" })] }, { templates: {} })).toThrow(/invalid template id/);
    expect(() => build({ templates: [reg(), reg()] }, cat({ title: "x" }))).toThrow(/duplicate/);
    expect(() => build({ templates: [reg()] }, cat({ title: "" }))).toThrow(/title/);
    expect(() => build({ templates: [reg()] }, cat({ title: "x", preview_url: "http://insecure.invalid/a.jpg" }))).toThrow(/https/);
    expect(() => build({ templates: [reg({ fps: 0 })] }, cat({ title: "x" }))).toThrow(/numbers/);
  });

  it("picks up a changed catalog file without a restart, and keeps the last good catalog if the new file is broken", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "cat-"));
    try {
      const rp = path.join(dir, "r.json"), cp = path.join(dir, "c.json");
      writeFileSync(rp, JSON.stringify({ templates: [reg()] })); writeFileSync(cp, JSON.stringify({ templates: { t1: { title: "One" } } }));
      const c = new Catalog(rp, cp);
      expect(c.list().map((t) => t.title)).toEqual(["One"]);
      writeFileSync(cp, JSON.stringify({ templates: { t1: { title: "Renamed" } } })); utimesSync(cp, new Date(), new Date(Date.now() + 5000));
      expect(c.list().map((t) => t.title)).toEqual(["Renamed"]);
      writeFileSync(cp, "{ not json"); utimesSync(cp, new Date(), new Date(Date.now() + 10000));
      expect(c.list().map((t) => t.title)).toEqual(["Renamed"]);                         // last good catalog still served
      expect(() => new Catalog(rp, cp)).toThrow();                                       // but a NEW start refuses a broken file
    } finally { rmSync(dir, { recursive: true, force: true }); }
  });
});

describe("storage keys", () => {
  it("accept exactly the worker's key shapes", () => {
    for (const k of ["uploads/" + "a".repeat(24) + ".jpg", "uploads/" + "0".repeat(24) + "_2.png", "outputs/" + "f".repeat(24) + ".mp4", "templates/solo_a.mp4", "templates/registry.json"]) expect(validateKey(k)).toBe(k);
  });
  it("refuse anything else (traversal, absolute, wrong shape, wrong case)", () => {
    for (const k of ["../etc/passwd", "uploads/../x.jpg", "/uploads/" + "a".repeat(24) + ".jpg", "uploads/" + "A".repeat(24) + ".jpg", "uploads/short.jpg", "uploads/" + "a".repeat(24) + ".gif", "other/" + "a".repeat(24) + ".jpg", "uploads/" + "a".repeat(24) + ".jpg\n", "outputs/" + "a".repeat(24) + "_2.mp4", ""]) {
      expect(() => validateKey(k), k).toThrow();
    }
  });
});

describe("local storage and signed links", () => {
  const dirs: string[] = [];
  afterEach(() => { for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true }); });
  const mk = (now = () => 1_800_000_000) => { const d = mkdtempSync(path.join(tmpdir(), "ls-")); dirs.push(d); return new LocalStorage(d, BASE, TEST_SECRET, now); };
  const KEY = "outputs/" + "ab".repeat(12) + ".mp4";

  it("writes, finds and deletes a file under the same layout the Python worker uses; delete is idempotent", async () => {
    const s = mk();
    await s.putBytes(KEY, Buffer.from("video"));
    expect(await s.exists(KEY)).toBe(true);
    await s.delete(KEY); await s.delete(KEY);
    expect(await s.exists(KEY)).toBe(false);
    await expect(s.putBytes("../x.mp4", Buffer.from("x"))).rejects.toThrow();
  });
  it("a signed link resolves to the file, until it expires", async () => {
    let t = 1_800_000_000; const s = mk(() => t);
    await s.putBytes(KEY, Buffer.from("video"));
    const { url, expiresAt } = await s.signedGetUrl(KEY, 600, "mytrend-x.mp4");
    expect(expiresAt).toBe(1_800_000_600);
    const token = url.split("/v1/media/")[1];
    expect((await s.resolveToken(token)).filename).toBe("mytrend-x.mp4");
    t += 601;
    await expect(s.resolveToken(token)).rejects.toMatchObject({ code: "NOT_FOUND" });
  });
  it("a tampered or foreign token is refused", async () => {
    const s = mk(); await s.putBytes(KEY, Buffer.from("video"));
    const token = (await s.signedGetUrl(KEY, 600, "a.mp4")).url.split("/v1/media/")[1];
    const [p, sig] = token.split(".");
    const forged = Buffer.from(JSON.stringify({ k: "outputs/" + "cd".repeat(12) + ".mp4", e: 1_900_000_000, f: "a.mp4" })).toString("base64url");
    for (const bad of [`${forged}.${sig}`, `${p}.${sig.slice(0, -2)}AA`, `${p}.`, "garbage", `${p}`, `${p}.${sig}.extra`]) await expect(s.resolveToken(bad), bad).rejects.toBeInstanceOf(ApiError);
    const other = new LocalStorage(dirs[0], BASE, "a-completely-different-signing-secret-0123456789");
    await expect(other.resolveToken(token)).rejects.toBeInstanceOf(ApiError);
  });
  it("only OUTPUT videos can ever be served (an upload key signed by mistake is refused)", async () => {
    const s = mk(); const up = "uploads/" + "ab".repeat(12) + ".jpg"; await s.putBytes(up, Buffer.from("photo"));
    const token = (await s.signedGetUrl(up, 600, "a.mp4")).url.split("/v1/media/")[1];
    await expect(s.resolveToken(token)).rejects.toMatchObject({ code: "NOT_FOUND" });
  });
  it("a deleted file gives VIDEO_UNAVAILABLE, and a short signing secret is refused", async () => {
    const s = mk(); await s.putBytes(KEY, Buffer.from("v"));
    const token = (await s.signedGetUrl(KEY, 600, "a.mp4")).url.split("/v1/media/")[1];
    await s.delete(KEY);
    await expect(s.resolveToken(token)).rejects.toMatchObject({ code: "VIDEO_UNAVAILABLE" });
    expect(() => new LocalStorage(dirs[0], BASE, "short")).toThrow(/too short/);
  });
});

describe("S3 / R2 storage (no network: construction and signing only)", () => {
  const cfg = { endpoint: "https://acct.r2.example.invalid", bucket: "mytrend-videos", accessKeyId: "AKIDEXAMPLE", secretAccessKey: "SECRETEXAMPLEKEY0123456789" };
  const KEY = "outputs/" + "ab".repeat(12) + ".mp4";
  it("produces a SigV4 presigned GET link that expires, forces download, and contains no secret", async () => {
    const s = new S3Storage(cfg, () => new Date("2026-12-02T10:00:00Z"));
    const { url, expiresAt } = await s.signedGetUrl(KEY, 600, "mytrend-x.mp4");
    const u = new URL(url);
    expect(u.host).toBe("acct.r2.example.invalid");
    expect(u.pathname).toBe(`/mytrend-videos/${KEY}`);
    expect(u.searchParams.get("X-Amz-Algorithm")).toBe("AWS4-HMAC-SHA256");
    expect(u.searchParams.get("X-Amz-Expires")).toBe("600");
    expect(u.searchParams.get("X-Amz-Date")).toBe("20261202T100000Z");
    expect(u.searchParams.get("X-Amz-Signature")).toMatch(/^[0-9a-f]{64}$/);
    expect(u.searchParams.get("response-content-disposition")).toContain("attachment");
    expect(url).not.toContain(cfg.secretAccessKey);
    expect(expiresAt).toBe(Math.floor(new Date("2026-12-02T10:00:00Z").getTime() / 1000) + 600);
  });
  it("refuses to sign anything but an output video, and never prints credentials", async () => {
    const s = new S3Storage(cfg);
    await expect(s.signedGetUrl("uploads/" + "ab".repeat(12) + ".jpg", 600, "a.mp4")).rejects.toThrow();
    await expect(s.signedGetUrl("../x", 600, "a.mp4")).rejects.toThrow();
    expect(String(s)).not.toContain(cfg.secretAccessKey);
    expect(String(s)).not.toContain(cfg.accessKeyId);
  });
  it("validates its configuration", () => {
    expect(() => new S3Storage({ ...cfg, endpoint: "ftp://x" })).toThrow();
    expect(() => new S3Storage({ ...cfg, endpoint: "https://x.invalid/path" })).toThrow();
    expect(() => new S3Storage({ ...cfg, bucket: "Bad Bucket" })).toThrow();
    expect(() => new S3Storage({ ...cfg, accessKeyId: "" })).toThrow();
  });
});
