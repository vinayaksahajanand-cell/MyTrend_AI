// The Postman collection (docs/API_HANDOFF/Mytrend_AI.postman_collection.json) is VALIDATED and EXECUTED here, so it cannot rot:
//  * static checks: every OpenAPI operation has a request, every request has a test script, every {{variable}} exists in the collection, no secret or token in any file, environments are consistent;
//  * dynamic checks: the whole collection is run, request by request, with a minimal Postman runtime (pm.test, pm.expect, collection variables, postman.setNextRequest, the same Bearer auth rule),
//    once against the REAL route handlers (in process, a real signed token) and once against the MOCK server (real HTTP on 127.0.0.1). Every embedded Postman test script must pass on both.
// Synthetic images only (no faces); no network beyond loopback; no account, no database, no R2.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { readFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { parse } from "yaml";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as docsRoute from "../app/v1/docs/route";
import * as healthRoute from "../app/v1/health/route";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as reportRoute from "../app/v1/jobs/[id]/report/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import * as media from "../app/v1/media/[token]/route";
import * as openapiRoute from "../app/v1/openapi.yaml/route";
import * as categoriesRoute from "../app/v1/categories/route";
import * as categoryTemplatesRoute from "../app/v1/categories/[id]/templates/route";
import * as templateRoute from "../app/v1/templates/[id]/route";
import * as templates from "../app/v1/templates/route";
import { BASE, makeEnv, mint, png, type TestEnv } from "./helpers";

const HANDOFF = path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF");
const collection = JSON.parse(readFileSync(path.join(HANDOFF, "Mytrend_AI.postman_collection.json"), "utf8"));
const spec: any = parse(readFileSync(path.join(HANDOFF, "openapi.yaml"), "utf8"));
const ENV_FILES = ["local-mock", "local-real", "staging"].map((n) => ({ n, env: JSON.parse(readFileSync(path.join(HANDOFF, `Mytrend_AI.${n}.postman_environment.json`), "utf8")) }));

interface Item { name: string; request?: any; response?: any[]; event?: { listen: string; script: { exec: string[] } }[]; item?: Item[] }
const flat = (items: Item[]): Item[] => items.flatMap((i) => (i.item ? flat(i.item) : [i]));
const all = flat(collection.item);
const byName = (start: string) => { const f = all.find((i) => i.name.startsWith(start)); if (!f) throw new Error("no request named " + start); return f; };
const U1 = "11111111-1111-4111-8111-111111111111";

