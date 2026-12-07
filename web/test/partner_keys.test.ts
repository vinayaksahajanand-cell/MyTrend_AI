// Partner API keys (public API): authentication, isolation, revocation, rate limits and the key manager script. Real route handlers, fake stores, no network.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as jobs from "../app/v1/jobs/route";
import * as templates from "../app/v1/templates/route";
import { createPartnerVerifier, partnerUserId } from "../lib/partner_keys";
import { RateLimiter } from "../lib/ratelimit";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const ID = "ab12cd34", SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef", KEY = `mtk_${ID}_${SECRET}`;
let env: TestEnv, dir: string, file: string;
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const writeKeys = (keys: object[]) => writeFileSync(file, JSON.stringify({ keys }));
const rec = (o: object = {}) => ({ id: ID, name: "Acme", hash: sha(SECRET), status: "active", created: "2026-12-07T00:00:00Z", expires: null, ...o });
const asPartner = (end: string | null, key = KEY): { token: string; headers: Record<string, string> } => ({ token: key, headers: end ? { "x-mytrend-end-user": end } : {} });
const submit = (o: { token: string; headers: Record<string, string> }, seed = 1) => call(jobs.POST, "POST", "/v1/jobs", { token: o.token, headers: o.headers, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) }) });
const list = (o: { token: string; headers: Record<string, string> }) => call(jobs.GET, "GET", "/v1/jobs", o);

beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mtk-")); file = path.join(dir, "keys.json"); writeKeys([rec()]); env = makeEnv(); env.rt.partners = createPartnerVerifier(file); });
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); });

describe("partner key authentication", () => {
  it("a valid key with an end-user id can list templates and create a job", async () => {
    const t = await call(templates.GET, "GET", "/v1/templates", asPartner("user-1"));
    expect(t.status).toBe(200);
    const r = await submit(asPartner("user-1"));
    expect(r.status).toBe(202);
  });
  it("every wrong key looks the same: unknown id, wrong secret, malformed, revoked, expired", async () => {
    writeKeys([rec(), rec({ id: "11112222", status: "revoked", hash: sha("x".repeat(48)) }), rec({ id: "33334444", expires: "2020-01-01T00:00:00Z", hash: sha("y".repeat(48)) })]);
    const bad = [`mtk_deadbeef_${SECRET}`, `mtk_${ID}_${"f".repeat(48)}`, "mtk_garbage", `mtk_11112222_${"x".repeat(48)}`, `mtk_33334444_${"y".repeat(48)}`];
    for (const k of bad) {
      const r = await call(jobs.GET, "GET", "/v1/jobs", asPartner("u", k));
      expect([r.status, r.body.error.code]).toEqual([401, "UNAUTHENTICATED"]);
    }
  });
  it("the end-user header is required and checked", async () => {
    for (const end of [null, "", "has space", "x".repeat(129)]) {
      const r = await call(jobs.GET, "GET", "/v1/jobs", { token: KEY, headers: end === null ? {} : { "x-mytrend-end-user": end } });
      expect([r.status, r.body.error.code]).toEqual([400, "INVALID_REQUEST"]);
    }
  });
  it("a missing or unreadable key file means no key works (fail closed)", async () => {
    env.rt.partners = createPartnerVerifier(path.join(dir, "nope.json"));
    expect((await call(jobs.GET, "GET", "/v1/jobs", asPartner("u"))).status).toBe(401);
    writeFileSync(file, "{not json"); env.rt.partners = createPartnerVerifier(file);
    expect((await call(jobs.GET, "GET", "/v1/jobs", asPartner("u"))).status).toBe(401);
  });
  it("partner keys are refused when the feature is not configured, and a normal user token still works", async () => {
    env.rt.partners = undefined;
    expect((await call(jobs.GET, "GET", "/v1/jobs", asPartner("u"))).status).toBe(401);
    expect((await call(jobs.GET, "GET", "/v1/jobs", { token: await mint("11111111-1111-4111-8111-111111111111") })).status).toBe(200);
  });
  it("revoking the key stops it on the very next request", async () => {
    expect((await list(asPartner("u"))).status).toBe(200);
    writeKeys([rec({ status: "revoked" })]); const t = Date.now() / 1000 + 5; require("node:fs").utimesSync(file, t, t);
    expect((await list(asPartner("u"))).status).toBe(401);
  });
});

