// DELETE /v1/jobs/{id}/video and DELETE /v1/jobs/{id} through the REAL route handlers: ownership, idempotency, ordering (object first, row second), storage and database failures,
// and what links and history do afterwards. Local storage first, then S3 storage against the loopback fake S3 (no network, no account).
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as media from "../app/v1/media/[token]/route";
import * as jobs from "../app/v1/jobs/route";
import * as report from "../app/v1/jobs/[id]/report/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import { ApiError } from "../lib/errors";
import { setRuntimeForTests } from "../lib/runtime";
import { S3Storage } from "../lib/storage_s3";
import { FakeS3 } from "./helpers_fake_s3";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
const U2 = "22222222-2222-4222-8222-222222222222";
const VIDEO = Buffer.from("....ftypmp42-fake-video-bytes-0123456789");
const code = (r: { body: any }) => r.body?.error?.code;
let t1: string, t2: string;
beforeAll(async () => { t1 = await mint(U1); t2 = await mint(U2); });

type Driver = { name: string; setup: () => Promise<TestEnv>; teardown: () => Promise<void>; hasObject: (key: string) => Promise<boolean>; putObject: (key: string, b: Buffer) => Promise<void>; breakDelete: (on: boolean) => void };

// ------------------------------------------------------------------------------------------------ the same behaviour on both storage drivers
const fake = new FakeS3();
const drivers: Driver[] = [
  { name: "local storage", setup: async () => makeEnv(), teardown: async () => {}, hasObject: async () => false, putObject: async () => {}, breakDelete: () => {} },
  { name: "S3 storage (fake bucket)", setup: async () => { fake.reset(); const env = makeEnv(); env.rt.storage = new S3Storage({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey }); env.rt.localStorage = undefined; setRuntimeForTests(env.rt); return env; },
    teardown: async () => {}, hasObject: async () => false, putObject: async () => {}, breakDelete: () => {} },
];
beforeAll(async () => { await fake.start(); });
afterAll(async () => { await fake.stop(); });