// ------------------------------------------------------------------------------------------------ static checks
describe("the Postman collection: static validation", () => {
  it("is a v2.1 collection with Bearer auth from {{access_token}} and every variable it uses defined", () => {
    expect(collection.info.schema).toContain("v2.1.0");
    expect(collection.auth).toMatchObject({ type: "bearer" });
    expect(collection.auth.bearer[0].value).toBe("{{access_token}}");
    const defined = new Set<string>(collection.variable.map((v: any) => v.key));
    const text = JSON.stringify(collection);
    const used = new Set([...text.matchAll(/\{\{([A-Za-z_]+)\}\}/g)].map((m) => m[1]));
    for (const v of used) expect(defined.has(v), `{{${v}}} is used but not defined`).toBe(true);
    for (const v of ["base_url", "access_token", "template_solo", "template_duo", "job_id", "download_url"]) expect(defined.has(v), v).toBe(true);
  });

  it("has a request for EVERY operation of openapi.yaml (including both DELETEs) and each has a test script and a description", () => {
    const norm = (raw: string) => raw.replace("{{base_url}}", "").split("?")[0].replace(/\{\{job_id\}\}/g, "{job_id}").replace(/\{\{template_(solo|duo)\}\}/g, "{template_id}").replace(/\{\{partner_template_id\}\}/g, "{template_id}").replace(/\{\{category_id\}\}/g, "{category_id}");
    const have = new Set(all.filter((i) => i.request.url.raw.startsWith("{{base_url}}/v1/")).map((i) => `${i.request.method} ${norm(i.request.url.raw)}`));
    const want = Object.entries(spec.paths as Record<string, any>).flatMap(([p, ops]) => Object.keys(ops).filter((m) => ["get", "post", "put", "patch", "delete"].includes(m)).map((m) => `${m.toUpperCase()} ${p}`));
    expect(want.length).toBeGreaterThanOrEqual(10);
    for (const w of want) expect(have.has(w), `no request for ${w}`).toBe(true);
    for (const i of all) {
      expect((i.event ?? []).some((e) => e.listen === "test" && e.script.exec.length > 0), `${i.name}: no test script`).toBe(true);
      expect(String(i.request.description ?? "").length, `${i.name}: no description`).toBeGreaterThan(20);
    }
  });

  it("covers the required examples: authentication, templates, solo, duo, polling, download, video-only delete, job delete, errors", () => {
    for (const n of ["Check your token", "List templates", "Solo video", "Duo video", "Job status (poll)", "Get video download link", "Download the video file", "Delete the video only", "Delete the job and its video", "Report a video"]) byName(n);
    const errs = collection.item.find((f: Item) => f.name.startsWith("7. Common errors")).item as Item[];
    expect(errs.map((e) => e.name.split(" ")[0] + " " + e.name.split(" ")[1])).toEqual(expect.arrayContaining(["404 NOT_FOUND:", "422 AGE_NOT_CONFIRMED", "409 JOB_NOT_COMPLETED"]));
  });

  it("documents responses: saved examples with status codes for the main requests, and error examples whose envelope is {error: {code, message, category}}", () => {
    expect(all.filter((i) => (i.response ?? []).length > 0).length).toBeGreaterThanOrEqual(18);
    for (const i of all) for (const r of i.response ?? []) {
      expect(typeof r.code, i.name).toBe("number");
      if (r.code >= 400 && r.body && !String(i.name).includes("health")) { const b = JSON.parse(r.body); expect(b.error ?? b.status, `${i.name} ${r.name}`).toBeTruthy(); if (b.error) expect(Object.keys(b.error).sort()).toEqual(["category", "code", "message"]); }
    }
    expect(byName("Delete the video only").response!.map((r) => r.code)).toEqual(expect.arrayContaining([204, 404, 409, 503]));
    expect(byName("Delete the job and its video").response!.map((r) => r.code)).toEqual(expect.arrayContaining([204, 404, 409, 503]));
  });

  it("holds no token, key or secret anywhere, and the environments are consistent with the collection", () => {
    const bad = /(rpa_[A-Za-z0-9]{10,}|AKIA[A-Z0-9]{12,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|postgres(ql)?:\/\/|BEGIN (RSA |EC )?PRIVATE KEY|service_role|AUTH_JWT_SECRET=|MEDIA_SIGNING_SECRET=)/;
    expect(bad.exec(JSON.stringify(collection))?.[0] ?? null).toBeNull();
    expect(collection.variable.find((v: any) => v.key === "access_token").value).toBe("");
    const keys = collection.variable.map((v: any) => v.key);
    for (const { n, env } of ENV_FILES) {
      expect(bad.exec(JSON.stringify(env))?.[0] ?? null, n).toBeNull();
      for (const k of ["base_url", "access_token", "template_solo", "template_duo", "job_id"]) expect(env.values.some((v: any) => v.key === k), `${n}: ${k}`).toBe(true);
      for (const v of env.values) expect(keys, `${n}: ${v.key} is not a collection variable`).toContain(v.key);
    }
    const real = ENV_FILES.find((e) => e.n === "local-real")!.env.values;
    expect(real.find((v: any) => v.key === "access_token")).toMatchObject({ value: "", type: "secret" });
    expect(real.find((v: any) => v.key === "base_url").value).toBe("http://localhost:8787");
  });
});

// ------------------------------------------------------------------------------------------------ a minimal Postman runtime
type Vars = Record<string, string>;
interface Outcome { name: string; code: number; tests: { name: string; ok: boolean; err?: string }[] }
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

class Runner {
  vars: Vars; seed = 100; outcomes: Outcome[] = [];
  constructor(private fetchImpl: typeof fetch, private token: string, initial: Vars) { this.vars = { ...initial }; }
  sub = (s: string) => s.replace(/\{\{([A-Za-z_]+)\}\}/g, (_, k) => this.vars[k] ?? "");

  async run(it: Item, pollDelayMs = 40): Promise<Outcome> {
    for (let round = 0; round < 70; round++) {
      const o = await this.once(it);
      this.outcomes.push(o);
      if (!o.tests.every((t) => t.ok) || !this.again) return o;
      await sleep(pollDelayMs);
    }
    throw new Error("poll loop did not end for " + it.name);
  }
  again = false;

  private async once(it: Item): Promise<Outcome> {
    const r = it.request; const headers: Record<string, string> = {};
    for (const h of r.header ?? []) headers[h.key] = this.sub(h.value);
    if (r.auth?.type !== "noauth" && !headers.Authorization) headers.Authorization = "Bearer " + this.sub("{{access_token}}");
    if (r.auth?.type === "noauth" && !headers.Authorization) delete headers.Authorization;
    let body: BodyInit | undefined;
    if (r.body?.mode === "formdata") {
      const fd = new FormData();
      for (const f of r.body.formdata) { if (f.type === "file") fd.append(f.key, new Blob([new Uint8Array(png(this.seed++))], { type: "image/png" }), f.key + ".png"); else fd.append(f.key, this.sub(f.value)); }
      body = fd;
    } else if (r.body?.mode === "raw") body = this.sub(r.body.raw);
    const res = await this.fetchImpl(this.sub(r.url.raw), { method: r.method, headers, body });
    const text = Buffer.from(await res.arrayBuffer()).toString("utf8");
    const out: Outcome = { name: it.name, code: res.status, tests: [] };
    let next: string | null | undefined;
    const pm = {
      info: { requestName: it.name },
      collectionVariables: { get: (k: string) => this.vars[k], set: (k: string, v: string) => { this.vars[k] = String(v); } },
      expect: (v: unknown) => (expect(v) as any),
      test: (name: string, fn: () => void) => { try { fn(); out.tests.push({ name, ok: true }); } catch (e) { out.tests.push({ name, ok: false, err: String((e as Error).message).slice(0, 200) }); } },
      response: {
        code: res.status, status: res.statusText, text: () => text, json: () => JSON.parse(text), headers: { get: (n: string) => res.headers.get(n) },
        to: { have: { status: (c: number) => { if (res.status !== c) throw new Error(`expected status ${c} but got ${res.status}`); } } },
      },
    };
    const postman = { setNextRequest: (n: string | null) => { next = n; } };
    for (const ev of it.event ?? []) if (ev.listen === "test") new Function("pm", "postman", "console", ev.script.exec.join("\n"))(pm, postman, { log: () => undefined });
    this.again = next === it.name;
    return out;
  }
}
const failures = (r: Runner) => r.outcomes.flatMap((o) => o.tests.filter((t) => !t.ok).map((t) => `${o.name} [HTTP ${o.code}]: ${t.name}: ${t.err}`));

/** The documented flows in a sensible order. `mockOnly` includes the request that only the mock understands. */
async function runAll(r: Runner, mockOnly: boolean) {
  const go = (n: string) => r.run(byName(n));
  await go("Check your token"); await go("Without a token"); await go("With a garbage token");
  await go("Health");
  await go("List templates"); await go("List categories"); await go("Templates of one category"); await go("Get one template");
  // solo: create -> poll -> link -> download -> video-only delete -> link is gone -> history -> job delete
  await go("Solo video"); await go("Job status (poll)");
  expect(r.vars.job_state).toBe("completed");
  await go("Get video download link"); expect(r.vars.download_url).not.toBe("");
  await go("Download the video file");
  await go("Delete the video only"); const gone = await go("Get video download link"); expect(gone.code).toBe(410);
  await go("My videos"); await go("Delete the job and its video");
  const probe = await r.run({ ...byName("Job status (poll)"), request: { ...byName("Job status (poll)").request, url: { raw: "{{base_url}}/v1/jobs/" + "0".repeat(24) } } });       // a deleted/unknown job is 404
  expect(probe.code).toBe(404); r.outcomes.pop();                                                                                                         // (its own 200-test is meant to fail here)
  // duo
  await go("Duo video"); await go("Job status (poll)"); await go("Get video download link"); await go("Delete the job and its video");
  // report
  await go("Solo video"); await go("Report a video"); await go("Job status (poll)"); await go("Delete the job and its video");
  // delete ALL my finished videos (the user has no running job here)
  await go("Solo video"); await go("Job status (poll)"); await go("Delete ALL my finished videos"); expect(r.outcomes.at(-1)!.code).toBe(200);
  // a failing job on the mock
  if (mockOnly) { await go("MOCK ONLY"); await go("Job status (poll)"); expect(r.vars.job_state).toBe("failed"); await go("Delete the job and its video"); }
  // common errors (the 409 request needs a job that is still running: create one right before)
  await go("Solo video");
  for (const i of flat(collection.item.find((f: Item) => f.name.startsWith("7. Common errors")).item)) await r.run(i);
  await go("OpenAPI contract"); await go("Swagger UI");
}

// ------------------------------------------------------------------------------------------------ run it against the REAL handlers
type H = (req: Request, ctx: { params: Promise<Record<string, string>> }) => Promise<Response>;
const table: [RegExp, Record<string, H>, string[]][] = [
  [/^\/v1\/health$/, healthRoute as unknown as Record<string, H>, []], [/^\/v1\/docs$/, docsRoute as unknown as Record<string, H>, []], [/^\/v1\/openapi\.yaml$/, openapiRoute as unknown as Record<string, H>, []],
  [/^\/v1\/categories$/, categoriesRoute as unknown as Record<string, H>, []], [/^\/v1\/categories\/([^/]+)\/templates$/, categoryTemplatesRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/templates$/, templates as unknown as Record<string, H>, []], [/^\/v1\/templates\/([^/]+)$/, templateRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/jobs$/, jobs as unknown as Record<string, H>, []], [/^\/v1\/jobs\/([^/]+)$/, jobRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/jobs\/([^/]+)\/video$/, videoRoute as unknown as Record<string, H>, ["id"]], [/^\/v1\/jobs\/([^/]+)\/report$/, reportRoute as unknown as Record<string, H>, ["id"]],
  [/^\/v1\/media\/([^/]+)$/, media as unknown as Record<string, H>, ["token"]],
];
const inProcessFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const req = new Request(input as string, init); const url = new URL(req.url);
  for (const [re, mod, names] of table) { const m = re.exec(url.pathname); if (m) return mod[req.method](req, { params: Promise.resolve(Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(m[i + 1])]))) }); }
  return new Response('{"error":{"code":"NOT_FOUND","message":"No such route.","category":"service"}}', { status: 404 });
}) as typeof fetch;

