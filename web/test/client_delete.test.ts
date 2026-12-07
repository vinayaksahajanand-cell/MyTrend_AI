// The shipped frontend client's deleteJob / deleteJobVideo: against the REAL route handlers (in process) and against the MOCK server (a real HTTP server on 127.0.0.1, started by this test),
// with ONE scenario run on both and the two traces compared, so the mock cannot drift from the real API. No network beyond loopback, no account, no photos of people (synthetic images).
import { spawn, execFileSync, type ChildProcess } from "node:child_process";
import net from "node:net";
import path from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import { MytrendApiError, MytrendClient, describeError } from "../../docs/API_HANDOFF/examples/mytrend_client.ts";
import { BASE, makeEnv, mint, png, type TestEnv } from "./helpers";

type H = (req: Request, ctx: { params: Promise<Record<string, string>> }) => Promise<Response>;
const table: [RegExp, Record<string, H>, string[]][] = [
  [/^\/v1\/jobs$/, jobs as unknown as Record<string, H>, []], [/^\/v1\/jobs\/([^/]+)$/, jobRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/jobs\/([^/]+)\/video$/, videoRoute as unknown as Record<string, H>, ["id"]],
];
const inProcessFetch = (): typeof fetch => (async (input: RequestInfo | URL, init?: RequestInit) => {
  const req = new Request(input as string, init); const url = new URL(req.url);
  for (const [re, mod, names] of table) { const m = re.exec(url.pathname); if (m) return mod[req.method](req, { params: Promise.resolve(Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(m[i + 1])]))) }); }
  return new Response("{}", { status: 404 });
}) as typeof fetch;

const U1 = "11111111-1111-4111-8111-111111111111", U2 = "22222222-2222-4222-8222-222222222222";
const blob = (seed: number) => new Blob([new Uint8Array(png(seed))], { type: "image/png" });
const ZERO = "0".repeat(24);
/** What a call looked like, in a form that can be compared between the real API and the mock. */
async function outcome(fn: () => Promise<unknown>): Promise<string> {
  try { const r = await fn(); return r === undefined ? "ok" : "ok:" + JSON.stringify(r); }
  catch (e) { const x = e as MytrendApiError; return x instanceof MytrendApiError ? `${x.status} ${x.code} ${x.message}` : "THROWN " + String(e); }
}

