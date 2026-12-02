// Rate limiting: the limiter itself (fake clock), and through the REAL route handlers (429 RATE_LIMITED + Retry-After, per-user isolation, writes stricter than reads).
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import * as templates from "../app/v1/templates/route";
import * as health from "../app/v1/health/route";
import { RateLimiter, clientIp, limitsFromEnv, DEFAULT_LIMITS } from "../lib/ratelimit";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
const U2 = "22222222-2222-4222-8222-222222222222";

describe("RateLimiter", () => {
  it("allows exactly `limit` hits per window, then refuses with a Retry-After that counts down, then resets", () => {
    let t = 1_000_000;
    const rl = new RateLimiter({ ...DEFAULT_LIMITS }, () => t);
    for (let i = 0; i < 3; i++) expect(rl.hit("k", 3)).toEqual({ ok: true });
    t += 20_000;
    expect(rl.hit("k", 3)).toEqual({ ok: false, retryAfterSeconds: 40 });
    t += 39_000;
    expect(rl.hit("k", 3)).toEqual({ ok: false, retryAfterSeconds: 1 });
    t += 1_000;
    expect(rl.hit("k", 3)).toEqual({ ok: true });
  });
  it("keeps keys independent and writes stricter than reads", () => {
    const rl = new RateLimiter({ ipPerMinute: 5, userReadPerMinute: 4, userWritePerMinute: 2 });
    expect([rl.checkUser("a", true).ok, rl.checkUser("a", true).ok, rl.checkUser("a", true).ok]).toEqual([true, true, false]);
    expect(rl.checkUser("b", true).ok).toBe(true);
    expect([1, 2, 3, 4].map(() => rl.checkUser("a", false).ok)).toEqual([true, true, true, true]);
    expect(rl.checkUser("a", false).ok).toBe(false);
  });
  it("never grows without bound under many distinct keys", () => {
    let t = 0;
    const rl = new RateLimiter({ ...DEFAULT_LIMITS }, () => t, 60_000, 100);
    for (let i = 0; i < 1000; i++) rl.hit("k" + i, 5);
    expect((rl as any).buckets.size).toBeLessThanOrEqual(100);
  });
  it("ignores the address unless the proxy is trusted, and uses the LAST (proxy-appended) entry, not the client-supplied first", () => {
    const req = new Request("http://x/", { headers: { "x-forwarded-for": "6.6.6.6, 203.0.113.9" } });
    expect(clientIp(req, false)).toBeNull();
    expect(clientIp(req, true)).toBe("203.0.113.9");
    expect(clientIp(new Request("http://x/", { headers: { "x-forwarded-for": "not an ip!" } }), true)).toBeNull();
    expect(clientIp(new Request("http://x/"), true)).toBeNull();
  });
  it("reads limits from the environment and falls back on junk values", () => {
    expect(limitsFromEnv({ RATE_LIMIT_USER_WRITE_PER_MIN: "3", RATE_LIMIT_IP_PER_MIN: "abc", RATE_LIMIT_USER_READ_PER_MIN: "0" })).toEqual({ ...DEFAULT_LIMITS, userWritePerMinute: 3 });
  });
});

describe("rate limiting through the real routes", () => {
  let env: TestEnv; let t1: string, t2: string;
  beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
  afterEach(() => env.cleanup());

  it("answers 429 RATE_LIMITED with Retry-After and the standard envelope, per user, and does not affect another user", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1000, userReadPerMinute: 3, userWritePerMinute: 10 });
    for (let i = 0; i < 3; i++) expect((await call(templates.GET, "GET", "/v1/templates", { token: t1 })).status).toBe(200);
    const r = await call(templates.GET, "GET", "/v1/templates", { token: t1 });
    expect(r.status).toBe(429);
    expect(r.body).toEqual({ error: { code: "RATE_LIMITED", message: "Too many requests. Please wait a moment and try again.", category: "service" } });
    expect(Number(r.headers.get("retry-after"))).toBeGreaterThanOrEqual(1);
    expect(r.headers.get("x-request-id")).toBeTruthy();
    expect((await call(templates.GET, "GET", "/v1/templates", { token: t2 })).status).toBe(200);
  });
  it("limits job submissions separately (and before any photo is processed)", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1000, userReadPerMinute: 1000, userWritePerMinute: 2 });
    const send = () => call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "nope", age_confirmed: "true" }, { photo: png(1) }) });
    expect((await send()).status).toBe(404);
    expect((await send()).status).toBe(404);
    const r = await send();
    expect([r.status, r.body.error.code]).toEqual([429, "RATE_LIMITED"]);
    expect((await call(jobs.GET, "GET", "/v1/jobs", { token: t1 })).status).toBe(200);     // reads still allowed
  });
  it("counts unauthenticated floods by address only when the proxy is trusted", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 2, userReadPerMinute: 1000, userWritePerMinute: 1000 });
    env.rt.trustProxy = true;
    const h = { "x-forwarded-for": "198.51.100.7" };
    const codes: number[] = [];
    for (let i = 0; i < 4; i++) codes.push((await call(templates.GET, "GET", "/v1/templates", { token: "garbage", headers: h })).status);
    expect(codes).toEqual([401, 401, 429, 429]);
    expect((await call(templates.GET, "GET", "/v1/templates", { token: "garbage", headers: { "x-forwarded-for": "198.51.100.8" } })).status).toBe(401);
    env.rt.trustProxy = false;
    for (let i = 0; i < 4; i++) expect((await call(templates.GET, "GET", "/v1/templates", { token: "garbage", headers: h })).status).toBe(401);
  });
  it("rate-limits the public health route by address too", async () => {
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1, userReadPerMinute: 1000, userWritePerMinute: 1000 });
    env.rt.trustProxy = true;
    const h = { "x-forwarded-for": "198.51.100.9" };
    expect((await call(health.GET, "GET", "/v1/health", { headers: h })).status).toBeLessThan(500);
    expect((await call(health.GET, "GET", "/v1/health", { headers: h })).status).toBe(429);
  });
  it("exposes Retry-After to browsers on cross-origin calls (otherwise the app cannot read it), on both the 429 and ordinary answers", async () => {
    env.cleanup(); env = makeEnv({ cors: ["http://app.test"] });
    env.rt.limiter = new RateLimiter({ ipPerMinute: 1000, userReadPerMinute: 1, userWritePerMinute: 10 });
    const h = { origin: "http://app.test" };
    const ok = await call(templates.GET, "GET", "/v1/templates", { token: t1, headers: h });
    const limited = await call(templates.GET, "GET", "/v1/templates", { token: t1, headers: h });
    expect(limited.status).toBe(429);
    for (const r of [ok, limited]) {
      expect(r.headers.get("access-control-allow-origin")).toBe("http://app.test");
      expect(r.headers.get("access-control-expose-headers")).toBe("X-Request-Id, Retry-After");
    }
  });
  it("is off when the runtime has no limiter (existing behaviour)", async () => {
    for (let i = 0; i < 30; i++) expect((await call(templates.GET, "GET", "/v1/templates", { token: t1 })).status).toBe(200);
  });
});