describe("the Postman collection executed against the REAL API handlers (local real mode, simulated video)", () => {
  let env: TestEnv; let token: string;
  beforeAll(async () => {
    token = await mint(U1);
    env = makeEnv({ memory: { simulate: { speed: 50, onComplete: async (row) => { await env.storage.putBytes(`outputs/${row.id}.mp4`, Buffer.from("....ftypmp42-postman-collection-test")); return `outputs/${row.id}.mp4`; } } } });
  });
  afterAll(() => env.cleanup());
  it("every request's own test script passes, in the documented order", async () => {
    const r = new Runner(inProcessFetch, token, { base_url: BASE, access_token: token, template_solo: "mock_solo_1", template_duo: "mock_duo_1", job_id: "", job_state: "", poll_count: "0", cursor: "", download_url: "" });
    await runAll(r, false);
    expect(failures(r)).toEqual([]);
    expect(r.outcomes.length).toBeGreaterThan(40);
    expect(r.vars.template_solo).toBe("solo_a"); expect(r.vars.template_duo).toBe("duo_a");            // the Templates request adapts the variables to the catalog that really exists
    const codes = (n: string) => r.outcomes.filter((o) => o.name.startsWith(n)).map((o) => o.code);
    expect(codes("Delete the video only")).toContain(204); expect(codes("Delete the job and its video")).toEqual([204, 204, 204]); expect(codes("Delete ALL my finished videos")).toEqual([200]);
    expect(codes("Without a token")).toEqual([401]); expect(codes("With a garbage token")).toEqual([401]);
  }, 60000);
});