// ------------------------------------------------------------------------------------------------ real API: the client methods and the history
describe("client.deleteJob / deleteJobVideo against the real handlers", () => {
  let env: TestEnv; let t1: string, t2: string;
  beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
  afterEach(() => env.cleanup());
  const mk = (token: string) => new MytrendClient({ baseUrl: BASE, getToken: () => token, fetchImpl: inProcessFetch() });
  const finish = async (id: string) => { await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftypmp42-client-delete")); env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 }); };
  const newJob = async (api: MytrendClient, seed: number) => (await api.createJob({ templateId: "solo_a", photo: blob(seed), ageConfirmed: true })).job.job_id;
  const history = async (api: MytrendClient) => { const out: { id: string; state: string }[] = []; for await (const j of api.listAllJobs(2)) out.push({ id: j.job_id, state: j.state }); return out; };

  it("deleteJob resolves with nothing (204), the history loses exactly that job, and the job is 404 afterwards", async () => {
    const api = mk(t1); const a = await newJob(api, 1); await finish(a); const b = await newJob(api, 2); await finish(b);
    expect((await history(api)).map((j) => j.id).sort()).toEqual([a, b].sort());
    expect(await api.deleteJob(a)).toBeUndefined();
    expect(await history(api)).toEqual([{ id: b, state: "completed" }]);
    const e = await api.getJob(a).catch((x) => x) as MytrendApiError;
    expect([e.status, e.code]).toEqual([404, "NOT_FOUND"]);
    expect(await env.storage.exists(`outputs/${a}.mp4`)).toBe(false); expect(await env.storage.exists(`outputs/${b}.mp4`)).toBe(true);
  });

  it("deleteJobVideo keeps the completed job in the history; its video link is then VIDEO_UNAVAILABLE ('expired'); repeating it resolves again; the job can still be deleted", async () => {
    const api = mk(t1); const id = await newJob(api, 3); await finish(id);
    expect((await api.getVideoLink(id)).content_type).toBe("video/mp4");
    expect(await api.deleteJobVideo(id)).toBeUndefined();
    expect(await history(api)).toEqual([{ id, state: "completed" }]);
    expect((await api.getJob(id)).state).toBe("completed");
    const e = await api.getVideoLink(id).catch((x) => x) as MytrendApiError;
    expect([e.status, e.code, describeError(e).action]).toEqual([410, "VIDEO_UNAVAILABLE", "expired"]);
    expect(await api.deleteJobVideo(id)).toBeUndefined();
    expect(await api.deleteJob(id)).toBeUndefined();
    expect(await history(api)).toEqual([]);
  });

  it("every failure is a typed MytrendApiError: 401, 404 (own unknown, someone else's, malformed), 409 (active; failed has no video), 503 (storage; database)", async () => {
    const api = mk(t1), other = mk(t2); const id = await newJob(api, 4);
    const codes = async (fn: () => Promise<unknown>) => { const e = await fn().catch((x) => x) as MytrendApiError; expect(e).toBeInstanceOf(MytrendApiError); expect(e.requestId).toMatch(/^[0-9a-f-]{36}$/); return [e.status, e.code, describeError(e).action]; };
    expect(await codes(() => mk("garbage").deleteJob(id))).toEqual([401, "UNAUTHENTICATED", "sign_in"]);
    expect(await codes(() => mk("garbage").deleteJobVideo(id))).toEqual([401, "UNAUTHENTICATED", "sign_in"]);
    expect(await codes(() => other.deleteJob(id))).toEqual([404, "NOT_FOUND", "retry_later"]);                   // someone else's job
    expect(await codes(() => other.deleteJobVideo(id))).toEqual([404, "NOT_FOUND", "retry_later"]);
    expect(await codes(() => api.deleteJob(ZERO))).toEqual([404, "NOT_FOUND", "retry_later"]);
    expect(await codes(() => api.deleteJob("not-an-id"))).toEqual([404, "NOT_FOUND", "retry_later"]);
    expect(await codes(() => api.deleteJob(id))).toEqual([409, "JOB_NOT_COMPLETED", "retry_later"]);              // still queued
    expect(await codes(() => api.deleteJobVideo(id))).toEqual([409, "JOB_NOT_COMPLETED", "retry_later"]);
    await finish(id);
    env.rt.storage.delete = async () => { throw new Error("bucket down"); };
    expect(await codes(() => api.deleteJob(id))).toEqual([503, "SERVICE_UNAVAILABLE", "retry_later"]);
    expect(await codes(() => api.deleteJobVideo(id))).toEqual([503, "SERVICE_UNAVAILABLE", "retry_later"]);
    expect((await history(api)).map((j) => j.id)).toEqual([id]);                                                  // nothing was reported deleted, nothing was removed
    expect((await api.getVideoLink(id)).content_type).toBe("video/mp4");
  });

  it("a failed job can be deleted (its video cannot: 409)", async () => {
    const api = mk(t1); const id = await newJob(api, 5); env.store.setState(id, { state: "failed", error_code: "TIMEOUT", finished_at: 1 });
    const e = await api.deleteJobVideo(id).catch((x) => x) as MytrendApiError; expect([e.status, e.code, e.message]).toEqual([409, "JOB_NOT_COMPLETED", "This job failed; there is no video."]);
    expect(await api.deleteJob(id)).toBeUndefined(); expect(await history(api)).toEqual([]);
  });

  it("the 401 -> refresh -> retry-once rule also applies to deletes", async () => {
    const api0 = mk(t1); const id = await newJob(api0, 6); await finish(id);
    let refreshed = 0;
    const api = new MytrendClient({ baseUrl: BASE, getToken: () => "expired-garbage", refreshToken: async () => { refreshed++; return t1; }, fetchImpl: inProcessFetch() });
    expect(await api.deleteJob(id)).toBeUndefined(); expect(refreshed).toBe(1);
  });
});

// ------------------------------------------------------------------------------------------------ the same scenario on the real API and on the mock, traces compared
function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) { try { return execFileSync(cmd, [...pre, "-c", "import sys;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ } }
  return null;
}
const PY = findPython();
const freePort = () => new Promise<number>((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = (s.address() as net.AddressInfo).port; s.close(() => res(p)); }); });
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

interface Ctl { api: MytrendClient; other: MytrendClient; anon: MytrendClient; template: string; failTemplate: string; finish(id: string): Promise<void>; fail(id: string): Promise<void>; storageDown(on: boolean): void; dbDown(on: boolean): void }

async function scenario(c: Ctl): Promise<string[]> {
  const t: string[] = []; const step = async (label: string, fn: () => Promise<unknown>) => { t.push(`${label}: ${await outcome(fn)}`); };
  const mkJob = async (seed: number, tpl = c.template) => (await c.api.createJob({ templateId: tpl, photo: blob(seed), ageConfirmed: true })).job.job_id;
  const a = await mkJob(1), b = await mkJob(2);
  await step("delete active job", () => c.api.deleteJob(a));
  await step("delete active video", () => c.api.deleteJobVideo(a));
  await c.finish(a); await c.finish(b);
  await step("401 job", () => c.anon.deleteJob(a)); await step("401 video", () => c.anon.deleteJobVideo(a));
  await step("other user's job", () => c.other.deleteJob(a)); await step("other user's video", () => c.other.deleteJobVideo(a));
  await step("unknown job", () => c.api.deleteJob(ZERO)); await step("unknown video", () => c.api.deleteJobVideo(ZERO)); await step("malformed id", () => c.api.deleteJob("nope"));
  c.storageDown(true);
  await step("storage down: job", () => c.api.deleteJob(a)); await step("storage down: video", () => c.api.deleteJobVideo(a));
  await step("storage down: link still works", async () => (await c.api.getVideoLink(a)).content_type);
  c.storageDown(false);
  c.dbDown(true);
  await step("database down: job", () => c.api.deleteJob(b));
  await step("database down: link (video already gone)", () => c.api.getVideoLink(b));
  await step("database down: job still listed", async () => (await c.api.getJob(b)).state);
  await step("database down: video-only delete writes nothing to the db", () => c.api.deleteJobVideo(b));
  c.dbDown(false);
  await step("retry finishes the job", () => c.api.deleteJob(b));
  await step("deleted job is 404", () => c.api.getJob(b));
  await step("video-only: delete", () => c.api.deleteJobVideo(a));
  await step("video-only: link is 410", () => c.api.getVideoLink(a));
  await step("video-only: job stays completed", async () => (await c.api.getJob(a)).state);
  await step("video-only: repeat", () => c.api.deleteJobVideo(a));
  await step("history keeps the video-less job", async () => { const out: string[] = []; for await (const j of c.api.listAllJobs(1)) out.push(j.state); return out; });
  await step("delete job after video-only", () => c.api.deleteJob(a));
  await step("repeat after success", () => c.api.deleteJob(a));
  const f = await mkJob(3, c.failTemplate); await c.fail(f);
  await step("failed: video delete", () => c.api.deleteJobVideo(f)); await step("failed: job delete", () => c.api.deleteJob(f));
  // ---- delete ALL my videos
  const g1 = await mkJob(41), g2 = await mkJob(42);
  await step("delete all while jobs run", () => c.api.deleteAllJobs());
  await c.finish(g1); await c.finish(g2);
  await step("401 delete all", () => c.anon.deleteAllJobs());
  c.storageDown(true); await step("delete all: storage down", () => c.api.deleteAllJobs()); c.storageDown(false);
  await step("delete all: nothing was deleted", async () => (await c.api.getJob(g1)).state);
  c.dbDown(true); await step("delete all: database down", () => c.api.deleteAllJobs()); c.dbDown(false);
  await step("delete all (retry finishes)", () => c.api.deleteAllJobs());
  await step("delete all again", () => c.api.deleteAllJobs());
  await step("deleted jobs are 404", async () => `${await outcome(() => c.api.getJob(g1))} | ${await outcome(() => c.api.getJob(g2))}`);
  await step("history is empty at the end", async () => { const out: string[] = []; for await (const j of c.api.listAllJobs(1)) out.push(j.job_id); return out; });
  return t;
}

const d = PY ? describe : describe.skip;
d("the mock server behaves like the real API for deletion (one scenario, two servers, identical traces)", () => {
  let mock: ChildProcess | null = null; let port = 0;
  beforeAll(async () => {
    port = await freePort();
    mock = spawn(PY!, ["-I", path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF", "mock_server", "mock_server.py"), "--port", String(port)], { env: { ...process.env, MOCK_SPEED: "10" }, stdio: "ignore" });
    for (let i = 0; i < 60; i++) { try { if ((await fetch(`http://127.0.0.1:${port}/v1/health`)).ok) return; } catch { /* starting */ } await sleep(250); }
    throw new Error("the mock server did not start");
  });
  afterAll(() => { mock?.kill(); });

  it("real API and mock give the same status, code and message at every step (401, 404, 409, 503, 204, 410)", async () => {
    // ---- the real API
    const env = makeEnv(); const t1 = await mint(U1), t2 = await mint(U2);
    const real = new MytrendClient({ baseUrl: BASE, getToken: () => t1, fetchImpl: inProcessFetch() });
    const realStorageDelete = env.rt.storage.delete.bind(env.rt.storage), realDbDelete = env.store.deleteForUser.bind(env.store);
    let realTrace: string[];
    try {
      realTrace = await scenario({
        api: real, other: new MytrendClient({ baseUrl: BASE, getToken: () => t2, fetchImpl: inProcessFetch() }), anon: new MytrendClient({ baseUrl: BASE, getToken: () => "garbage", fetchImpl: inProcessFetch() }), template: "solo_a", failTemplate: "solo_a",
        finish: async (id) => { await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftypmp42-parity")); env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 }); },
        fail: async (id) => { env.store.setState(id, { state: "failed", error_code: "NO_FACE", finished_at: 1 }); },
        storageDown: (on) => { env.rt.storage.delete = on ? async () => { throw new Error("down"); } : realStorageDelete; },
        dbDown: (on) => { env.store.deleteForUser = on ? async () => { throw new Error("down"); } : realDbDelete; },
      });
    } finally { env.cleanup(); }

    // ---- the mock (any non-empty token is accepted; the token separates users; an empty token is the 401)
    let mode = "";
    const mockFetch: typeof fetch = ((url: string, init: RequestInit = {}) => fetch(url, mode && init.method === "DELETE" ? { ...init, headers: { ...(init.headers as Record<string, string>), "X-Mock-Delete-Failure": mode } } : init)) as typeof fetch;
    const base = `http://127.0.0.1:${port}`, user = (tok: string) => new MytrendClient({ baseUrl: base, getToken: () => tok, fetchImpl: mockFetch });
    const m = user(`tok-${Date.now()}-a`);
    const waitDone = async (id: string) => { await m.waitForJob(id, { pollMs: 100 }); };
    const mockTrace = await scenario({
      api: m, other: user(`tok-${Date.now()}-b`), anon: user(""), template: "mock_solo_1", failTemplate: "mock_fail_no_face",
      finish: waitDone, fail: waitDone,
      storageDown: (on) => { mode = on ? "storage" : ""; }, dbDown: (on) => { mode = on ? "database" : ""; },
    });

    expect(mockTrace).toEqual(realTrace);
    expect(realTrace).toContain("delete active job: 409 JOB_NOT_COMPLETED This video is still being created. Please try again when it has finished.");
    expect(realTrace).toContain("storage down: job: 503 SERVICE_UNAVAILABLE The service is temporarily unavailable. Please try again in a little while.");
    expect(realTrace).toContain("401 job: 401 UNAUTHENTICATED Please sign in again.");
    expect(realTrace).toContain("other user's job: 404 NOT_FOUND Job not found.");
    expect(realTrace).toContain("video-only: link is 410: 410 VIDEO_UNAVAILABLE This video is no longer available.");
    expect(realTrace).toContain('history keeps the video-less job: ok:["completed"]');
    expect(realTrace.at(-1)).toBe("history is empty at the end: ok:[]");
  }, 60000);

  it("the mock's CORS preflight allows DELETE and the failure-injection header; an unknown injection value is refused", async () => {
    const pre = await fetch(`http://127.0.0.1:${port}/v1/jobs/${ZERO}`, { method: "OPTIONS" });
    expect(pre.status).toBe(204);
    expect(pre.headers.get("access-control-allow-methods")).toBe("GET, POST, DELETE, OPTIONS");
    expect(pre.headers.get("access-control-allow-headers")).toContain("X-Mock-Delete-Failure");
    const api = new MytrendClient({ baseUrl: `http://127.0.0.1:${port}`, getToken: () => "tok-bad-mode", fetchImpl: ((u: string, i: RequestInit = {}) => fetch(u, { ...i, headers: { ...(i.headers as Record<string, string>), "X-Mock-Delete-Failure": "bogus" } })) as typeof fetch });
    const id = (await api.createJob({ templateId: "mock_solo_1", photo: blob(9), ageConfirmed: true })).job.job_id;
    await api.waitForJob(id, { pollMs: 100 });
    const e = await api.deleteJob(id).catch((x) => x) as MytrendApiError;
    expect([e.status, e.code]).toEqual([400, "INVALID_REQUEST"]);
  }, 30000);
});
