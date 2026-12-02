// CROSS-LANGUAGE proof: jobs created by this Node API (real PostgreSQL, real storage layout) are claimed, validated, completed or failed by the REAL Python worker code,
// and the API then reports the result correctly. Needs MYTREND_TEST_PYTHON (a python with psycopg) and the DSNs from scripts/run_web_tests.py; skipped otherwise.
import { execFileSync } from "node:child_process";
import { readdirSync } from "node:fs";
import path from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../../app/v1/jobs/[id]/route";
import * as videoRoute from "../../app/v1/jobs/[id]/video/route";
import * as jobs from "../../app/v1/jobs/route";
import * as media from "../../app/v1/media/[token]/route";
import { PostgresJobStore } from "../../lib/db_pg";
import { setRuntimeForTests } from "../../lib/runtime";
import { call, form, jpeg, makeEnv, mint, png, type TestEnv } from "../helpers";

const ADMIN = process.env.MYTREND_TEST_PG_ADMIN_DSN, API = process.env.MYTREND_TEST_PG_API_DSN, WORKER = process.env.MYTREND_TEST_PG_WORKER_DSN, PY = process.env.MYTREND_TEST_PYTHON;
const d = ADMIN && API && WORKER && PY ? describe : describe.skip;

d("Node API <-> Python worker", () => {
  let admin: Client; let env: TestEnv; let tok: string;
  beforeAll(async () => { admin = new Client({ connectionString: ADMIN }); await admin.connect(); });
  afterAll(async () => { await admin.end(); });
  beforeEach(async () => {
    await admin.query("TRUNCATE public.jobs");
    env = makeEnv({ install: false });
    env.rt.store = new PostgresJobStore(API!);
    setRuntimeForTests(env.rt);
    tok = await mint("11111111-1111-4111-8111-111111111111");
    return async () => { await env.rt.store.close(); env.cleanup(); };
  });
  // The helper exits 1 when it could not claim the job (by design); its JSON line is still on stdout. Any other failure surfaces stderr.
  const worker = (id: string, mode: string) => {
    const args = ["-I", path.resolve(__dirname, "worker_claim.py"), path.join(env.dir, "storage"), id, mode];
    const opts = { env: { ...process.env, MYTREND_TEST_PG_WORKER_DSN: WORKER }, encoding: "utf8" as const };
    let out: string;
    try { out = execFileSync(PY!, args, opts); }
    catch (e) { const x = e as { stdout?: string; stderr?: string; status?: number }; if (x.status === 1 && x.stdout?.trim().startsWith("{")) out = x.stdout; else throw new Error(`worker helper failed (exit ${x.status}): ${x.stderr ?? ""}`.slice(0, 1500)); }
    return JSON.parse(out.trim().split("\n").pop()!);
  };
  const status = (id: string) => call(jobRoute.GET, "GET", "/x", { token: tok, params: { id } });

  it("a ONE-person job: the worker claims it, reads and validates the photo, completes it; the API shows completed and serves exactly the worker's video", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(11) }) });
    const id = r.body.job.job_id as string;
    const w = worker(id, "complete");
    expect(w).toMatchObject({ claim: "claimed", input_keys: [`uploads/${id}.png`], user_id: "11111111-1111-4111-8111-111111111111", template_id: "solo_a", attempts: 1, kinds: ["png"], completed: true, remaining_uploads: [] });
    expect((await status(id)).body).toMatchObject({ state: "completed", progress: 100, message: "Your video is ready." });
    const link = await call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } });
    expect(link.status).toBe(200);
    const bytes = await call(media.GET, "GET", "/x", { params: { token: link.body.download_url.split("/v1/media/")[1] } });
    expect(bytes.text).toContain("compat-worker-output-video");
    expect(readdirSync(path.join(env.dir, "storage", "uploads")).filter((f) => !f.startsWith("."))).toEqual([]);     // the worker deleted the photo through the API-written key
  });

  it("a TWO-person job: both photos (jpeg + png) reach the worker under its key rules, in order", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: jpeg(640, 480, 0, 1), photo_2: png(12) }) });
    expect(r.status).toBe(202);
    const id = r.body.job.job_id as string;
    const w = worker(id, "complete");
    expect(w).toMatchObject({ claim: "claimed", input_keys: [`uploads/${id}.jpg`, `uploads/${id}_2.png`], kinds: ["jpeg", "png"], completed: true, remaining_uploads: [] });
    expect((await status(id)).body.state).toBe("completed");
  });

  it("a worker failure reaches the app as the worker's own user-safe message with the right category", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(21), photo_2: png(22) }) });
    const id = r.body.job.job_id as string;
    expect(worker(id, "fail_no_face_2")).toMatchObject({ claim: "claimed", failed: expect.anything() });
    expect((await status(id)).body).toMatchObject({ state: "failed", category: "photo", can_retry: true, message: "We couldn't find a clear face in the second photo. Please try a front-facing photo with good light." });
    expect((await call(videoRoute.GET, "GET", "/x", { token: tok, params: { id } })).status).toBe(409);
  });

  it("the worker cannot be fooled into a second claim, and the API still shows a consistent state while it runs", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(31) }) });
    const id = r.body.job.job_id as string;
    await admin.query("UPDATE public.jobs SET state = 'processing', progress = 55, worker_id = 'other', lease_until = extract(epoch from now()) + 600, attempts = 1 WHERE id = $1", [id]);
    expect((await status(id)).body).toMatchObject({ state: "processing", progress: 55, message: "Creating your video." });
    expect(worker(id, "complete").claim).not.toBe("claimed");
  });
});
