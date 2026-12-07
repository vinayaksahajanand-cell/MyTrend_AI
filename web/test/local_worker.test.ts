// Local worker integration pieces: the shared-SQLite job store, the loopback-only HTTP notifier, and their wiring in runtimeFromEnv (development only; refused in production).
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it } from "vitest";
import { SqliteJobStore } from "../lib/db_sqlite";
import { MemoryJobStore } from "../lib/db";
import { runtimeFromEnv } from "../lib/runtime";
import { LocalHttpNotifier, parseLoopbackUrl } from "../lib/worker_http";
import { FIXTURES, ISSUER, TEST_SECRET } from "./helpers";

const dirs: string[] = []; const servers: Server[] = [];
const tmp = () => { const d = mkdtempSync(path.join(tmpdir(), "lw-")); dirs.push(d); return d; };
afterEach(() => { for (const s of servers.splice(0)) s.close(); for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); });
const id = (n: number) => n.toString(16).padStart(24, "0");
const job = (n: number, extra: Partial<{ idemKey: string; inputKey2: string | null }> = {}) => ({ id: id(n), templateId: "solo_a", idemKey: extra.idemKey ?? "k" + n, inputKey: `uploads/${id(n)}.jpg`, inputKey2: extra.inputKey2 ?? null });

describe("SqliteJobStore (job state shared with a local worker)", () => {
  it("creates queued rows, is idempotent per live key and enforces the per-user active cap, like the other stores", async () => {
    const s = new SqliteJobStore(path.join(tmp(), "jobs.sqlite"));
    expect(await s.create("u1", job(1))).toEqual({ jobId: id(1), created: true });
    expect(await s.create("u1", job(2, { idemKey: "k1" }))).toEqual({ jobId: id(1), created: false });
    expect(await s.create("u1", job(3))).toMatchObject({ created: true });
    await expect(s.create("u1", job(4))).rejects.toMatchObject({ code: "TOO_MANY_JOBS" });
    expect(await s.create("u2", job(5))).toMatchObject({ created: true });                     // another user is not affected
    expect(await s.getForUser(id(1), "u1")).toMatchObject({ state: "queued", progress: 0, template_id: "solo_a", output_key: null, error_code: null, finished_at: null });
    expect(await s.getForUser(id(1), "u2")).toBeNull();                                         // someone else's id looks missing
    expect(await s.ping()).toBe(true);
    await s.close();
  });

  it("stores the second photo key of a two-person job and exposes only the public columns", async () => {
    const s = new SqliteJobStore(path.join(tmp(), "jobs.sqlite"));
    await s.create("u1", job(1, { inputKey2: `uploads/${id(1)}_2.png` }));
    const row = await s.getForUser(id(1), "u1");
    expect(Object.keys(row!).sort()).toEqual(["created_at", "error_code", "finished_at", "id", "output_key", "progress", "state", "template_id", "user_id"]);
    await s.close();
  });

  it("lists newest first and pages with a cursor in the same order as the in-memory store", async () => {
    const file = path.join(tmp(), "jobs.sqlite");
    let t = 1000; const clock = () => t++;
    const sq = new SqliteJobStore(file, clock); const mem = new MemoryJobStore({ now: clock });
    const raw = new ((process as unknown as { getBuiltinModule: (n: string) => { DatabaseSync: new (p: string) => { exec(s: string): void; close(): void } } }).getBuiltinModule("node:sqlite").DatabaseSync)(file);
    t = 1000; for (let i = 1; i <= 5; i++) { await sq.create("u1", job(i)); raw.exec(`UPDATE jobs SET state='completed' WHERE id='${id(i)}'`); }     // the worker finishing a job
    t = 1000; for (let i = 1; i <= 5; i++) { await mem.create("u1", job(i)); mem.setState(id(i), { state: "completed" }); }
    const walk = async (st: SqliteJobStore | MemoryJobStore) => { const ids: string[] = []; let cur: string | null = null; do { const pg: { rows: { id: string }[]; nextCursor: string | null } = await st.listForUser("u1", 2, cur); ids.push(...pg.rows.map((r) => r.id)); cur = pg.nextCursor; } while (cur); return ids; };
    expect(await walk(sq)).toEqual([5, 4, 3, 2, 1].map(id));
    expect(await walk(sq)).toEqual(await walk(mem));
    raw.close();
    await sq.close();
  });

  it("one report per user and job; a job of another user cannot be reported", async () => {
    const s = new SqliteJobStore(path.join(tmp(), "jobs.sqlite"));
    await s.create("u1", job(1));
    expect(await s.createReport("u1", id(1), "solo_a", "bad")).toBe(true);
    expect(await s.createReport("u1", id(1), "solo_a", "again")).toBe(true);
    expect(await s.createReport("u2", id(1), "solo_a", "x")).toBe(false);
    await s.close();
  });

  it("two connections to one file see each other's rows (API and worker are separate processes)", async () => {
    const file = path.join(tmp(), "jobs.sqlite");
    const a = new SqliteJobStore(file), b = new SqliteJobStore(file);
    await a.create("u1", job(1));
    expect(await b.getForUser(id(1), "u1")).toMatchObject({ state: "queued" });
    await a.close(); await b.close();
  });
});

