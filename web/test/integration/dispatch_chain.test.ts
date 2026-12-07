// INTEGRATION (Phase C/D/E): the API's dispatch layer talking to the REAL Python worker core (worker/local_server.py, stand-in renderer: a sample clip, no GPU, no FaceFusion) over loopback HTTP, with a
// shared SQLite job file and a shared storage folder. Proves what the unit tests only fake: the HTTP accept/reject mapping against a real worker, that the DISPATCH (not the worker's poll) starts the job,
// the poll fallback when the dispatch cannot reach the worker, a rejection by a server that is not a worker, and the queue-age expiry when nobody ever claims a job. Skipped without Python or node:sqlite.
// Nothing here can reach RunPod, a Pod, R2 or any paid service: loopback only, synthetic files, the worker is the stand-in.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import net from "node:net";
import path from "node:path";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { SqliteJobStore } from "../../lib/db_sqlite";
import { sweepQueueAge } from "../../lib/queue_age";
import { jobStatus, submitJob, videoLink } from "../../lib/service";
import { DispatchCoordinator } from "../../lib/worker_dispatch";
import { LocalHttpNotifier } from "../../lib/worker_http";
import { makeEnv, png, type TestEnv } from "../helpers";

const REPO = path.resolve(__dirname, "..", "..", "..");
function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) { try { return execFileSync(cmd, [...pre, "-c", "import sys,sqlite3;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ } }
  return null;
}
const PY = findPython();
const nodeHasSqlite = !!(process as unknown as { getBuiltinModule?: (n: string) => unknown }).getBuiltinModule?.("node:sqlite");
const d = PY && nodeHasSqlite ? describe : describe.skip;
const SAMPLE = Buffer.concat([Buffer.from("\x00\x00\x00\x18ftypmp42", "latin1"), Buffer.from("dispatch-chain-sample-clip".repeat(20))]);
const freePort = () => new Promise<number>((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = (s.address() as net.AddressInfo).port; s.close(() => res(p)); }); });
const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));
const quiet = () => {};

