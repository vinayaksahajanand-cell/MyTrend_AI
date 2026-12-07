// DELETE /v1/jobs ("delete all my videos") and the video_expires_at field, through the REAL route handlers on local storage and on S3 storage (loopback fake).
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as jobs from "../app/v1/jobs/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import { ApiError } from "../lib/errors";
import { setRuntimeForTests } from "../lib/runtime";
import { S3Storage } from "../lib/storage_s3";
import { FakeS3 } from "./helpers_fake_s3";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111", U2 = "22222222-2222-4222-8222-222222222222";
const VIDEO = Buffer.from("....ftypmp42-fake-video-bytes-0123456789");
const code = (r: { body: any }) => r.body?.error?.code;
let t1: string, t2: string;
const fake = new FakeS3();
beforeAll(async () => { t1 = await mint(U1); t2 = await mint(U2); await fake.start(); });
afterAll(async () => { await fake.stop(); });

for (const driver of ["local storage", "S3 storage (fake bucket)"]) {
  describe(`delete all my videos (${driver})`, () => {
    let env: TestEnv; const isS3 = driver.startsWith("S3");
    beforeEach(() => {
      fake.reset(); env = makeEnv();
      if (isS3) { env.rt.storage = new S3Storage({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey }); env.rt.localStorage = undefined; setRuntimeForTests(env.rt); }
    });
    afterEach(() => env.cleanup());
    const has = async (key: string) => (isS3 ? fake.objects.has(key) : env.storage.exists(key));
    const put = async (key: string) => { if (isS3) fake.put(key, VIDEO); else await env.storage.putBytes(key, VIDEO); };
    // The per-user cap of active jobs (2) means each job is finished before the next is created.
    const mk = async (token: string, seed: number, state: "completed" | "failed" | "queued" = "completed") => {
      const id = (await call(jobs.POST, "POST", "/v1/jobs", { token, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) })).body.job.job_id as string;
      if (state === "completed") { env.store.setState(id, { state, progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 }); await put(`outputs/${id}.mp4`); }
      if (state === "failed") env.store.setState(id, { state, error_code: "TIMEOUT", finished_at: 1 });
      return id;
    };
    const delAll = (token: string | null = t1) => call(jobs.DELETE, "DELETE", "/v1/jobs", { token });
    const list = async (token = t1) => ((await call(jobs.GET, "GET", "/v1/jobs?limit=50", { token })).body.jobs as any[]).map((j) => j.job_id);

    it("deletes every finished job of the user (completed and failed), their videos, and nothing of another user", async () => {
      const a = await mk(t1, 1), b = await mk(t1, 2), c = await mk(t1, 3, "failed"), other = await mk(t2, 4);
      const r = await delAll();
      expect([r.status, r.body]).toEqual([200, { deleted: 3, remaining: false }]);
      expect(await list()).toEqual([]);
      for (const id of [a, b]) expect(await has(`outputs/${id}.mp4`)).toBe(false);
      expect(env.store.rows.has(c)).toBe(false);
      expect(await list(t2)).toEqual([other]); expect(await has(`outputs/${other}.mp4`)).toBe(true);
    });

    it("nothing to delete is 200 {deleted: 0}; a repeat is the same", async () => {
      expect((await delAll()).body).toEqual({ deleted: 0, remaining: false });
      await mk(t1, 5); expect((await delAll()).body.deleted).toBe(1); expect((await delAll()).body).toEqual({ deleted: 0, remaining: false });
    });

    it("401 without a token, and nothing is deleted", async () => {
      const a = await mk(t1, 6);
      for (const tok of [null, "garbage"]) expect((await delAll(tok)).status).toBe(401);
      expect(await list()).toEqual([a]);
    });

    it("a job that is still running makes it 409 and NOTHING at all is deleted", async () => {
      const done = await mk(t1, 7), running = await mk(t1, 8, "queued");
      const r = await delAll();
      expect([r.status, code(r), r.body.error.message]).toEqual([409, "JOB_NOT_COMPLETED", "This video is still being created. Please try again when it has finished."]);
      expect(await has(`outputs/${done}.mp4`)).toBe(true); expect((await list()).sort()).toEqual([done, running].sort());
      env.store.setState(running, { state: "failed", error_code: "TIMEOUT", finished_at: 1 });
      expect((await delAll()).body.deleted).toBe(2);
    });

    it("at most 100 per call: remaining is true and the next call finishes", async () => {
      for (let i = 0; i < 103; i++) await mk(t1, 100 + i, "failed");
      const first = await delAll(); expect(first.body).toEqual({ deleted: 100, remaining: true });
      expect((await list()).length).toBe(3);
      expect((await delAll()).body).toEqual({ deleted: 3, remaining: false });
    });

    it("a storage failure part-way is a 503: the jobs already done stay deleted, the rest stay listed, a retry finishes (never a false success)", async () => {
      const ids = [await mk(t1, 11), await mk(t1, 12), await mk(t1, 13)];
      const real = env.rt.storage.delete.bind(env.rt.storage); let calls = 0;
      env.rt.storage.delete = async (k: string) => { if (++calls === 2) throw new Error("bucket down: secret-host.example"); return real(k); };
      const r = await delAll();
      expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]); expect(r.text).not.toContain("secret-host");
      expect((await list()).length).toBe(2);                                      // one job was completed before the failure, two remain
      env.rt.storage.delete = real;
      expect((await delAll()).body).toEqual({ deleted: 2, remaining: false });
      for (const id of ids) expect(await has(`outputs/${id}.mp4`)).toBe(false);
    });

    it("a database failure is a 503 too (the video of that job is already gone, the job stays listed and its link is 410), and a retry finishes", async () => {
      const id = await mk(t1, 21);
      const real = env.store.deleteForUser.bind(env.store);
      env.store.deleteForUser = async () => { throw new ApiError("SERVICE_UNAVAILABLE", "database unreachable"); };
      expect((await delAll()).status).toBe(503);
      expect(await has(`outputs/${id}.mp4`)).toBe(false); expect(await list()).toEqual([id]);
      env.store.deleteForUser = real;
      expect((await delAll()).body.deleted).toBe(1);
    });

    it("a listing failure is a 503 and deletes nothing", async () => {
      const id = await mk(t1, 22);
      const real = env.store.listForUser.bind(env.store);
      env.store.listForUser = async () => { throw new ApiError("SERVICE_UNAVAILABLE", "database unreachable"); };
      expect((await delAll()).status).toBe(503);
      env.store.listForUser = real;
      expect(await has(`outputs/${id}.mp4`)).toBe(true);
    });

    it("reports are kept, and a deleted job's id is 404 afterwards", async () => {
      const id = await mk(t1, 23); env.store.reports.push({ job_id: id, user_id: U1, template_id: "solo_a", reason: "x", created_at: 1 });
      await delAll();
      expect(env.store.reports).toHaveLength(1);
      expect((await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).status).toBe(404);
    });
  });
}

