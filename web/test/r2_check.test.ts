// web/scripts/r2-check.mjs (the owner-run real-bucket check) tested against the loopback fake S3 (no network, no account, no credential of any real service).
import { execFile } from "node:child_process";
import path from "node:path";
import { promisify } from "node:util";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { CHECK_NAMES, runR2Check, type R2CheckConfig } from "../scripts/lib/r2check.mjs";
import { FakeS3 } from "./helpers_fake_s3";

const execFileAsync = promisify(execFile);          // async on purpose: the fake server lives in this process
const E = (o: Record<string, string | undefined>) => o as NodeJS.ProcessEnv;
const SCRIPT = path.resolve(__dirname, "..", "scripts", "r2-check.mjs");
const ORIGIN = "https://app.example.com";
const GOOD_CORS = [{ origins: [ORIGIN], methods: ["GET", "HEAD"], headers: ["range"], expose: ["Content-Length", "Content-Range", "Accept-Ranges"], maxAge: 3600 }];
const GOOD_LC = [{ id: "u", prefix: "uploads/", days: 1 }, { id: "o", prefix: "outputs/", days: 30 }];

describe("r2-check.mjs against the fake S3", () => {
  const fake = new FakeS3();
  beforeAll(async () => { await fake.start(); });
  afterAll(async () => { await fake.stop(); });
  beforeEach(() => { fake.reset(); fake.setCors(GOOD_CORS); fake.setLifecycle(GOOD_LC); });

  const cfg = (o: Partial<R2CheckConfig> = {}): R2CheckConfig => ({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey, origins: [ORIGIN], retentionDays: 30, ...o });
  async function run(o: Partial<R2CheckConfig> = {}) {
    const lines: string[] = []; const r = await runR2Check(cfg(o), { out: (l) => lines.push(l) });
    const st = (n: number) => r.results.find((x) => x.name === CHECK_NAMES[n])!;
    return { r, lines, text: lines.join("\n"), st };
  }
  const statuses = (r: { results: { name: string; status: string }[] }) => Object.fromEntries(r.results.map((x) => [x.name, x.status]));

  it("a correctly configured bucket passes every check, leaves nothing behind and prints no secret", async () => {
    const { r, text } = await run();
    expect(r.results.length).toBe(CHECK_NAMES.length);
    expect(r.results.map((x) => x.name)).toEqual(CHECK_NAMES);
    expect(r.results.filter((x) => x.status !== "PASS").map((x) => `${x.name}: ${x.note}`)).toEqual([]);
    expect(r).toMatchObject({ pass: CHECK_NAMES.length, fail: 0, skip: 0 });
    expect(fake.objects.size).toBe(0);                                                       // everything it created was deleted
    for (const secret of [fake.secretAccessKey, fake.secretAccessKey + "x", fake.accessKeyId, fake.url, "127.0.0.1", "X-Amz-Signature", "X-Amz-Credential"]) expect(text).not.toContain(secret);
    expect(text).toMatch(/RESULT: 23 passed, 0 failed, 0 skipped/);
  });

  it("only writes synthetic bytes under keys that follow the API's key rules, and never touches templates/", async () => {
    await run();
    const writes = fake.requests.filter((q) => q.method === "PUT");
    expect(writes.length).toBe(3);
    for (const q of writes) expect(q.path).toMatch(new RegExp(`^/${fake.bucket}/(uploads/[0-9a-f]{24}\\.png|outputs/[0-9a-f]{24}\\.mp4)$`));
    expect(fake.requests.some((q) => q.path.includes("templates/"))).toBe(false);
    for (const q of fake.requests.filter((x) => x.auth === "header")) expect(Object.keys(q.headers).filter((h) => /^x-amz-(checksum|sdk-checksum|trailer)/.test(h))).toEqual([]);
  });

  it("a PUBLIC bucket is a FAIL (anonymous GET and listing succeed)", async () => {
    fake.publicRead = true;
    const { r, st } = await run();
    expect(st(10).status).toBe("FAIL"); expect(st(11).status).toBe("FAIL");
    expect(r.fail).toBe(2);
  });

  it("missing CORS and lifecycle settings are FAILs with a clear reason", async () => {
    fake.setCors(null); fake.setLifecycle(null);
    const { st } = await run();
    expect(st(13).status).toBe("FAIL"); expect(st(13).note).toContain("preflight status 403");
    expect(st(14).status).toBe("FAIL");
    expect(st(15).status).toBe("PASS");                                                      // nothing allowed = unknown origin not allowed
    expect(st(16).note).toContain("NoSuchCORSConfiguration");
    for (const n of [17, 18, 19]) { expect(st(n).status).toBe("FAIL"); expect(st(n).note).toContain("NoSuchLifecycleConfiguration"); }
  });

  it("a token that cannot read bucket settings gives SKIP (not PASS, not FAIL) for those checks only; 'unsupported' too", async () => {
    for (const mode of ["denied", "unsupported"] as const) {
      fake.configAccess = mode;
      const { r, st } = await run();
      for (const n of [16, 17, 18, 19]) { expect(st(n).status).toBe("SKIP"); expect(st(n).note).toContain("dashboard"); }
      expect(r).toMatchObject({ fail: 0, skip: 4 });
      expect(st(13).status).toBe("PASS");                                                    // the live CORS preflight still proves the browser behaviour
    }
  });

  it("--skip-config style: settings checks are SKIP, everything else runs", async () => {
    const { r } = await run({ skipConfig: true });
    expect(r).toMatchObject({ fail: 0, skip: 4 });
  });

  it("CORS mistakes are caught: wildcard origin, missing Range, missing exposed header, GET-only", async () => {
    fake.setCors([{ ...GOOD_CORS[0], origins: ["*"] }]);
    let x = await run(); expect(x.st(13).note).toContain("allow-origin is *"); expect(x.st(15).status).toBe("FAIL");
    fake.setCors([{ ...GOOD_CORS[0], headers: ["content-type"] }]);
    x = await run(); expect(x.st(13).status).toBe("FAIL"); expect(x.st(16).note).toContain("Range");
    fake.setCors([{ ...GOOD_CORS[0], expose: ["Content-Length"] }]);
    x = await run(); expect(x.st(14).status).toBe("FAIL"); expect(x.st(14).note).toContain("content-range"); expect(x.st(16).note).toContain("ExposeHeaders");
    fake.setCors([{ ...GOOD_CORS[0], methods: ["GET"] }]);
    x = await run(); expect(x.st(16).note).toContain("GET and HEAD");
  });

  it("without an app origin the CORS checks are SKIP, not PASS", async () => {
    const { st } = await run({ origins: [] });
    for (const n of [13, 14, 16]) expect(st(n).status).toBe("SKIP");
    expect(st(15).status).toBe("PASS");
  });

  it("lifecycle mistakes are caught: uploads kept 2 days, outputs differ from the retention, a rule that would delete templates/, a disabled rule", async () => {
    fake.setLifecycle([{ id: "u", prefix: "uploads/", days: 2 }, { id: "o", prefix: "outputs/", days: 30 }]);
    let x = await run(); expect(x.st(17).status).toBe("FAIL"); expect(x.st(17).note).toContain("2 days");
    fake.setLifecycle([{ id: "u", prefix: "uploads/", days: 1 }, { id: "o", prefix: "outputs/", days: 60 }]);
    x = await run(); expect(x.st(18).status).toBe("FAIL"); expect(x.st(18).note).toContain("VIDEO_RETENTION_DAYS is 30");
    x = await run({ retentionDays: null }); expect(x.st(18).status).toBe("PASS"); expect(x.st(18).note).toContain("rule says 60");
    fake.setLifecycle([...GOOD_LC, { id: "all", prefix: "", days: 7 }]);
    x = await run(); expect(x.st(19).status).toBe("FAIL"); expect(x.st(19).note).toContain("templates/");
    fake.setLifecycle([{ id: "u", prefix: "uploads/", days: 1, enabled: false }, { id: "o", prefix: "outputs/", days: 30 }]);
    x = await run(); expect(x.st(17).note).toContain("no enabled rule");
  });

  it("a wrong secret fails the first check, skips the dependent ones and prints no secret", async () => {
    const { r, text, st } = await run({ secretAccessKey: "wrong-secret-wrong-secret-0000000000" });
    expect(st(0).status).toBe("FAIL"); expect(st(0).note).toContain("http 403");
    expect(r.fail).toBeGreaterThan(0);
    expect(text).not.toContain("wrong-secret"); expect(text).not.toContain(fake.secretAccessKey);
    expect(fake.objects.size).toBe(0);
  });

  it("a storage outage mid-run is reported, does not crash, and the run still cleans up", async () => {
    fake.failNext("DELETE", 503, 6);                                                        // the delete checks fail, then cleanup retries the SDK (2 attempts)
    const { r, st } = await run();
    expect(st(20).status).toBe("FAIL");
    expect(r.fail).toBeGreaterThan(0);
  });

  it("an object token that cannot read objects is not mistaken for 'missing': head 403 -> the missing-key check FAILs", async () => {
    fake.denyAll(true);
    const { st, text } = await run();
    expect(st(0).status).toBe("FAIL"); expect(st(3).status).toBe("FAIL"); expect(st(3).note).toContain("403");
    expect(text).not.toContain(fake.secretAccessKey);
  });

  it("every check name is unique and the CLI plan lists them all without any network access", async () => {
    expect(new Set(CHECK_NAMES).size).toBe(CHECK_NAMES.length);
    const { stdout } = await execFileAsync(process.execPath, [SCRIPT, "--plan"], { env: E({ PATH: process.env.PATH }) });
    for (const n of CHECK_NAMES) expect(stdout).toContain(n);
  });

  it("the CLI runs against the fake: exit 0, reads origins and retention from the environment, prints no secret", async () => {
    const env = E({ PATH: process.env.PATH, S3_ENDPOINT: fake.url, S3_BUCKET: fake.bucket, S3_ACCESS_KEY_ID: fake.accessKeyId, S3_SECRET_ACCESS_KEY: fake.secretAccessKey, R2_CHECK_ORIGINS: ORIGIN + "/", VIDEO_RETENTION_DAYS: "30" });
    const { stdout, stderr } = await execFileAsync(process.execPath, [SCRIPT], { env, timeout: 60000 });
    expect(stdout).toMatch(/RESULT: 23 passed, 0 failed, 0 skipped/);
    for (const s of [fake.secretAccessKey, fake.accessKeyId, fake.url, "127.0.0.1"]) { expect(stdout).not.toContain(s); expect(stderr).not.toContain(s); }
    fake.setLifecycle(null);
    await expect(execFileAsync(process.execPath, [SCRIPT], { env, timeout: 60000 })).rejects.toMatchObject({ code: 1 });       // a FAIL gives exit 1
  });

  it("the CLI refuses unsafe or incomplete configuration before any network access (exit 2)", async () => {
    const base = { PATH: process.env.PATH, S3_BUCKET: "mytrend-prod", S3_ACCESS_KEY_ID: "AKIATESTTESTTEST0001", S3_SECRET_ACCESS_KEY: "s".repeat(40) };
    const cases: [Record<string, string>, RegExp][] = [
      [{}, /configuration missing: S3_ENDPOINT/],
      [{ S3_ENDPOINT: "http://example.com" }, /must be https/],
      [{ S3_ENDPOINT: "https://example.com/mytrend-prod" }, /no path/],
      [{ S3_ENDPOINT: "https://example.com", R2_CHECK_ORIGINS: "https://app.example.com/path" }, /origin must look like/],
      [{ S3_ENDPOINT: "https://example.com", VIDEO_RETENTION_DAYS: "0" }, /whole number/],
    ];
    for (const [extra, re] of cases) {
      const e = await execFileAsync(process.execPath, [SCRIPT], { env: E({ ...base, ...extra }) }).then(() => null, (x) => x);
      expect(e, JSON.stringify(extra)).toMatchObject({ code: 2 });
      expect(e.stderr).toMatch(re); expect(e.stderr).not.toContain(base.S3_SECRET_ACCESS_KEY);
    }
  });
});
