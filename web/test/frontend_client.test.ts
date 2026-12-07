// The SHIPPED frontend client (docs/API_HANDOFF/examples/mytrend_client.ts) against the REAL route handlers, in-process (no server, no network). Plus the generated JavaScript copy and the
// handoff hygiene (no credentials in examples; the frontend is never asked for backend secrets). The same client is also exercised in a real browser: `npm run browser:check`.
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import * as media from "../app/v1/media/[token]/route";
import * as templateRoute from "../app/v1/templates/[id]/route";
import * as templates from "../app/v1/templates/route";
import { MytrendApiError, MytrendClient, describeError, type Job, type Template } from "../../docs/API_HANDOFF/examples/mytrend_client.ts";
import { RateLimiter } from "../lib/ratelimit";
import { BASE, makeEnv, mint, png, type TestEnv } from "./helpers";

type H = (req: Request, ctx: { params: Promise<Record<string, string>> }) => Promise<Response>;
const table: [RegExp, Record<string, H>, string[]][] = [
  [/^\/v1\/templates$/, templates as unknown as Record<string, H>, []], [/^\/v1\/templates\/([^/]+)$/, templateRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/jobs$/, jobs as unknown as Record<string, H>, []], [/^\/v1\/jobs\/([^/]+)$/, jobRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/jobs\/([^/]+)\/video$/, videoRoute as unknown as Record<string, H>, ["id"]], [/^\/v1\/media\/([^/]+)$/, media as unknown as Record<string, H>, ["token"]],
];
/** A fetch() that calls the real route handlers directly. */
function inProcessFetch(counter?: { n: number }): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input as string, init);
    if (counter) counter.n++;
    const url = new URL(req.url);
    for (const [re, mod, names] of table) {
      const m = re.exec(url.pathname);
      if (m) return mod[req.method](req, { params: Promise.resolve(Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(m[i + 1])]))) });
    }
    return new Response("{}", { status: 404 });
  }) as typeof fetch;
}
/** A fake XMLHttpRequest that sends the multipart body through the real handlers and reports progress like a browser. */
class FakeXHR {
  upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null; onerror: (() => void) | null = null; onabort: (() => void) | null = null;
  status = 0; responseText = ""; headers = new Map<string, string>(); resHeaders = new Map<string, string>(); aborted = false;
  static mode: "ok" | "networkError" | "slow" = "ok"; static opened: { auth: string }[] = [];
  open(_m: string, _u: string) { /* recorded by setRequestHeader */ }
  setRequestHeader(k: string, v: string) { this.headers.set(k.toLowerCase(), v); if (k.toLowerCase() === "authorization") FakeXHR.opened.push({ auth: v }); }
  getResponseHeader(n: string) { return this.resHeaders.get(n.toLowerCase()) ?? null; }
  abort() { this.aborted = true; queueMicrotask(() => this.onabort?.()); }
  send(fd: FormData) {
    const total = 1000;
    setTimeout(async () => {
      if (this.aborted) return;
      if (FakeXHR.mode === "networkError") return this.onerror?.();
      this.upload.onprogress?.({ lengthComputable: true, loaded: 250, total }); this.upload.onprogress?.({ lengthComputable: true, loaded: 1000, total });
      if (FakeXHR.mode === "slow") { await new Promise((r) => setTimeout(r, 200)); if (this.aborted) return; }
      const res = await jobs.POST(new Request(BASE + "/v1/jobs", { method: "POST", body: fd, headers: { authorization: this.headers.get("authorization") ?? "" } }), { params: Promise.resolve({}) } as never);
      this.status = res.status; this.responseText = await res.text(); this.resHeaders.set("x-request-id", res.headers.get("x-request-id") ?? "");
      this.onload?.();
    }, 1);
  }
}

const U1 = "11111111-1111-4111-8111-111111111111";
let env: TestEnv; let tok: string;
beforeEach(async () => { env = makeEnv(); tok = await mint(U1); FakeXHR.mode = "ok"; FakeXHR.opened = []; });
afterEach(() => env.cleanup());
const client = (o: Partial<ConstructorParameters<typeof MytrendClient>[0] & object> = {}) =>
  new MytrendClient({ baseUrl: BASE, getToken: () => tok, fetchImpl: inProcessFetch(), xhrFactory: () => new FakeXHR() as unknown as XMLHttpRequest, ...o } as never);