d("API dispatch layer <-> the real worker core (stand-in renderer)", () => {
  let env: TestEnv; const children: ChildProcess[] = []; const servers: Server[] = []; const logs = new Map<number, string>();
  const form = (tpl = "solo_a", seed = 1) => ({ templateId: tpl, ageConfirmed: true, ageConfirmed2: null, photo: png(seed), photo2: null });
  const photosLeft = () => (existsSync(path.join(env.dir, "storage", "uploads")) ? readdirSync(path.join(env.dir, "storage", "uploads")).filter((f) => !f.startsWith(".")) : []);

  async function startWorker(pollS: number): Promise<{ url: string; port: number }> {
    const port = await freePort(); let log = ""; logs.set(port, "");
    const child = spawn(PY!, ["-m", "worker.local_server", "--stand-in", "--sample-video", path.join(env.dir, "sample.mp4"), "--delay", "0.4", "--poll", String(pollS), "--no-decode-check", "--port", String(port)], {
      cwd: REPO, env: { ...process.env, PYTHONUNBUFFERED: "1", STORE_BACKEND: "sqlite", JOBS_DB_PATH: path.join(env.dir, "jobs.sqlite"), STORAGE_BACKEND: "local", LOCAL_STORAGE_DIR: path.join(env.dir, "storage"),
        TEMPLATES_JSON: path.join(env.dir, "registry.json"), TEMPLATES_ROOT: path.join(env.dir, "tpl"), WORK_DIR: path.join(env.dir, "work" + port), COST_LOG: path.join(env.dir, "cost.jsonl") }, stdio: ["ignore", "pipe", "pipe"] });
    children.push(child);
    child.stdout!.on("data", (b) => { log += b; logs.set(port, log); }); child.stderr!.on("data", (b) => { log += b; logs.set(port, log); });
    for (let i = 0; i < 100 && !log.includes('"listening"'); i++) { if (child.exitCode !== null) break; await sleep(100); }
    if (!log.includes('"listening"')) throw new Error("the local worker did not start: " + log.slice(0, 400));
    return { url: `http://127.0.0.1:${port}/`, port };
  }
  const stopWorkers = async () => { for (const c of children.splice(0)) c.kill(); await sleep(300); };
  const dispatcherFor = (url: string, store: SqliteJobStore) => { const n = new LocalHttpNotifier(url, fetch, 800); return new DispatchCoordinator({ name: n.name, dispatch: n.dispatch.bind(n) }, store, { sleep, log: quiet, maxAttempts: 2, attemptTimeoutMs: 1500, backoffMs: 50 }); };
  async function until(id: string, ...states: string[]) { for (let i = 0; i < 250; i++) { const v = await jobStatus(env.rt, "u1", id); if (states.includes(v.state)) return v; await sleep(100); } throw new Error(`job never reached ${states.join("/")}`); }

  beforeAll(() => {
    env = makeEnv({ install: false });
    const tdir = path.join(env.dir, "tpl"); mkdirSync(tdir, { recursive: true });
    const entry = (id: string, file: string, faces?: number) => { const data = Buffer.from("template-" + id + "-".repeat(40)); writeFileSync(path.join(tdir, file), data); return { id, file, sha256: createHash("sha256").update(data).digest("hex"), frames: 100, fps: 25, width: 720, height: 1280, mask: "box", ...(faces ? { faces } : {}) }; };
    writeFileSync(path.join(env.dir, "registry.json"), JSON.stringify({ templates: [entry("solo_a", "solo_a.mp4"), entry("duo_a", "duo_a.mp4", 2), entry("solo_b", "mock_fail_no_face.mp4")] }));
    writeFileSync(path.join(env.dir, "sample.mp4"), SAMPLE);
    env.rt.store = new SqliteJobStore(path.join(env.dir, "jobs.sqlite"));
  }, 30000);
  afterEach(async () => { await stopWorkers(); for (const s of servers.splice(0)) s.close(); });
  afterAll(async () => { await stopWorkers(); await env?.rt.store.close?.(); env?.cleanup(); });

  it("ACCEPTED over HTTP: the DISPATCH starts the job (the worker's own poll is set to 10 minutes, so it cannot be the poll); the app sees it complete and gets the exact clip; the photo is gone", async () => {
    const w = await startWorker(600);
    env.rt.dispatcher = dispatcherFor(w.url, env.rt.store as SqliteJobStore);
    const a = await submitJob(env.rt, "u1", form("solo_a", 11)); const id = a.job.job_id;
    expect(a.job.state).toBe("queued");
    const done = await until(id, "completed", "failed");
    expect(done).toMatchObject({ state: "completed", progress: 100, message: "Your video is ready." });
    const link = await videoLink(env.rt, "u1", id); expect(link.content_type).toBe("video/mp4");
    expect(await env.storage.exists(`outputs/${id}.mp4`)).toBe(true);
    expect(photosLeft()).toEqual([]);
    expect(logs.get(w.port)).not.toContain("u1"); expect(logs.get(w.port)).not.toMatch(/Bearer|token/i);
  }, 60000);

  it("REJECTED by a server that is not the worker (HTTP 422): the job is failed with DISPATCH_FAILED at once, and the real worker never touches it", async () => {
    const w = await startWorker(600);
    const srv = createServer((_q, r) => { r.statusCode = 422; r.end("{}"); }); servers.push(srv); await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    env.rt.dispatcher = dispatcherFor(`http://127.0.0.1:${(srv.address() as net.AddressInfo).port}/`, env.rt.store as SqliteJobStore);
    const a = await submitJob(env.rt, "u1", form("solo_a", 12)); const id = a.job.job_id;
    const v = await until(id, "failed", "completed");
    expect(v).toMatchObject({ state: "failed", category: "service", can_retry: true });
    expect((await env.rt.store.getForUser(id, "u1"))!.error_code).toBe("DISPATCH_FAILED");
    await sleep(500); expect((await jobStatus(env.rt, "u1", id)).state).toBe("failed");                    // still failed: nothing overwrote it
    expect(logs.get(w.port)).not.toContain(id);                                                            // the worker never even heard of the job
  }, 60000);

  it("UNAVAILABLE dispatch (nothing listens at the notify URL): the job stays queued after the retries, and the worker's own poll still picks it up and completes it", async () => {
    const dead = await freePort();
    env.rt.dispatcher = dispatcherFor(`http://127.0.0.1:${dead}/`, env.rt.store as SqliteJobStore);
    const a = await submitJob(env.rt, "u1", form("solo_a", 13)); const id = a.job.job_id;
    await sleep(1500); expect((await jobStatus(env.rt, "u1", id)).state).toBe("queued");                 // dispatch gave up; no failure invented
    await startWorker(0.4);                                                                                // a worker comes up later and polls the job file
    const done = await until(id, "completed", "failed");
    expect(done.state).toBe("completed"); expect(photosLeft()).toEqual([]);
  }, 60000);

  it("NO WORKER EVER: an accepted-looking job nobody claims is expired by the queue-age policy (EXPIRED, user-safe message), its photo is deleted, and it can no longer be claimed", async () => {
    const dead = await freePort();
    env.rt.dispatcher = dispatcherFor(`http://127.0.0.1:${dead}/`, env.rt.store as SqliteJobStore);
    const a = await submitJob(env.rt, "u1", form("solo_a", 14)); const id = a.job.job_id;
    await sleep(1500);
    expect(photosLeft().some((f) => f.startsWith(id))).toBe(true);
    expect(await sweepQueueAge(env.rt.store, env.storage, 1, quiet)).toEqual([id]);                        // untouched for more than 1 s
    expect(await jobStatus(env.rt, "u1", id)).toMatchObject({ state: "failed", category: "service", can_retry: true, message: "This request took too long and was cancelled. Please try again." });
    expect(photosLeft().some((f) => f.startsWith(id))).toBe(false);
    await startWorker(0.3); await sleep(1500);                                                             // a worker now polls: it must find nothing to claim for this job
    expect((await jobStatus(env.rt, "u1", id)).state).toBe("failed");
  }, 60000);
});