for (const drv of drivers) {
  describe(`secure deletion (${drv.name})`, () => {
    let env: TestEnv;
    const isS3 = drv.name.startsWith("S3");
    beforeEach(async () => { env = await drv.setup(); });
    afterEach(() => env.cleanup());

    const has = async (key: string) => (isS3 ? fake.objects.has(key) : env.storage.exists(key));
    const put = async (key: string, b = VIDEO) => { if (isS3) fake.put(key, b); else await env.storage.putBytes(key, b); };
    const submit = async (token = t1, seed = 1) => (await call(jobs.POST, "POST", "/v1/jobs", { token, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) })).body.job.job_id as string;
    const finish = async (id: string, withObject = true) => { env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 }); if (withObject) await put(`outputs/${id}.mp4`); };
    const delJob = (id: string, token: string | null = t1) => call(jobRoute.DELETE, "DELETE", `/v1/jobs/${id}`, { token, params: { id } });
    const delVideo = (id: string, token: string | null = t1) => call(videoRoute.DELETE, "DELETE", `/v1/jobs/${id}/video`, { token, params: { id } });
    const getJob = (id: string, token = t1) => call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token, params: { id } });
    const link = (id: string, token = t1) => call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token, params: { id } });
    const list = async (token = t1) => ((await call(jobs.GET, "GET", "/v1/jobs", { token })).body.jobs as any[]).map((j) => j.job_id);

    it("DELETE job: 204 with an empty body, the video object and the history entry are gone, the job is 404 afterwards", async () => {
      const id = await submit(); await finish(id);
      expect(await has(`outputs/${id}.mp4`)).toBe(true);
      const r = await delJob(id);
      expect([r.status, r.text]).toEqual([204, ""]);
      expect(await has(`outputs/${id}.mp4`)).toBe(false);
      expect(env.store.rows.has(id)).toBe(false);
      expect(await list()).not.toContain(id);
      for (const x of [await getJob(id), await link(id), await delJob(id), await delVideo(id)]) expect([x.status, code(x)]).toEqual([404, "NOT_FOUND"]);       // a repeat after success: the job no longer exists
    });

    it("DELETE video: 204, only the object goes; the job stays in the history as completed and its video link answers 410 (like after retention)", async () => {
      const id = await submit(); await finish(id);
      const before = (await link(id)).body.download_url as string;
      const r = await delVideo(id);
      expect([r.status, r.text]).toEqual([204, ""]);
      expect(await has(`outputs/${id}.mp4`)).toBe(false);
      expect(env.store.rows.has(id)).toBe(true);
      expect(await list()).toContain(id);
      expect((await getJob(id)).body).toMatchObject({ state: "completed" });
      const after = await link(id);
      expect([after.status, code(after), after.text.includes("http")]).toEqual([410, "VIDEO_UNAVAILABLE", false]);
      if (isS3) expect((await fetch(before)).status).toBe(404);                                  // a link handed out earlier no longer returns the video
      else { const token = before.split("/v1/media/")[1]; const m = await call(media.GET, "GET", `/v1/media/${token}`, { params: { token } }); expect([m.status, code(m)]).toEqual([410, "VIDEO_UNAVAILABLE"]); }
      expect((await delVideo(id)).status).toBe(204);                                              // idempotent: a repeat is 204 again
      expect((await delJob(id)).status).toBe(204);                                                // and the job can still be deleted afterwards
    });

    it("an object that is already gone is not an error (video and job), and other objects are not touched", async () => {
      const a = await submit(t1, 1), b = await submit(t1, 2); await finish(a, false); await finish(b);
      expect((await delVideo(a)).status).toBe(204);
      expect((await delJob(a)).status).toBe(204);
      expect(await has(`outputs/${b}.mp4`)).toBe(true); expect(env.store.rows.has(b)).toBe(true);
    });

    it("another user's job: 404 identical to a missing job, and neither the object nor the row is touched", async () => {
      const id = await submit(t1); await finish(id);
      const answers = [await delJob(id, t2), await delVideo(id, t2), await delJob("a".repeat(24), t2), await delJob("not-a-job-id", t2), await delVideo("../../etc", t2)];
      for (const r of answers) expect([r.status, code(r)]).toEqual([404, "NOT_FOUND"]);
      expect(new Set(answers.map((r) => r.body.error.message)).size).toBe(1);
      expect(await has(`outputs/${id}.mp4`)).toBe(true); expect(env.store.rows.has(id)).toBe(true);
      expect((await link(id)).status).toBe(200);                                                  // the owner still has the video
    });

    it("requires authentication (401) and deletes nothing", async () => {
      const id = await submit(); await finish(id);
      for (const tok of [null, "garbage"]) for (const f of [delJob, delVideo]) expect((await f(id, tok)).status).toBe(401);
      expect(await has(`outputs/${id}.mp4`)).toBe(true); expect(env.store.rows.has(id)).toBe(true);
    });

    it("an active job cannot be deleted (409 JOB_NOT_COMPLETED), nothing changes; after it finishes it can", async () => {
      const id = await submit();
      for (const state of ["queued", "processing"] as const) {
        env.store.setState(id, { state, progress: 10 });
        for (const f of [delJob, delVideo]) { const r = await f(id); expect([r.status, code(r), r.body.error.message]).toEqual([409, "JOB_NOT_COMPLETED", "This video is still being created. Please try again when it has finished."]); }
        expect(env.store.rows.has(id)).toBe(true);
      }
      await finish(id);
      expect((await delJob(id)).status).toBe(204);
    });

    it("a failed job can be deleted (no object involved); deleting its video is 409 like the video link", async () => {
      const id = await submit(); env.store.setState(id, { state: "failed", error_code: "TIMEOUT", finished_at: 1 });
      const v = await delVideo(id); expect([v.status, code(v), v.body.error.message]).toEqual([409, "JOB_NOT_COMPLETED", "This job failed; there is no video."]);
      expect((await delJob(id)).status).toBe(204);
      expect(env.store.rows.has(id)).toBe(false);
    });

    it("only the job's own output object is ever deleted, whatever the row says (a tampered output_key cannot make it delete someone else's video)", async () => {
      const mine = await submit(t1, 1), other = await submit(t2, 2); await finish(mine); await finish(other);
      env.store.setState(mine, { output_key: `outputs/${other}.mp4` });
      expect((await delJob(mine)).status).toBe(204);
      expect(await has(`outputs/${other}.mp4`)).toBe(true); expect(env.store.rows.has(other)).toBe(true);
      expect(await has(`outputs/${mine}.mp4`)).toBe(false);
    });

    it("a storage failure is a 503, nothing is reported as deleted, the job and the video are untouched, and a retry works", async () => {
      const id = await submit(); await finish(id);
      const real = env.rt.storage.delete.bind(env.rt.storage);
      env.rt.storage.delete = async () => { throw new Error("bucket exploded: secret-endpoint.example"); };
      for (const f of [delJob, delVideo]) { const r = await f(id); expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]); expect(r.text).not.toContain("secret-endpoint"); }
      expect(env.store.rows.has(id)).toBe(true); expect(await has(`outputs/${id}.mp4`)).toBe(true);
      expect((await link(id)).status).toBe(200);
      env.rt.storage.delete = real;
      expect((await delJob(id)).status).toBe(204);
      expect(await has(`outputs/${id}.mp4`)).toBe(false); expect(env.store.rows.has(id)).toBe(false);
    });

    it("a database failure after the object is gone is a 503 (not success): the job stays listed, its video answers 410, and a retry finishes the deletion", async () => {
      const id = await submit(); await finish(id);
      const real = env.store.deleteForUser.bind(env.store);
      env.store.deleteForUser = async () => { throw new Error("connection to db-host.example refused"); };
      const r = await delJob(id);
      expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]); expect(r.text).not.toContain("db-host");
      expect(await has(`outputs/${id}.mp4`)).toBe(false);                                         // the object went first
      expect(env.store.rows.has(id)).toBe(true);
      expect((await link(id)).status).toBe(410);
      env.store.deleteForUser = async () => { throw new ApiError("SERVICE_UNAVAILABLE", "database unreachable"); };
      expect((await delJob(id)).status).toBe(503);                                                // the store's own 503 is passed through
      env.store.deleteForUser = real;
      expect((await delJob(id)).status).toBe(204);                                                // retry: object delete is idempotent, row goes
      expect(env.store.rows.has(id)).toBe(false);
    });

    it("a database failure on DELETE video cannot happen: it writes nothing to the database", async () => {
      const id = await submit(); await finish(id);
      env.store.deleteForUser = async () => { throw new Error("must not be called"); };
      expect((await delVideo(id)).status).toBe(204);
    });

    it("a concurrent delete that already removed the row is still a success (the goal is reached)", async () => {
      const id = await submit(); await finish(id);
      env.store.deleteForUser = async () => false;
      expect((await delJob(id)).status).toBe(204);
      expect(await has(`outputs/${id}.mp4`)).toBe(false);
    });

    it("reports about the job are kept for moderation; the same photo can be submitted again as a NEW job", async () => {
      const id = await submit(t1, 5); await finish(id);
      expect((await call(report.POST, "POST", `/v1/jobs/${id}/report`, { token: t1, params: { id }, body: JSON.stringify({ reason: "x" }), headers: { "content-type": "application/json" } })).status).toBe(202);
      expect((await delJob(id)).status).toBe(204);
      expect(env.store.reports).toHaveLength(1);
      const again = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(5) }) });
      expect([again.status, again.body.job.job_id === id]).toEqual([202, false]);
    });

    it("deleting one job leaves the user's other jobs and other users' jobs alone, and paging stays consistent", async () => {
      const ids: string[] = []; for (let i = 0; i < 4; i++) { const id = await submit(t1, 10 + i); await finish(id); ids.push(id); }
      const other = await submit(t2, 30); await finish(other);
      expect((await delJob(ids[1])).status).toBe(204);
      const p1 = await call(jobs.GET, "GET", "/v1/jobs?limit=2", { token: t1 });
      const p2 = await call(jobs.GET, "GET", `/v1/jobs?limit=2&cursor=${p1.body.next_cursor}`, { token: t1 });
      const seen = [...p1.body.jobs, ...p2.body.jobs].map((j: any) => j.job_id);
      expect(seen.sort()).toEqual([ids[0], ids[2], ids[3]].sort());
      expect(await list(t2)).toEqual([other]);
    });
  });
}