describe("parseLoopbackUrl / LocalHttpNotifier", () => {
  it("accepts only http on this computer", () => {
    for (const ok of ["http://127.0.0.1:8899/", "http://localhost:8899/x", "http://[::1]:8899/"]) expect(() => parseLoopbackUrl(ok), ok).not.toThrow();
    for (const bad of ["https://127.0.0.1:8899/", "http://example.com/", "http://192.168.1.5:8899/", "http://api.runpod.ai/v2/x/run", "http://user:pw@127.0.0.1/", "http://127.0.0.1.evil.test/", "nonsense", "ftp://127.0.0.1/"])
      expect(() => parseLoopbackUrl(bad), bad).toThrow(/WORKER_NOTIFY_URL/);
  });

  it("posts exactly {input:{job_id}} (no photo, user id, key or template) and treats a non-2xx answer as a failure", async () => {
    const seen: { method?: string; body: string; type?: string }[] = []; let status = 202;
    const srv = createServer((req, res) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => { seen.push({ method: req.method, body: b, type: req.headers["content-type"] }); res.statusCode = status; res.end("{}"); }); });
    servers.push(srv); await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    const n = new LocalHttpNotifier(`http://127.0.0.1:${(srv.address() as AddressInfo).port}/`);
    await n.jobQueued({ jobId: id(7) });
    expect(seen).toEqual([{ method: "POST", type: "application/json", body: JSON.stringify({ input: { job_id: id(7) } }) }]);
    status = 500;
    await expect(n.jobQueued({ jobId: id(8) })).rejects.toThrow("worker answered 500");
  });

  it("gives up after its timeout instead of hanging", async () => {
    const srv = createServer(() => { /* never answers */ }); servers.push(srv); await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    const n = new LocalHttpNotifier(`http://127.0.0.1:${(srv.address() as AddressInfo).port}/`, fetch, 150);
    await expect(n.jobQueued({ jobId: id(9) })).rejects.toBeTruthy();
  });
});

describe("runtimeFromEnv: local worker wiring", () => {
  const base = (over: Record<string, string | undefined> = {}) => {
    const d = tmp(); writeFileSync(path.join(d, "x"), "x");
    return {
      NODE_ENV: "development", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: TEST_SECRET, STORAGE_DRIVER: "local", LOCAL_STORAGE_DIR: path.join(d, "s"), PUBLIC_BASE_URL: "http://localhost:8787",
      MEDIA_SIGNING_SECRET: "m".repeat(40), API_STORE: "sqlite", JOBS_DB_PATH: path.join(d, "jobs.sqlite"), TEMPLATE_REGISTRY_PATH: path.join(FIXTURES, "registry.json"),
      CATALOG_PATH: path.join(FIXTURES, "catalog.json"), ...over,
    } as Record<string, string | undefined>;
  };
  it("API_STORE=sqlite builds the shared-file store; the default notifier stays database-dispatch", async () => {
    const rt = runtimeFromEnv(base());
    expect(rt.store).toBeInstanceOf(SqliteJobStore);
    expect(rt.worker?.name).toBe("database-dispatch");
    await rt.store.close();
  });
  it("WORKER_NOTIFIER=local-http needs a loopback URL", async () => {
    const rt = runtimeFromEnv(base({ WORKER_NOTIFIER: "local-http", WORKER_NOTIFY_URL: "http://127.0.0.1:8899/" }));
    expect(rt.worker?.name).toBe("local-http");
    await rt.store.close();
    expect(() => runtimeFromEnv(base({ WORKER_NOTIFIER: "local-http" }))).toThrow(/WORKER_NOTIFY_URL/);
    expect(() => runtimeFromEnv(base({ WORKER_NOTIFIER: "local-http", WORKER_NOTIFY_URL: "https://api.runpod.ai/v2/x/run" }))).toThrow(/WORKER_NOTIFY_URL/);
    expect(() => runtimeFromEnv(base({ WORKER_NOTIFIER: "bogus" }))).toThrow(/WORKER_NOTIFIER/);
  });
  it("both are refused in production", () => {
    const prod = { ...base(), NODE_ENV: "production", STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://acct.r2.example.invalid", S3_BUCKET: "mytrend-videos", S3_ACCESS_KEY_ID: "AKIAEXAMPLE0123456789", S3_SECRET_ACCESS_KEY: "SECRETEXAMPLEKEY0123456789", API_CORS_ORIGINS: "https://app.example.invalid" };
    expect(() => runtimeFromEnv(prod)).toThrow(/DATABASE_URL_API/);                             // sqlite store is refused: falls through to the missing-database error
    expect(() => runtimeFromEnv({ ...prod, API_STORE: undefined, DATABASE_URL_API: "postgresql://mytrend_api:pw@127.0.0.1:1/mytrend", WORKER_NOTIFIER: "local-http", WORKER_NOTIFY_URL: "http://127.0.0.1:1/" })).toThrow(/refused in production/);
  });
});