// ------------------------------------------------------------------------------------------------ and against the MOCK server over HTTP
function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) { try { return execFileSync(cmd, [...pre, "-c", "import sys;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ } }
  return null;
}
const PY = findPython();
const freePort = () => new Promise<number>((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = (s.address() as net.AddressInfo).port; s.close(() => res(p)); }); });
const d = PY ? describe : describe.skip;
d("the Postman collection executed against the MOCK server (real HTTP on 127.0.0.1)", () => {
  let mock: ChildProcess | null = null; let port = 0;
  beforeAll(async () => {
    port = await freePort();
    mock = spawn(PY!, ["-I", path.join(HANDOFF, "mock_server", "mock_server.py"), "--port", String(port)], { env: { ...process.env, MOCK_SPEED: "50" }, stdio: "ignore" });
    for (let i = 0; i < 60; i++) { try { if ((await fetch(`http://127.0.0.1:${port}/v1/health`)).ok) return; } catch { /* starting */ } await sleep(250); }
    throw new Error("the mock server did not start");
  });
  afterAll(() => { mock?.kill(); });
  it("every request's own test script passes on the mock too (any non-empty token; mock-only requests included)", async () => {
    const r = new Runner(fetch, "any-token-works-on-the-mock", { base_url: `http://127.0.0.1:${port}`, access_token: "any-token-works-on-the-mock", template_solo: "mock_solo_1", template_duo: "mock_duo_1", job_id: "", job_state: "", poll_count: "0", cursor: "", download_url: "" });
    await runAll(r, true);
    expect(failures(r)).toEqual([]);
    expect(r.vars.template_solo).toBe("mock_solo_1");
    const codes = (n: string) => r.outcomes.filter((o) => o.name.startsWith(n)).map((o) => o.code);
    expect(codes("Without a token")).toEqual([401]); expect(codes("With a garbage token")).toEqual([200]);          // the mock accepts any non-empty token
    expect(codes("Delete the job and its video")).toEqual([204, 204, 204, 204]); expect(codes("Delete ALL my finished videos")).toEqual([200]);
  }, 90000);
});

// ------------------------------------------------------------------------------------------------ optional: against a RUNNING local API (the real `npm run dev`, simulated video)
// MYTREND_POSTMAN_LIVE_URL=http://localhost:8796 MYTREND_POSTMAN_LIVE_TOKEN=<output of `npm run --silent token`> npx vitest run test/postman_collection.test.ts
// Skipped by default. Creates and deletes jobs of the token's user on that server only; sends nothing anywhere else.
const LIVE = process.env.MYTREND_POSTMAN_LIVE_URL, LIVE_TOKEN = process.env.MYTREND_POSTMAN_LIVE_TOKEN;
(LIVE && LIVE_TOKEN ? describe : describe.skip)("the Postman collection executed against a RUNNING local API (opt-in)", () => {
  it("every request's own test script passes against the live server, with the token from `npm run --silent token`", async () => {
    const r = new Runner(fetch, LIVE_TOKEN!, { base_url: LIVE!.replace(/\/+$/, ""), access_token: LIVE_TOKEN!, template_solo: "mock_solo_1", template_duo: "mock_duo_1", job_id: "", job_state: "", poll_count: "0", cursor: "", download_url: "" });
    await runAll(r, false);
    expect(failures(r)).toEqual([]);
    expect(r.outcomes.filter((o) => o.name.startsWith("Without a token")).map((o) => o.code)).toEqual([401]);
  }, 180000);
});