describe("isolation and rules", () => {
  it("each end user sees only its own jobs; another partner key and a normal user see none of them", async () => {
    const a = await submit(asPartner("alice")); const jid = a.body.job.job_id;
    expect((await list(asPartner("alice"))).body.jobs.map((j: any) => j.job_id)).toEqual([jid]);
    expect((await list(asPartner("bob"))).body.jobs).toEqual([]);
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${jid}`, { ...asPartner("bob"), params: { id: jid } })).status).toBe(404);
    const other = "cafe0001", secret2 = "9".repeat(48); writeKeys([rec(), rec({ id: other, hash: sha(secret2) })]);
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${jid}`, { ...asPartner("alice", `mtk_${other}_${secret2}`), params: { id: jid } })).status).toBe(404);
    expect((await call(jobRoute.GET, "GET", `/v1/jobs/${jid}`, { token: await mint("11111111-1111-4111-8111-111111111111"), params: { id: jid } })).status).toBe(404);
  });
  it("the 18+ confirmation is still required through a partner key", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { ...asPartner("alice"), body: form({ template_id: "solo_a", age_confirmed: "false" }, { photo: png(2) }) });
    expect([r.status, r.body.error.code]).toEqual([422, "AGE_NOT_CONFIRMED"]);
  });
  it("the per-end-user active-job cap still applies", async () => {
    const codes: number[] = [];
    for (let i = 0; i < 4; i++) codes.push((await submit(asPartner("carol"), 10 + i)).status);
    expect(codes.filter((c) => c === 202).length).toBeLessThanOrEqual(2);
    expect((await submit(asPartner("dave"), 99)).status).toBe(202);                           // another end user is not blocked by carol's cap
  });
  it("internal user ids are stable, opaque and valid", () => {
    expect(partnerUserId(ID, "alice")).toBe(partnerUserId(ID, "alice"));
    expect(partnerUserId(ID, "alice")).not.toBe(partnerUserId(ID, "bob"));
    expect(partnerUserId(ID, "alice")).toMatch(/^[A-Za-z0-9_-]{1,64}$/); expect(partnerUserId(ID, "alice")).not.toContain("alice");
  });
});

describe("rate limits", () => {
  it("the whole key shares one write bucket across all its end users", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 10_000, userReadPerMinute: 1000, userWritePerMinute: 3 });
    const codes: number[] = [];
    for (let i = 0; i < 6; i++) codes.push((await submit(asPartner("u" + i), 50 + i)).status);       // six DIFFERENT end users, one key
    expect(codes.slice(0, 3)).toEqual([202, 202, 202]); expect(codes.slice(3)).toEqual([429, 429, 429]);
  });
});

describe("the key manager script", () => {
  const run = (...a: string[]) => execFileSync(process.execPath, [path.resolve(__dirname, "../scripts/partner-key.mjs"), ...a, "--file", file], { encoding: "utf8" });
  it("create prints the key once, stores only its hash, and the key then authenticates; revoke closes it", async () => {
    writeFileSync(file, JSON.stringify({ keys: [] }));
    const out = run("create", "--name", "Test app"); const key = /mtk_[a-f0-9]{8}_[a-f0-9]{48}/.exec(out)![0];
    const stored = readFileSync(file, "utf8"); expect(stored).not.toContain(key.split("_")[2]); expect(stored).toContain(sha(key.split("_")[2]));
    env.rt.partners = createPartnerVerifier(file);
    expect((await list(asPartner("u", key))).status).toBe(200);
    run("revoke", "--id", key.split("_")[1]); const t = Date.now() / 1000 + 5; require("node:fs").utimesSync(file, t, t);
    expect((await list(asPartner("u", key))).status).toBe(401);
    expect(run("list")).toContain("revoked");
  });
});