describe("video_expires_at (retention visibility)", () => {
  let env: TestEnv;
  beforeEach(() => { env = makeEnv(); });
  afterEach(() => env.cleanup());
  const make = async (seed: number) => (await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) })).body.job.job_id as string;

  it("completed jobs carry finished_at + retention in the status and the history; other states and no retention do not", async () => {
    const id = await make(31); const FIN = 1_800_000_000;
    env.rt.videoRetentionSeconds = 30 * 86400;
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).body).not.toHaveProperty("video_expires_at");               // still queued
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: FIN });
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).body.video_expires_at).toBe(FIN + 30 * 86400);
    expect((await call(jobs.GET, "GET", "/v1/jobs", { token: t1 })).body.jobs[0].video_expires_at).toBe(FIN + 30 * 86400);
    env.rt.videoRetentionSeconds = undefined;
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).body).not.toHaveProperty("video_expires_at");
    env.rt.videoRetentionSeconds = 86400;
    env.store.setState(id, { state: "failed", error_code: "TIMEOUT" });
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).body).not.toHaveProperty("video_expires_at");
  });

  it("agrees with the video link: after video_expires_at the link is 410", async () => {
    const id = await make(32);
    env.rt.videoRetentionSeconds = 3600;
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 - 7200 });
    await env.storage.putBytes(`outputs/${id}.mp4`, VIDEO);
    const view = (await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } })).body;
    expect(view.video_expires_at).toBeLessThan(Date.now() / 1000);
    const link = await call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token: t1, params: { id } });
    expect([link.status, code(link)]).toEqual([410, "VIDEO_UNAVAILABLE"]);
  });
});