const blob = (seed: number) => new Blob([new Uint8Array(png(seed))], { type: "image/png" });

describe("the shipped client, end to end against the real handlers", () => {
  it("lists templates, maps the capture slots of a two-person template, and shows one slot for a one-person template", async () => {
    const api = client(); const ts = await api.listTemplates();
    expect(ts.map((t) => t.id)).toEqual(["solo_a", "solo_b", "duo_a"]);
    expect(api.slotsFor(ts.find((t) => t.id === "duo_a") as Template)).toEqual([{ field: "photo", label: "Person on the left" }, { field: "photo_2", label: "Person on the right" }]);
    expect(api.slotsFor(ts[0])).toEqual([{ field: "photo", label: "Your photo" }]);
    expect((await api.getTemplate("duo_a")).faces).toBe(2);
  });
  it("creates a one-person job and a two-person job, polls to completion, and fetches the video through the signed link", async () => {
    const api = client();
    const one = await api.createJob({ templateId: "solo_a", photo: blob(1), ageConfirmed: true });
    expect([one.created, one.reusedExisting, one.job.state]).toEqual([true, false, "queued"]);
    const dup = await api.createJob({ templateId: "solo_a", photo: blob(1), ageConfirmed: true });
    expect([dup.created, dup.reusedExisting, dup.job.job_id]).toEqual([false, true, one.job.job_id]);
    const two = await api.createJob({ templateId: "duo_a", photo: blob(2), photo2: blob(3), ageConfirmed: true, ageConfirmed2: true });
    expect(two.job.template_id).toBe("duo_a");
    const id = one.job.job_id; const seen: string[] = [];
    setTimeout(() => env.store.setState(id, { state: "processing", progress: 50 }), 15);
    setTimeout(async () => { await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftypmp42-client-test")); env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: 9 }); }, 40);
    const done = await api.waitForJob(id, { pollMs: 5, onUpdate: (j: Job) => { if (seen.at(-1) !== j.state) seen.push(j.state); } });
    expect([done.state, seen]).toEqual(["completed", ["queued", "processing", "completed"]]);
    const link = await api.getVideoLink(id);
    expect(await (await inProcessFetch()(link.download_url)).text()).toContain("client-test");
  });
  it("walks the whole history page by page, newest first", async () => {
    const api = client(); const ids: string[] = [];
    for (let i = 0; i < 2; i++) { const j = (await api.createJob({ templateId: "solo_a", photo: blob(10 + i), ageConfirmed: true })).job.job_id; env.store.setState(j, { state: "completed", output_key: `outputs/${j}.mp4`, created_at: 100 + i }); ids.push(j); }
    const seen: string[] = []; for await (const j of api.listAllJobs(1)) seen.push(j.job_id);
    expect(seen).toEqual([...ids].reverse());
  });
  it("turns every API error into a MytrendApiError with a stable code, a safe message, the category, the request id, and a next step for the screen", async () => {
    const api = client();
    const cases: [() => Promise<unknown>, string, string][] = [
      [() => api.createJob({ templateId: "solo_a", photo: blob(20), ageConfirmed: false }), "AGE_NOT_CONFIRMED", "confirm_age"],
      [() => api.createJob({ templateId: "nope", photo: blob(21), ageConfirmed: true }), "UNKNOWN_TEMPLATE", "choose_template"],
      [() => api.createJob({ templateId: "duo_a", photo: blob(22), photo2: blob(22), ageConfirmed: true, ageConfirmed2: true }), "SAME_PHOTO", "retake_photo"],
      [() => api.createJob({ templateId: "solo_a", photo: new Blob([new Uint8Array(100)]), ageConfirmed: true }), "UNSUPPORTED_TYPE", "retake_photo"],
      [() => api.createJob({ templateId: "duo_a", photo: blob(23), photo2: blob(24), ageConfirmed: true, ageConfirmed2: false }), "AGE_NOT_CONFIRMED", "confirm_age"],      // the SECOND person did not tick 18+
      [() => api.getJob("0".repeat(24)), "NOT_FOUND", "retry_later"],
      [() => client({ getToken: () => "garbage" }).listTemplates(), "UNAUTHENTICATED", "sign_in"],
    ];
    for (const [fn, code, action] of cases) {
      const e = await fn().catch((x) => x) as MytrendApiError;
      expect(e, code).toBeInstanceOf(MytrendApiError);
      expect([e.code, describeError(e).action], code).toEqual([code, action]);
      expect(e.message.length).toBeGreaterThan(5);
      expect(e.requestId).toMatch(/^[0-9a-f-]{36}$/);
    }
    for (let i = 0; i < 2; i++) await api.createJob({ templateId: "solo_a", photo: blob(30 + i), ageConfirmed: true });
    const cap = await api.createJob({ templateId: "solo_a", photo: blob(33), ageConfirmed: true }).catch((x) => x) as MytrendApiError;
    expect([cap.code, cap.status, describeError(cap).action]).toEqual(["TOO_MANY_JOBS", 429, "wait"]);
  });
  it("with a consent wording configured the client's declarations are enforced: single and duo, accepted and rejected", async () => {
    env.rt.consentWording = "approved-v1";
    const api = client();
    const rej = async (fn: () => Promise<unknown>) => { const e = await fn().catch((x) => x) as MytrendApiError; return [e.code, describeError(e).action, e.status]; };
    // single person
    expect(await rej(() => api.createJob({ templateId: "solo_a", photo: blob(50), ageConfirmed: true }))).toEqual(["CONSENT_NOT_CONFIRMED", "confirm_consent", 422]);              // rights not sent
    expect(await rej(() => api.createJob({ templateId: "solo_a", photo: blob(50), ageConfirmed: true, rightsConfirmed: false }))).toEqual(["CONSENT_NOT_CONFIRMED", "confirm_consent", 422]);
    expect(await rej(() => api.createJob({ templateId: "solo_a", photo: blob(50), ageConfirmed: false, rightsConfirmed: true }))).toEqual(["AGE_NOT_CONFIRMED", "confirm_age", 422]);
    const ok = await api.createJob({ templateId: "solo_a", photo: blob(50), ageConfirmed: true, rightsConfirmed: true });
    expect([ok.created, (env.store as any).consents.get(ok.job.job_id).length]).toEqual([true, 1]);
    // duo: both people, both statements
    const d = (o: object) => api.createJob({ templateId: "duo_a", photo: blob(51), photo2: blob(52), ageConfirmed: true, ageConfirmed2: true, rightsConfirmed: true, rightsConfirmed2: true, ...o });
    expect(await rej(() => d({ rightsConfirmed2: false }))).toEqual(["CONSENT_NOT_CONFIRMED", "confirm_consent", 422]);
    expect(await rej(() => d({ rightsConfirmed2: undefined }))).toEqual(["CONSENT_NOT_CONFIRMED", "confirm_consent", 422]);
    expect(await rej(() => d({ rightsConfirmed: false }))).toEqual(["CONSENT_NOT_CONFIRMED", "confirm_consent", 422]);
    expect(await rej(() => d({ ageConfirmed2: false }))).toEqual(["AGE_NOT_CONFIRMED", "confirm_age", 422]);
    const both = await d({});
    expect((env.store as any).consents.get(both.job.job_id).map((r: any) => r.slot)).toEqual([1, 2]);
  });
  it("a finished video that is gone is VIDEO_UNAVAILABLE with the 'expired' action; a failed job has no video", async () => {
    const api = client(); const id = (await api.createJob({ templateId: "solo_a", photo: blob(40), ageConfirmed: true })).job.job_id;
    env.store.setState(id, { state: "completed", output_key: `outputs/${id}.mp4` });
    const e = await api.getVideoLink(id).catch((x) => x) as MytrendApiError;
    expect([e.code, e.status, describeError(e).action]).toEqual(["VIDEO_UNAVAILABLE", 410, "expired"]);
    env.store.setState(id, { state: "failed", error_code: "NO_FACE", finished_at: 1 });
    const e2 = await api.getVideoLink(id).catch((x) => x) as MytrendApiError;
    expect([e2.code, e2.status]).toEqual(["JOB_NOT_COMPLETED", 409]);
    const failed = await api.getJob(id);
    expect([failed.state, failed.category, failed.can_retry]).toEqual(["failed", "photo", true]);
  });
});

describe("cancellation and who can fix what", () => {
  it("an abort while a request is in flight is CANCELLED (not a network error), for fetch uploads and plain requests", async () => {
    const aborting = ((_i: RequestInfo | URL, init?: RequestInit) => new Promise((_res, rej) => { init?.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError"))); })) as typeof fetch;
    const ac = new AbortController();
    const p = client({ fetchImpl: aborting } as never).createJob({ templateId: "solo_a", photo: blob(80), ageConfirmed: true, signal: ac.signal });
    setTimeout(() => ac.abort(), 10);
    const e = await p.catch((x) => x) as MytrendApiError;
    expect([e.code, e.status]).toEqual(["CANCELLED", 0]);
    const down = ((): Promise<Response> => Promise.reject(new TypeError("Failed to fetch"))) as typeof fetch;
    expect(((await client({ fetchImpl: down } as never).listTemplates().catch((x) => x)) as MytrendApiError).code).toBe("NETWORK");
  });
  it("userCanFix is true for photo problems and false for service problems and network errors", async () => {
    const photo = await client().createJob({ templateId: "solo_a", photo: blob(81), ageConfirmed: false }).catch((x) => x) as MytrendApiError;
    const service = await client({ getToken: () => "bad" } as never).listTemplates().catch((x) => x) as MytrendApiError;
    const down = await client({ fetchImpl: (() => Promise.reject(new TypeError("x"))) as typeof fetch } as never).listTemplates().catch((x) => x) as MytrendApiError;
    expect([photo.userCanFix, service.userCanFix, down.userCanFix]).toEqual([true, false, false]);
  });
});

describe("token refresh (401 -> refresh once -> retry)", () => {
  it("retries a request once with the refreshed token; sends nothing twice when the first token works", async () => {
    const counter = { n: 0 };
    let refreshed = 0;
    const api = client({ fetchImpl: inProcessFetch(counter), getToken: () => "expired-token", refreshToken: async () => { refreshed++; return tok; } } as never);
    expect((await api.listTemplates()).length).toBe(3);
    expect([refreshed, counter.n]).toEqual([1, 2]);
    const good = client({ fetchImpl: inProcessFetch(counter), refreshToken: async () => { throw new Error("must not be called"); } } as never);
    counter.n = 0; await good.listTemplates();
    expect(counter.n).toBe(1);
  });
  it("retries an UPLOAD after a 401 (nothing was processed, so it is safe) and surfaces UNAUTHENTICATED if the refresh does not help", async () => {
    const api = client({ getToken: () => "expired-token", refreshToken: async () => tok } as never);
    expect((await api.createJob({ templateId: "solo_a", photo: blob(50), ageConfirmed: true })).created).toBe(true);
    const bad = client({ getToken: () => "expired-token", refreshToken: async () => "still-bad" } as never);
    const e = await bad.createJob({ templateId: "solo_a", photo: blob(51), ageConfirmed: true }).catch((x) => x) as MytrendApiError;
    expect([e.code, describeError(e).action]).toEqual(["UNAUTHENTICATED", "sign_in"]);
  });
});

describe("upload progress (XMLHttpRequest path)", () => {
  it("reports progress, returns the job, and sends the same request the fetch path sends", async () => {
    const events: number[] = []; const api = client();
    const r = await api.createJob({ templateId: "duo_a", photo: blob(60), photo2: blob(61), ageConfirmed: true, ageConfirmed2: true, onUploadProgress: (p) => events.push(p.fraction) });
    expect(events).toEqual([0.25, 1]);
    expect([r.created, r.job.template_id, r.job.state]).toEqual([true, "duo_a", "queued"]);
    expect(FakeXHR.opened[0].auth).toBe(`Bearer ${tok}`);
  });
  it("maps a refusal to the same typed error as the fetch path", async () => {
    const e = await client().createJob({ templateId: "solo_a", photo: blob(62), ageConfirmed: false, onUploadProgress: () => undefined }).catch((x) => x) as MytrendApiError;
    expect([e.code, e.category, e.userCanFix, !!e.requestId]).toEqual(["AGE_NOT_CONFIRMED", "photo", true, true]);
  });
  it("a dropped connection is NETWORK and an abort is CANCELLED", async () => {
    FakeXHR.mode = "networkError";
    const e = await client().createJob({ templateId: "solo_a", photo: blob(63), ageConfirmed: true, onUploadProgress: () => undefined }).catch((x) => x) as MytrendApiError;
    expect([e.code, e.status, describeError(e).action]).toEqual(["NETWORK", 0, "retry_later"]);
    FakeXHR.mode = "slow"; const ac = new AbortController();
    const p = client().createJob({ templateId: "solo_a", photo: blob(64), ageConfirmed: true, onUploadProgress: () => undefined, signal: ac.signal });
    setTimeout(() => ac.abort(), 30);
    expect(((await p.catch((x) => x)) as MytrendApiError).code).toBe("CANCELLED");
  });
  it("a refreshed token also works on the upload path", async () => {
    const api = client({ getToken: () => "expired-token", refreshToken: async () => tok } as never);
    expect((await api.createJob({ templateId: "solo_a", photo: blob(65), ageConfirmed: true, onUploadProgress: () => undefined })).created).toBe(true);
    expect(FakeXHR.opened.map((o) => o.auth)).toEqual(["Bearer expired-token", `Bearer ${tok}`]);
  });
});

describe("polling resilience", () => {
  const flaky = (fails: number, status = 0): typeof fetch => { let n = 0; const real = inProcessFetch(); return (async (i: RequestInfo | URL, init?: RequestInit) => { if (n++ < fails) { if (status) return new Response(JSON.stringify({ error: { code: "SERVICE_UNAVAILABLE", message: "x", category: "service" } }), { status }); throw new TypeError("network down"); } return real(i, init); }) as typeof fetch; };
  const make = async (fetchImpl: typeof fetch) => { const id = (await client().createJob({ templateId: "solo_a", photo: blob(70), ageConfirmed: true })).job.job_id; env.store.setState(id, { state: "completed", output_key: `outputs/${id}.mp4`, progress: 100 }); return { api: client({ fetchImpl } as never), id }; };
  it("tolerates a few network drops and 503s in a row while polling", async () => {
    for (const f of [flaky(3), flaky(3, 503)]) { const { api, id } = await make(f); expect((await api.waitForJob(id, { pollMs: 1 })).state).toBe("completed"); env.store.rows.clear(); }
  });
  it("gives up after too many consecutive failures, and stops at once on 404 or 401", async () => {
    const { api, id } = await make(flaky(99));
    expect(((await api.waitForJob(id, { pollMs: 1, maxTransientErrors: 2 }).catch((x) => x)) as MytrendApiError).code).toBe("NETWORK");
    const e404 = await client().waitForJob("0".repeat(24), { pollMs: 1 }).catch((x) => x) as MytrendApiError;
    expect(e404.code).toBe("NOT_FOUND");
    const e401 = await client({ getToken: () => "bad" } as never).waitForJob(id, { pollMs: 1 }).catch((x) => x) as MytrendApiError;
    expect(e401.code).toBe("UNAUTHENTICATED");
  });
  it("stops when the screen closes (abort) and switches to the slow interval after the first minute", async () => {
    const id = (await client().createJob({ templateId: "solo_a", photo: blob(71), ageConfirmed: true })).job.job_id;     // stays queued
    const ac = new AbortController(); const p = client().waitForJob(id, { pollMs: 5, signal: ac.signal });
    setTimeout(() => ac.abort(), 40);
    expect(((await p.catch((x) => x)) as MytrendApiError).code).toBe("CANCELLED");
    let calls = 0; const counting = inProcessFetch({ get n() { return calls; }, set n(v) { calls = v; } });
    const ac2 = new AbortController(); const q = client({ fetchImpl: counting } as never).waitForJob(id, { pollMs: 1, slowPollMs: 60, slowAfterMs: 0, signal: ac2.signal });
    setTimeout(() => ac2.abort(), 150);
    await q.catch(() => undefined);
    expect(calls).toBeLessThanOrEqual(4);                                             // slow mode: about one poll per 60 ms, not one per millisecond
  });
});

describe("rate limiting (429 RATE_LIMITED)", () => {
  it("the client reports RATE_LIMITED with the server's Retry-After and the 'wait' action", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1000, userReadPerMinute: 2, userWritePerMinute: 10 });
    const api = client();
    await api.listTemplates(); await api.listTemplates();
    const e = await api.listTemplates().catch((x) => x) as MytrendApiError;
    expect(e).toBeInstanceOf(MytrendApiError);
    expect([e.code, e.status, e.category, describeError(e).action]).toEqual(["RATE_LIMITED", 429, "service", "wait"]);
    expect(e.retryAfterSeconds).toBeGreaterThanOrEqual(1);
    expect(e.retryAfterSeconds).toBeLessThanOrEqual(60);
  });
  it("polling does NOT give up on a rate-limited answer: it waits Retry-After seconds and carries on until the job finishes (even beyond the transient-error budget)", async () => {
    const api0 = client(); const id = (await api0.createJob({ templateId: "solo_a", photo: blob(60), ageConfirmed: true })).job.job_id;
    env.store.setState(id, { state: "completed", progress: 100, finished_at: 9 });
    const real = inProcessFetch(); let limited = 0;
    const flaky = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (new URL(new Request(input as string, init).url).pathname === `/v1/jobs/${id}` && limited < 2) {
        limited++;
        return new Response(JSON.stringify({ error: { code: "RATE_LIMITED", message: "Too many requests. Please wait a moment and try again.", category: "service" } }), { status: 429, headers: { "Retry-After": "1", "Content-Type": "application/json" } });
      }
      return real(input, init);
    }) as typeof fetch;
    const t0 = Date.now();
    const done = await client({ fetchImpl: flaky }).waitForJob(id, { pollMs: 5, maxTransientErrors: 1 });
    expect(done.state).toBe("completed");
    expect(limited).toBe(2);
    expect(Date.now() - t0).toBeGreaterThanOrEqual(1900);        // two waits of the one second the server asked for
  });
  it("a rate-limited answer is not retried silently by a plain call: the caller sees it (only polling waits)", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1000, userReadPerMinute: 1, userWritePerMinute: 10 });
    const api = client(); await api.listTemplates();
    await expect(api.getJob("0".repeat(24))).rejects.toMatchObject({ code: "RATE_LIMITED" });
  });
});

