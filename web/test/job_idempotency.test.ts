// Acceptance test for the exact idempotency rule documented in docs/API_HANDOFF/API_LIFECYCLE.md: an identical request (same user, template and photo(s) in order) answers 200 + created:false
// with the EXISTING job while that job is queued, processing OR COMPLETED; a failed job does not block it (covered in api.test.ts); and deleting the job frees the request again (202 + created:true).
// Real route handlers, in-memory store, folder storage; no network. Added because the API-level tests only covered the queued case.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as jobs from "../app/v1/jobs/route";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
const U2 = "22222222-2222-4222-8222-222222222222";
let env: TestEnv, t1: string, t2: string;
beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
afterEach(() => env.cleanup());

const solo = (seed: number, token = t1) => call(jobs.POST, "POST", "/v1/jobs", { token, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) });
const del = (id: string, token = t1) => call(jobRoute.DELETE, "DELETE", `/v1/jobs/${id}`, { token, params: { id } });

describe("idempotency across the whole job life (documented rule)", () => {
  it("an identical request while the job is queued, processing or COMPLETED returns the same job with 200 and created:false", async () => {
    const a = await solo(31);
    expect([a.status, a.body.created]).toEqual([202, true]);
    for (const state of ["queued", "processing", "completed"] as const) {
      env.store.setState(a.body.job.job_id, state === "completed" ? { state, progress: 100, finished_at: 5, output_key: `outputs/${a.body.job.job_id}.mp4` } : { state, progress: state === "queued" ? 0 : 40 });
      const again = await solo(31);
      expect([again.status, again.body.created, again.body.job.job_id, again.body.job.state]).toEqual([200, false, a.body.job.job_id, state]);
    }
  });

  it("the key belongs to the user: another user sending the same photo gets their own new job", async () => {
    const a = await solo(32);
    const b = await solo(32, t2);
    expect([b.status, b.body.created, b.body.job.job_id === a.body.job.job_id]).toEqual([202, true, false]);
  });

  it("deleting the finished job frees the request: the same photo and template then create a NEW job (202, created:true)", async () => {
    const a = await solo(33);
    env.store.setState(a.body.job.job_id, { state: "completed", progress: 100, finished_at: 5, output_key: `outputs/${a.body.job.job_id}.mp4` });
    expect((await solo(33)).status).toBe(200);
    expect((await del(a.body.job.job_id)).status).toBe(204);
    const b = await solo(33);
    expect([b.status, b.body.created, b.body.job.job_id === a.body.job.job_id]).toEqual([202, true, false]);
  });
});
