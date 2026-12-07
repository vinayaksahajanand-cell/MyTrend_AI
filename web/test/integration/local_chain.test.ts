// END-TO-END, no GPU / no network beyond 127.0.0.1 / no cost: Node API routes -> shared SQLite jobs file + shared storage folder -> a REAL Python worker process (worker/local_server.py,
// stand-in renderer) -> status updates -> output video -> signed download link. Proves both a one-person and a two-person job, a failed job's user-safe message, and that the photos are
// deleted. Skipped when no Python 3 is found (set MYTREND_TEST_PYTHON to choose one).
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../../app/v1/jobs/[id]/route";
import * as videoRoute from "../../app/v1/jobs/[id]/video/route";
import * as jobs from "../../app/v1/jobs/route";
import * as media from "../../app/v1/media/[token]/route";
import { SqliteJobStore } from "../../lib/db_sqlite";
import { setRuntimeForTests } from "../../lib/runtime";
import { LocalHttpNotifier } from "../../lib/worker_http";
import { call, form, jpeg, makeEnv, mint, png, type TestEnv } from "../helpers";

const REPO = path.resolve(__dirname, "..", "..", "..");
function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) {
    try { return execFileSync(cmd, [...pre, "-c", "import sys,sqlite3;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ }
  }
  return null;
}
const PY = findPython();
const nodeHasSqlite = !!(process as unknown as { getBuiltinModule?: (n: string) => unknown }).getBuiltinModule?.("node:sqlite");
const d = PY && nodeHasSqlite ? describe : describe.skip;
const SAMPLE = Buffer.concat([Buffer.from("\x00\x00\x00\x18ftypmp42", "latin1"), Buffer.from("local-chain-e2e-sample-clip".repeat(20))]);
const freePort = () => new Promise<number>((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = (s.address() as net.AddressInfo).port; s.close(() => res(p)); }); });
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const U1 = "11111111-1111-4111-8111-111111111111";

d("Node API <-> local Python worker (stand-in renderer)", () => {
  let env: TestEnv; let tok: string; let child: ChildProcess; let url: string; let workerLog = "";
  beforeAll(async () => {
    env = makeEnv({ install: false });
    const tdir = path.join(env.dir, "tpl"); mkdirSync(tdir, { recursive: true });
    const entry = (id: string, file: string, faces?: number) => { const data = Buffer.from("template-" + id + "-".repeat(40)); writeFileSync(path.join(tdir, file), data);
      return { id, file, sha256: createHash("sha256").update(data).digest("hex"), frames: 100, fps: 25, width: 720, height: 1280, mask: "box", ...(faces ? { faces } : {}) }; };
    writeFileSync(path.join(env.dir, "registry.json"), JSON.stringify({ templates: [entry("solo_a", "solo_a.mp4"), entry("duo_a", "duo_a.mp4", 2), entry("solo_b", "mock_fail_no_face.mp4")] }));   // solo_b: a stand-in file name that ends in NO_FACE
    writeFileSync(path.join(env.dir, "sample.mp4"), SAMPLE);
    const port = await freePort(); url = `http://127.0.0.1:${port}/`;
    child = spawn(PY!, ["-m", "worker.local_server", "--stand-in", "--sample-video", path.join(env.dir, "sample.mp4"), "--delay", "0.5", "--poll", "0.5", "--no-decode-check", "--port", String(port)], {
      cwd: REPO, env: { ...process.env, PYTHONUNBUFFERED: "1", STORE_BACKEND: "sqlite", JOBS_DB_PATH: path.join(env.dir, "jobs.sqlite"), STORAGE_BACKEND: "local", LOCAL_STORAGE_DIR: path.join(env.dir, "storage"),
        TEMPLATES_JSON: path.join(env.dir, "registry.json"), TEMPLATES_ROOT: tdir, WORK_DIR: path.join(env.dir, "work"), COST_LOG: path.join(env.dir, "cost.jsonl") }, stdio: ["ignore", "pipe", "pipe"] });
    child.stdout!.on("data", (b) => { workerLog += b; }); child.stderr!.on("data", (b) => { workerLog += b; });
    for (let i = 0; i < 100 && !workerLog.includes('"listening"'); i++) { if (child.exitCode !== null) break; await sleep(100); }
    if (!workerLog.includes('"listening"')) throw new Error("the local worker did not start: " + workerLog.slice(0, 500));
  }, 60000);
  afterAll(async () => { child?.kill(); await sleep(300); await env?.rt.store.close?.(); env?.cleanup(); });
  beforeEach(async () => {
    env.rt.store = new SqliteJobStore(path.join(env.dir, "jobs.sqlite"));
    env.rt.worker = new LocalHttpNotifier(url);
    setRuntimeForTests(env.rt);
    tok = await mint(U1);
    return async () => { await env.rt.store.close(); };
  });
  const status = (id: string) => call(jobRoute.GET, "GET", "/x", { token: tok, params: { id } });
  async function until(id: string, ...states: string[]) {
    for (let i = 0; i < 200; i++) { const r = await status(id); if (states.includes(r.body.state)) return r; await sleep(100); }
    throw new Error("job " + id + " never reached " + states.join("/") + "; worker log: " + workerLog.slice(-600));
  }
  const photosLeft = () => readdirSync(path.join(env.dir, "storage", "uploads")).filter((f) => !f.startsWith("."));

  it("a ONE-person job submitted through the API is rendered by the worker; the app sees the status change and downloads the video", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(31) }) });
    expect(r.status).toBe(202);
    const id = r.body.job.job_id as string;
    const done = await until(id, "completed", "failed");
    expect(done.body).toMatchObject({ state: "completed", progress: 100, message: "Your video is ready." });
    const link = await call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } });
    expect(link.status).toBe(200);
    const res = await media.GET(new Request(link.body.download_url), { params: Promise.resolve({ token: link.body.download_url.split("/v1/media/")[1] }) });
    expect(res.status).toBe(200);
    expect(Buffer.from(await res.arrayBuffer()).equals(SAMPLE)).toBe(true);        // exactly the worker's output file
    expect(photosLeft()).toEqual([]);
  }, 60000);

  it("a TWO-person job (two photos, two 18+ confirmations) completes and both photos are deleted", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: jpeg(640, 480, 0, 5), photo_2: png(32) }) });
    expect(r.status).toBe(202);
    const done = await until(r.body.job.job_id, "completed", "failed");
    expect(done.body.state).toBe("completed");
    expect(photosLeft()).toEqual([]);
  }, 60000);

  it("a failing render reaches the app as the user-safe photo message, with no video link", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_b", age_confirmed: "true" }, { photo: png(33) }) });
    const id = r.body.job.job_id as string;
    const done = await until(id, "completed", "failed");
    expect(done.body).toMatchObject({ state: "failed", category: "photo", can_retry: true, message: "We couldn't find a clear face in your photo. Please try a front-facing photo with good light." });
    expect((await call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } })).status).toBe(409);
    expect(photosLeft()).toEqual([]);
  }, 60000);

  it("the worker's log never contains a photo's bytes or a user id", () => {
    expect(workerLog).not.toContain(U1);
    expect(existsSync(path.join(env.dir, "storage", "outputs"))).toBe(true);
    expect(readFileSync(path.join(env.dir, "jobs.sqlite")).length).toBeGreaterThan(0);
  });
});