describe("the generated JavaScript copy and the handoff hygiene", () => {
  const examples = path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF", "examples");
  it("the generated .mjs files are exactly what `npm run build:examples` produces from the TypeScript sources", async () => {
    // @ts-ignore -- a plain .mjs build tool without type declarations
    const { render } = await import("../scripts/build-examples.mjs") as { render: (n: string) => string };
    for (const n of ["mytrend_client", "demo", "demo_failures"]) expect(readFileSync(path.join(examples, n + ".mjs"), "utf8"), `${n}.mjs is stale: run npm run build:examples`).toBe(render(n));
  });
  const walk = (d: string): string[] => readdirSync(d).flatMap((f) => { const p = path.join(d, f); return statSync(p).isDirectory() ? walk(p) : [p]; });
  const handoff = path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF");
  const textFiles = walk(handoff).filter((f) => /\.(md|ts|tsx|mjs|js|json|yaml|yml|html|py|txt)$/.test(f));
  it("no handoff file contains something that looks like a real credential, token or connection string", () => {
    const bad = /(rpa_[A-Za-z0-9]{10,}|AKIA[A-Z0-9]{12,}|sk_(live|test)_[A-Za-z0-9]+|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|postgres(ql)?:\/\/[^ "'<>]*:[^ "'<>@]{3,}@[^ "'<>]+|BEGIN (RSA |EC )?PRIVATE KEY|service_role)/;
    for (const f of textFiles) expect(bad.exec(readFileSync(f, "utf8"))?.[0] ?? null, f).toBeNull();
  });
  it("the frontend examples and the guide's code never ask for RunPod, storage, database or signing secrets", () => {
    const forbidden = /(RUNPOD|S3_SECRET|S3_ACCESS|SECRET_ACCESS_KEY|DATABASE_URL|SERVICE_ROLE|AUTH_JWT_SECRET|MEDIA_SIGNING_SECRET|R2_)/;
    for (const f of textFiles.filter((x) => x.includes(`${path.sep}examples${path.sep}`))) expect(forbidden.exec(readFileSync(f, "utf8"))?.[0] ?? null, f).toBeNull();
    const guide = path.join(handoff, "FRONTEND_GUIDE.md");
    try { for (const m of readFileSync(guide, "utf8").matchAll(/```[a-z]*\n([\s\S]*?)```/g)) expect(forbidden.exec(m[1])?.[0] ?? null, "a code block of FRONTEND_GUIDE.md").toBeNull(); } catch (e) { if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e; }
  });
  it("the Postman environments hold no token and no real URL", () => {
    for (const n of ["local-real", "staging"]) {
      const env = JSON.parse(readFileSync(path.join(handoff, `Mytrend_AI.${n}.postman_environment.json`), "utf8"));
      expect(env.values.find((v: { key: string }) => v.key === "access_token").value).toBe("");
    }
    expect(JSON.parse(readFileSync(path.join(handoff, "Mytrend_AI.staging.postman_environment.json"), "utf8")).values.find((v: { key: string }) => v.key === "base_url").value).toBe("");
  });
});
