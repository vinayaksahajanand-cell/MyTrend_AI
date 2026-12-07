import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { parseSimulatedFailures, runtimeFromEnv } from "../lib/runtime";
import { FIXTURES, ISSUER, TEST_SECRET } from "./helpers";

const dirs: string[] = [];
afterEach(() => { for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true }); });
const sample = path.join(tmpdir(), "mytrend-sample-video.mp4");

const dev = (over: Record<string, string | undefined> = {}) => {
  const d = mkdtempSync(path.join(tmpdir(), "rt-")); dirs.push(d);
  writeFileSync(sample, "x");
  return {
    NODE_ENV: "development", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: TEST_SECRET, STORAGE_DRIVER: "local", LOCAL_STORAGE_DIR: path.join(d, "s"), PUBLIC_BASE_URL: "http://localhost:8787",
    MEDIA_SIGNING_SECRET: "m".repeat(40), API_STORE: "memory", DEV_SAMPLE_VIDEO: sample, TEMPLATE_REGISTRY_PATH: path.join(FIXTURES, "registry.json"), CATALOG_PATH: path.join(FIXTURES, "catalog.json"), ...over,
  } as Record<string, string | undefined>;
};
const prod = (over: Record<string, string | undefined> = {}) => ({
  NODE_ENV: "production", CONSENT_WORDING_VERSION: "test-wording-v0", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: TEST_SECRET, STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://acct.r2.example.invalid", S3_BUCKET: "mytrend-videos", S3_ACCESS_KEY_ID: "AKIDEXAMPLE",
  S3_SECRET_ACCESS_KEY: "SECRETEXAMPLEKEY0123456789", DATABASE_URL_API: "postgresql://mytrend_api:pw@127.0.0.1:1/mytrend", API_CORS_ORIGINS: "https://app.example.invalid",
  TEMPLATE_REGISTRY_PATH: path.join(FIXTURES, "registry.json"), CATALOG_PATH: path.join(FIXTURES, "catalog.json"), ...over,
} as Record<string, string | undefined>);

describe("runtimeFromEnv: development", () => {
  it("builds the in-memory, local-folder setup for development and the no-GPU staging", () => {
    const rt = runtimeFromEnv(dev());
    expect(rt.localStorage).toBeTruthy();
    expect(rt.catalog.list().length).toBe(3);
    expect(rt.videoLinkTtlSeconds).toBe(600);
  });
  it("clamps the video link lifetime between 30 s and 1 hour", () => {
    expect(runtimeFromEnv(dev({ VIDEO_LINK_TTL_SECONDS: "5" })).videoLinkTtlSeconds).toBe(30);
    expect(runtimeFromEnv(dev({ VIDEO_LINK_TTL_SECONDS: "999999" })).videoLinkTtlSeconds).toBe(3600);
  });
  it("refuses without a database URL or the explicit memory switch", () => {
    expect(() => runtimeFromEnv(dev({ API_STORE: undefined }))).toThrow(/DATABASE_URL_API/);
  });
});

describe("DEV_SIMULATE_FAILURES (failed-job screens on the real local API)", () => {
  it("parses template=CODE pairs and refuses anything else", () => {
    expect(parseSimulatedFailures(undefined)).toEqual({});
    expect(parseSimulatedFailures("a_b=NO_FACE, c=NO_FACE_2 ,")).toEqual({ a_b: "NO_FACE", c: "NO_FACE_2" });
    for (const bad of ["a", "a=", "=NO_FACE", "a=NOT_A_CODE", "A B=NO_FACE", "a=NO_FACE=x", "../x=NO_FACE", "a=no_face"]) expect(() => parseSimulatedFailures(bad), bad).toThrow(/DEV_SIMULATE_FAILURES/);
  });
  it("jobs on the listed templates end failed with the chosen worker error; other templates still complete", async () => {
    const rt = runtimeFromEnv(dev({ DEV_SIMULATE_SPEED: "5000", DEV_SIMULATE_FAILURES: "solo_a=NO_FACE,duo_a=NO_FACE_2" }));
    const mk = async (n: number, tpl: string, u: string) => (await rt.store.create(u, { id: n.toString(16).padStart(24, "0"), templateId: tpl, idemKey: "k" + n, inputKey: "uploads/x.jpg", inputKey2: null })).jobId;
    const a = await mk(1, "solo_a", "u1"), b = await mk(2, "duo_a", "u2"), c = await mk(3, "solo_b", "u3");
    await new Promise((r) => setTimeout(r, 60));
    expect(await rt.store.getForUser(a, "u1")).toMatchObject({ state: "failed", error_code: "NO_FACE" });
    expect(await rt.store.getForUser(b, "u2")).toMatchObject({ state: "failed", error_code: "NO_FACE_2" });
    expect(await rt.store.getForUser(c, "u3")).toMatchObject({ state: "completed", progress: 100 });
  });
  it("a bad value stops the server from starting (no silent ignore)", () => {
    expect(() => runtimeFromEnv(dev({ DEV_SIMULATE_FAILURES: "solo_a=BOGUS" }))).toThrow(/DEV_SIMULATE_FAILURES/);
  });
});

describe("runtimeFromEnv: production fails closed", () => {
  it("accepts a complete production setup (the pool connects lazily, so no database is needed to build it)", async () => {
    const rt = runtimeFromEnv(prod());
    expect(rt.localStorage).toBeUndefined();
    await rt.store.close();
  });
  it("refuses local storage, the in-memory store, a wildcard CORS and a missing auth setup", () => {
    expect(() => runtimeFromEnv(prod({ STORAGE_DRIVER: "local" }))).toThrow(/refused in production/);
    expect(() => runtimeFromEnv(prod({ DATABASE_URL_API: undefined, API_STORE: "memory" }))).toThrow(/DATABASE_URL_API/);
    expect(() => runtimeFromEnv(prod({ API_CORS_ORIGINS: "*" }))).toThrow(/exact origins/);
    expect(() => runtimeFromEnv(prod({ AUTH_ISSUER: undefined }))).toThrow(/AUTH_ISSUER/);
    expect(() => runtimeFromEnv(prod({ AUTH_JWT_SECRET: undefined }))).toThrow(/exactly one/);
    expect(() => runtimeFromEnv(prod({ AUTH_JWT_SECRET: "short" }))).toThrow(/too short/);
    expect(() => runtimeFromEnv(prod({ S3_SECRET_ACCESS_KEY: undefined }))).toThrow(/S3_SECRET_ACCESS_KEY/);
  });
  it("defaults to the S3 driver in production, so forgetting STORAGE_DRIVER cannot select local storage", () => {
    expect(() => runtimeFromEnv(prod({ STORAGE_DRIVER: undefined, S3_BUCKET: undefined }))).toThrow(/S3_BUCKET/);
  });
  it("error messages name the missing variable, never a value", () => {
    try { runtimeFromEnv(prod({ S3_ACCESS_KEY_ID: undefined })); } catch (e) { const m = String((e as Error).message); expect(m).toContain("S3_ACCESS_KEY_ID"); expect(m).not.toContain("SECRETEXAMPLEKEY"); }
  });
});