describe("deletion over the wire", () => {
  let env: TestEnv;
  beforeEach(() => { env = makeEnv({ cors: ["https://app.example.com"] }); });
  afterEach(() => env.cleanup());
  it("the CORS preflight of the job routes allows DELETE for an allowed origin only", async () => {
    for (const r of [jobRoute.OPTIONS, videoRoute.OPTIONS]) {
      const ok = await r(new Request("http://api.test/v1/jobs/x", { method: "OPTIONS", headers: { origin: "https://app.example.com" } }));
      expect([ok.status, ok.headers.get("access-control-allow-methods")]).toEqual([204, "GET, POST, DELETE, OPTIONS"]);
      const bad = await r(new Request("http://api.test/v1/jobs/x", { method: "OPTIONS", headers: { origin: "https://evil.example" } }));
      expect(bad.headers.get("access-control-allow-origin")).toBeNull();
    }
  });
});

describe("deletion on S3 storage: bucket-level failures", () => {
  let env: TestEnv;
  beforeEach(() => {
    fake.reset(); env = makeEnv(); env.rt.storage = new S3Storage({ endpoint: fake.url, bucket: fake.bucket, accessKeyId: fake.accessKeyId, secretAccessKey: fake.secretAccessKey }); env.rt.localStorage = undefined; setRuntimeForTests(env.rt);
  });
  afterEach(() => env.cleanup());
  const make = async () => {
    const id = (await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(1) }) })).body.job.job_id as string;
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 }); fake.put(`outputs/${id}.mp4`, VIDEO);
    return id;
  };
  const delJob = (id: string) => call(jobRoute.DELETE, "DELETE", `/v1/jobs/${id}`, { token: t1, params: { id } });

  it("the bucket answers 5xx (SDK retries exhausted): 503, job and video kept", async () => {
    const id = await make(); fake.failNext("DELETE", 503, 10);
    const r = await delJob(id);
    expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]);
    expect(fake.objects.has(`outputs/${id}.mp4`)).toBe(true); expect(env.store.rows.has(id)).toBe(true);
  });
  it("a token without permission (403) is a 503, never a success", async () => {
    const id = await make(); fake.denyAll(true);
    const r = await delJob(id);
    expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]);
    fake.denyAll(false);
    expect(fake.objects.has(`outputs/${id}.mp4`)).toBe(true); expect(env.store.rows.has(id)).toBe(true);
  });
  it("sends exactly one signed DELETE for the job's own output key and nothing for photos or other keys", async () => {
    const id = await make(); fake.requests.length = 0;
    expect((await delJob(id)).status).toBe(204);
    const dels = fake.requests.filter((q) => q.method === "DELETE");
    expect(dels.map((q) => q.path)).toEqual([`/${fake.bucket}/outputs/${id}.mp4`]);
    expect(dels[0].auth).toBe("header");
    expect(Object.keys(dels[0].headers).filter((h) => /^x-amz-(checksum|sdk-checksum|trailer)/.test(h))).toEqual([]);
  });
});
