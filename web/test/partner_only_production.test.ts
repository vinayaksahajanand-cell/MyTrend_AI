// The partner-only PRODUCTION profile (docs/API_DEPLOY_RUNBOOK.md): the real runtime builder in NODE_ENV=production with synthetic placeholder settings. Nothing connects anywhere
// (the database pool and the S3 client are lazy) and no real secret is used.
import { createHash, randomBytes } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { runtimeFromEnv } from "../lib/runtime";
import { mint } from "./helpers";

const ID = "ab12cd34", SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef";
let dir: string, keys: string;
const base = (): Record<string, string> => ({
  NODE_ENV: "production", CONSENT_WORDING_VERSION: "test-wording-v0", AUTH_ISSUER: "https://partner-only.invalid", AUTH_AUDIENCE: "authenticated", AUTH_JWT_SECRET: randomBytes(32).toString("hex"),       // random, never shared: nobody can mint a user token
  DATABASE_URL_API: "postgresql://mytrend_api:placeholder@127.0.0.1:1/mytrend", STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://storage.invalid", S3_BUCKET: "mytrend-videos-test", S3_ACCESS_KEY_ID: "k", S3_SECRET_ACCESS_KEY: "s",
  TEMPLATE_REGISTRY_PATH: path.resolve(__dirname, "../data/dev/registry.json"), CATALOG_PATH: path.resolve(__dirname, "../data/dev/catalog.json"), API_CORS_ORIGINS: "", TRUST_PROXY: "1", PARTNER_KEYS_PATH: keys,
});
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "prod-")); keys = path.join(dir, "keys.json");
  writeFileSync(keys, JSON.stringify({ keys: [{ id: ID, name: "T", hash: createHash("sha256").update(SECRET).digest("hex"), status: "active", created: "2026-12-07T00:00:00Z", expires: null }] }));
});
afterEach(() => rmSync(dir, { recursive: true, force: true }));

describe("partner-only production profile", () => {
  it("builds in production with partner keys on, no browser origins and a random unshared JWT secret", async () => {
    const rt = runtimeFromEnv({ ...base(), PARTNER_KEYS_PATH: keys });
    try {
      expect(rt.partners).toBeTypeOf("function");
      expect(rt.corsOrigins).toEqual([]);
      expect(rt.trustProxy).toBe(true);
      expect(rt.partners!(`mtk_${ID}_${SECRET}`, "user-1").keyId).toBe(ID);
      await expect(rt.verify(await mint("someone", {}, { secret: "x".repeat(40) }))).rejects.toBeTruthy();      // a user token signed with any other secret is refused
    } finally { await (rt.store as any).close?.(); }
  });
  it("still fails closed on unsafe production settings", () => {
    const b = { ...base(), PARTNER_KEYS_PATH: keys };
    expect(() => runtimeFromEnv({ ...b, STORAGE_DRIVER: "local", LOCAL_STORAGE_DIR: dir, PUBLIC_BASE_URL: "http://x", MEDIA_SIGNING_SECRET: "y".repeat(40) })).toThrow(/local/);
    expect(() => runtimeFromEnv({ ...b, API_CORS_ORIGINS: "*" })).toThrow(/CORS/);
    expect(() => runtimeFromEnv({ ...b, AUTH_JWT_SECRET: "short" })).toThrow(/short/);
    expect(() => runtimeFromEnv({ ...b, DB_PROVIDER: "memory" })).toThrow();
    expect(() => runtimeFromEnv({ ...b, WORKER_NOTIFIER: "local-http", WORKER_NOTIFY_URL: "http://127.0.0.1:1" })).toThrow(/production/);
  });
  it("without PARTNER_KEYS_PATH partner keys are not accepted", async () => {
    const e = { ...base() }; delete (e as any).PARTNER_KEYS_PATH;
    const rt = runtimeFromEnv(e);
    try { expect(rt.partners).toBeUndefined(); } finally { await (rt.store as any).close?.(); }
  });
});
