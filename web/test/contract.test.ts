// Holds the REAL handlers to docs/API_HANDOFF/openapi.yaml: every response validates against the spec's schemas, every status code is one the spec documents for that
// operation, every example in the spec validates, and the implementation-status labels match what exists. Same idea as the mock's contract test, now against real code.
import { readFileSync } from "node:fs";
import path from "node:path";
import Ajv2020 from "ajv/dist/2020";
import { parse } from "yaml";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as health from "../app/v1/health/route";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as reportRoute from "../app/v1/jobs/[id]/report/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import * as templateRoute from "../app/v1/templates/[id]/route";
import * as templates from "../app/v1/templates/route";
import { WORKER_CODES, HTTP_CODES } from "../lib/errors";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const spec: any = parse(readFileSync(path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF", "openapi.yaml"), "utf8"));
const comps = spec.components.schemas;
const inline = (n: any): any => {
  if (Array.isArray(n)) return n.map(inline);
  if (n && typeof n === "object") { if (typeof n.$ref === "string" && Object.keys(n).length === 1) return inline(comps[n.$ref.split("/").pop()!]); return Object.fromEntries(Object.entries(n).map(([k, v]) => [k, inline(v)])); }
  return n;
};
const ajv = new Ajv2020({ strict: false, allErrors: true });
ajv.addFormat("uri", true); ajv.addFormat("binary", true);
const valid = (schemaName: string, data: unknown) => { const v = ajv.compile(inline(comps[schemaName])); const ok = v(data); return ok ? [] : v.errors!.map((e) => `${e.instancePath} ${e.message}`); };

const opOf = (method: string, p: string) => spec.paths[p]?.[method.toLowerCase()];
const U1 = "11111111-1111-4111-8111-111111111111", U2 = "22222222-2222-4222-8222-222222222222";
let env: TestEnv; let t1: string, t2: string;
beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
afterEach(() => env.cleanup());

/** The response must use a status the spec documents for this operation, and its body must match the documented schema. */
function conforms(r: { status: number; body: any }, method: string, specPath: string, schema: string | null) {
  const op = opOf(method, specPath);
  expect(op, `${method} ${specPath} is not in the spec`).toBeTruthy();
  expect(Object.keys(op.responses), `status ${r.status} is not documented for ${method} ${specPath}`).toContain(String(r.status));
  if (schema) expect(valid(schema, r.body), `${method} ${specPath} ${r.status}`).toEqual([]);
}

describe("the real API conforms to openapi.yaml", () => {
  it("success responses: health, templates, create (202 and 200), status in every state, list, video link", async () => {
    conforms(await call(health.GET, "GET", "/v1/health"), "GET", "/v1/health", "Health");
    conforms(await call(templates.GET, "GET", "/v1/templates", { token: t1 }), "GET", "/v1/templates", "TemplateList");
    conforms(await call(templateRoute.GET, "GET", "/x", { token: t1, params: { id: "duo_a" } }), "GET", "/v1/templates/{template_id}", "Template");
    const a = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(1) }) });
    conforms(a, "POST", "/v1/jobs", "JobCreated");
    conforms(await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(1) }) }), "POST", "/v1/jobs", "JobCreated");
    const d = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(2), photo_2: png(3) }) });
    conforms(d, "POST", "/v1/jobs", "JobCreated");
    const id = a.body.job.job_id;
    for (const patch of [{}, { state: "processing", progress: 40 }, { state: "completed", progress: 100, finished_at: 5, output_key: `outputs/${id}.mp4` }, { state: "failed", error_code: "NO_FACE", finished_at: 6 }, { state: "failed", error_code: "TIMEOUT", finished_at: 6 }]) {
      env.store.setState(id, patch as any);
      conforms(await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } }), "GET", "/v1/jobs/{job_id}", "Job");
    }
    conforms(await call(jobs.GET, "GET", "/v1/jobs?limit=1", { token: t1 }), "GET", "/v1/jobs", "JobList");
    env.store.setState(id, { state: "completed", progress: 100, error_code: null, output_key: `outputs/${id}.mp4` });
    await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("video"));
    conforms(await call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token: t1, params: { id } }), "GET", "/v1/jobs/{job_id}/video", "VideoLink");
  });

  it("error responses use only documented statuses and the documented envelope, and every code is listed in ErrorCode", async () => {
    const listed = String(comps.ErrorCode.description);
    const id = "a".repeat(24);
    const base = { template_id: "solo_a", age_confirmed: "true" };
    const cases: [any, string, string][] = [
      [await call(jobs.POST, "POST", "/v1/jobs", { token: null, body: form(base, { photo: png() }) }), "POST", "/v1/jobs"],
      [await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ ...base, age_confirmed: "no" }, { photo: png() }) }), "POST", "/v1/jobs"],
      [await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ ...base, template_id: "nope" }, { photo: png() }) }), "POST", "/v1/jobs"],
      [await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form(base, {}) }), "POST", "/v1/jobs"],
      [await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form(base, { photo: png(0, 100, 100) }) }), "POST", "/v1/jobs"],
      [await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(5), photo_2: png(5) }) }), "POST", "/v1/jobs"],
      [await call(jobs.GET, "GET", "/v1/jobs?limit=x", { token: t1 }), "GET", "/v1/jobs"],
      [await call(jobs.GET, "GET", "/v1/jobs", { token: null }), "GET", "/v1/jobs"],
      [await call(templateRoute.GET, "GET", "/x", { token: t1, params: { id: "nope" } }), "GET", "/v1/templates/{template_id}"],
      [await call(jobRoute.GET, "GET", "/x", { token: t1, params: { id } }), "GET", "/v1/jobs/{job_id}"],
      [await call(videoRoute.GET, "GET", "/x", { token: t1, params: { id } }), "GET", "/v1/jobs/{job_id}/video"],
    ];
    const first = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form(base, { photo: png(9) }) });
    cases.push([await call(videoRoute.GET, "GET", "/x", { token: t1, params: { id: first.body.job.job_id } }), "GET", "/v1/jobs/{job_id}/video"]);          // 409
    env.store.setState(first.body.job.job_id, { state: "completed", output_key: `outputs/${first.body.job.job_id}.mp4` });
    cases.push([await call(videoRoute.GET, "GET", "/x", { token: t1, params: { id: first.body.job.job_id } }), "GET", "/v1/jobs/{job_id}/video"]);          // 410 (no file)
    for (let s = 20; s < 24; s++) await call(jobs.POST, "POST", "/v1/jobs", { token: t2, body: form(base, { photo: png(s) }) });
    cases.push([await call(jobs.POST, "POST", "/v1/jobs", { token: t2, body: form(base, { photo: png(99) }) }), "POST", "/v1/jobs"]);                         // 429
    const seen = new Set<number>();
    for (const [r, m, p] of cases) { conforms(r, m, p, "Error"); expect(listed, r.body.error.code).toContain(r.body.error.code); seen.add(r.status); }
    expect([...seen].sort()).toEqual([400, 401, 404, 409, 410, 422, 429]);
  });

  it("every example in the spec validates against its own schema", () => {
    let n = 0;
    for (const [p, item] of Object.entries<any>(spec.paths)) for (const [m, op] of Object.entries<any>(item)) for (const [status, resp] of Object.entries<any>(op.responses)) {
      const r = resp.$ref ? spec.components.responses[resp.$ref.split("/").pop()] : resp;
      const mt = r.content?.["application/json"]; if (!mt?.schema) continue;
      const v = ajv.compile(inline(mt.schema));
      const ex = [mt.example, ...Object.values<any>(mt.examples ?? {}).map((e) => e.value)].filter((x) => x !== undefined);
      for (const e of ex) { n++; expect(v(e), `${m} ${p} ${status} example: ${JSON.stringify(v.errors)}`).toBe(true); }
    }
    expect(n).toBeGreaterThan(10);
  });

  it("the ErrorCode list in the spec names every code the API can emit", () => {
    const listed = String(comps.ErrorCode.description);
    for (const c of [...WORKER_CODES, ...HTTP_CODES]) expect(listed, c).toContain(c);
  });

  it("the report endpoint conforms: 202 {status: received}, 400 and 404 use the documented envelope", async () => {
    const first = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(7) }) });
    const id = first.body.job.job_id;
    const send = (jid: string, body: unknown, token = t1) => call(reportRoute.POST, "POST", `/v1/jobs/${jid}/report`, { token, params: { id: jid }, body: JSON.stringify(body), headers: { "content-type": "application/json" } });
    const ok = await send(id, { reason: "This video shows someone I did not consent to." });
    conforms(ok, "POST", "/v1/jobs/{job_id}/report", null);
    const schema = opOf("post", "/v1/jobs/{job_id}/report").responses["202"].content["application/json"].schema;
    expect(ajv.compile(inline(schema))(ok.body)).toBe(true);
    for (const [r, st] of [[await send(id, { reason: "" }), 400], [await send(id, { reason: "x" }, t2), 404], [await send(id, { reason: "x" }, "garbage"), 401]] as const) { conforms(r, "POST", "/v1/jobs/{job_id}/report", "Error"); expect(r.status).toBe(st); }
  });

  it("the delete endpoints conform: 204 with an empty body, and 401, 404, 409, 503 use only documented statuses and the documented error envelope", async () => {
    const id = (await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(8) }) })).body.job.job_id as string;
    const del = (video: boolean, token: string | null = t1, jid = id) => call(video ? videoRoute.DELETE : jobRoute.DELETE, "DELETE", `/v1/jobs/${jid}${video ? "/video" : ""}`, { token, params: { id: jid } });
    const sp = (video: boolean) => (video ? "/v1/jobs/{job_id}/video" : "/v1/jobs/{job_id}");
    for (const video of [false, true]) {
      for (const [r, st] of [[await del(video, "garbage"), 401], [await del(video, t2), 404], [await del(video), 409]] as const) { conforms(r, "DELETE", sp(video), "Error"); expect(r.status).toBe(st); }
    }
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 });
    const real = env.rt.storage.delete.bind(env.rt.storage);
    env.rt.storage.delete = async () => { throw new Error("down"); };
    for (const video of [false, true]) { const r = await del(video); conforms(r, "DELETE", sp(video), "Error"); expect(r.status).toBe(503); }
    env.rt.storage.delete = real;
    const v = await del(true); conforms(v, "DELETE", sp(true), null); expect([v.status, v.text]).toEqual([204, ""]);
    const g = await call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token: t1, params: { id } }); conforms(g, "GET", sp(true), "Error"); expect(g.status).toBe(410);
    const j = await del(false); conforms(j, "DELETE", sp(false), null); expect([j.status, j.text]).toEqual([204, ""]);
    const again = await del(false); conforms(again, "DELETE", sp(false), "Error"); expect(again.status).toBe(404);
    for (const p of [sp(false), sp(true)]) expect(String(opOf("delete", p)["x-implementation-status"])).toMatch(/^implemented/);
  });

  it("delete-all conforms (200 {deleted, remaining}, 409, 401) and a completed job with video_expires_at still validates as a Job", async () => {
    env.rt.videoRetentionSeconds = 30 * 86400;
    const id = (await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(9) }) })).body.job.job_id as string;
    const delAll = (token: string | null = t1) => call(jobs.DELETE, "DELETE", "/v1/jobs", { token });
    conforms(await delAll("garbage"), "DELETE", "/v1/jobs", "Error");
    const busy = await delAll(); conforms(busy, "DELETE", "/v1/jobs", "Error"); expect(busy.status).toBe(409);
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 });
    const st = await call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token: t1, params: { id } });
    expect(st.body.video_expires_at).toBeGreaterThan(Date.now() / 1000); conforms(st, "GET", "/v1/jobs/{job_id}", "Job");
    const ok = await delAll(); conforms(ok, "DELETE", "/v1/jobs", null);
    expect(ajv.compile(inline(opOf("delete", "/v1/jobs").responses["200"].content["application/json"].schema))(ok.body)).toBe(true);
    expect(ok.body).toEqual({ deleted: 1, remaining: false });
    expect(String(opOf("delete", "/v1/jobs")["x-implementation-status"])).toMatch(/^implemented/);
  });

  it("implementation-status labels are truthful: every operation is implemented", () => {
    const status = (m: string, p: string) => opOf(m, p)["x-implementation-status"];
    for (const [m, p] of [["get", "/v1/health"], ["get", "/v1/templates"], ["get", "/v1/templates/{template_id}"], ["post", "/v1/jobs"], ["get", "/v1/jobs"], ["get", "/v1/jobs/{job_id}"], ["get", "/v1/jobs/{job_id}/video"], ["post", "/v1/jobs/{job_id}/report"]]) {
      expect(String(status(m, p)), `${m} ${p}`).toMatch(/^implemented/);
    }
  });
});
