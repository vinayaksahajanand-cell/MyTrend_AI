// POST /v1/jobs/{id}/report through the REAL route handlers: ownership, validation, idempotency, privacy of the answer.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import * as report from "../app/v1/jobs/[id]/report/route";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
const U2 = "22222222-2222-4222-8222-222222222222";
let env: TestEnv; let t1: string, t2: string;
beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
afterEach(() => env.cleanup());

const newJob = async (token = t1, seed = 1) => (await call(jobs.POST, "POST", "/v1/jobs", { token, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) })).body.job.job_id as string;
const send = (id: string, body: unknown, token: string | null = t1, ct = "application/json") =>
  call(report.POST, "POST", `/v1/jobs/${id}/report`, { token, params: { id }, body: typeof body === "string" ? body : JSON.stringify(body), headers: { "content-type": ct } });
const code = (r: { body: any }) => r.body?.error?.code;

describe("report a video", () => {
  it("accepts a report for the user's own job: 202 {status: received}, stored with the job's template, nothing else in the answer", async () => {
    const id = await newJob();
    const r = await send(id, { reason: "  This video shows someone I did not consent to.  " });
    expect([r.status, r.body]).toEqual([202, { status: "received" }]);
    expect(env.store.reports).toHaveLength(1);
    expect(env.store.reports[0]).toMatchObject({ job_id: id, user_id: U1, template_id: "solo_a", reason: "This video shows someone I did not consent to." });
  });
  it("is idempotent per user and job (a repeat is accepted and stored once)", async () => {
    const id = await newJob();
    expect((await send(id, { reason: "a" })).status).toBe(202);
    expect((await send(id, { reason: "b, changed my mind" })).status).toBe(202);
    expect(env.store.reports).toHaveLength(1);
    expect(env.store.reports[0].reason).toBe("a");
  });
  it("another user's job, an unknown job and a malformed id all look the same: 404 NOT_FOUND, and nothing is stored", async () => {
    const id = await newJob(t1);
    const answers = [await send(id, { reason: "x" }, t2), await send("a".repeat(24), { reason: "x" }), await send("not-a-job-id", { reason: "x" })];
    for (const r of answers) expect([r.status, code(r)]).toEqual([404, "NOT_FOUND"]);
    expect(new Set(answers.map((r) => r.body.error.message)).size).toBe(1);
    expect(env.store.reports).toHaveLength(0);
  });
  it("requires authentication (401, before anything is parsed)", async () => {
    const id = await newJob();
    for (const tok of [null, "garbage"]) expect((await send(id, { reason: "x" }, tok)).status).toBe(401);
    expect(env.store.reports).toHaveLength(0);
  });
  it("refuses bad bodies with 400 INVALID_REQUEST and stores nothing", async () => {
    const id = await newJob();
    const bad: [string, unknown, string?][] = [
      ["empty reason", { reason: "" }], ["blank reason", { reason: "   " }], ["missing reason", {}], ["not a string", { reason: 5 }], ["too long (201)", { reason: "x".repeat(201) }],
      ["extra field", { reason: "x", user_id: U2 }], ["control character", { reason: "bad\u0000reason" }], ["array body", ["x"]], ["null body", "null"], ["not JSON", "{oops"],
      ["wrong content type", { reason: "x" }, "text/plain"], ["body too large", { reason: "x", pad: "y".repeat(5000) }],
    ];
    for (const [label, body, ct] of bad) { const r = await send(id, body, t1, ct ?? "application/json"); expect([label, r.status, code(r)]).toEqual([label, 400, "INVALID_REQUEST"]); }
    expect(env.store.reports).toHaveLength(0);
  });
  it("accepts exactly 200 characters (counted as characters, not bytes) and a multi-line reason", async () => {
    const id = await newJob();
    expect((await send(id, { reason: "é".repeat(200) })).status).toBe(202);
    const id2 = await newJob(t1, 2);
    expect((await send(id2, { reason: "line one\nline two\tend" })).status).toBe(202);
  });
  it("accepts a JSON content type with a charset parameter", async () => {
    const id = await newJob();
    expect((await send(id, { reason: "x" }, t1, "application/json; charset=utf-8")).status).toBe(202);
  });
});
