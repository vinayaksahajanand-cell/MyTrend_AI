// scripts/real-check.mjs: the offline readiness check for real generation. It must say READY only for a complete real configuration, name each problem, and never print a value.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, describe, expect, it } from "vitest";

const SCRIPT = path.resolve(__dirname, "..", "scripts", "real-check.mjs");
const dir = mkdtempSync(path.join(tmpdir(), "realcheck-"));
afterAll(() => rmSync(dir, { recursive: true, force: true }));
const SECRET = "s3-secret-value-that-must-never-be-printed-0123456789";
const DB = "postgresql://mytrend_api:db-password-never-printed@db.example.invalid:5432/postgres";
const reg = (templates: unknown[]) => { const p = path.join(dir, `reg${Math.random()}.json`); writeFileSync(p, JSON.stringify({ templates })); return p; };
const cat = (templates: Record<string, unknown>) => { const p = path.join(dir, `cat${Math.random()}.json`); writeFileSync(p, JSON.stringify({ templates })); return p; };
const good = () => ({
  NODE_ENV: "production", AUTH_ISSUER: "https://x.invalid/auth/v1", AUTH_JWKS_URL: "https://x.invalid/auth/v1/.well-known/jwks.json", DATABASE_URL_API: DB, STORAGE_DRIVER: "s3",
  S3_ENDPOINT: "https://acct.r2.invalid", S3_BUCKET: "b", S3_ACCESS_KEY_ID: "AKIDNEVERPRINT", S3_SECRET_ACCESS_KEY: SECRET, API_CORS_ORIGINS: "https://app.example.invalid",
  TEMPLATE_REGISTRY_PATH: reg([{ id: "solo_a", faces: 1 }, { id: "duo_a", faces: 2 }]),
  CATALOG_PATH: cat({ solo_a: { title: "Solo A", preview_url: "https://p.invalid/a.mp4" }, duo_a: { title: "Duo A", slot_labels: ["Left", "Right"] } }),
});
function run(env: Record<string, string | undefined>): Promise<{ code: number | null; out: string }> {
  const clean: Record<string, string> = {};
  for (const [k, v] of Object.entries({ PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, ...env } as Record<string, string | undefined>)) if (v !== undefined) clean[k] = v;
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [SCRIPT], { env: clean as unknown as NodeJS.ProcessEnv, stdio: ["ignore", "pipe", "pipe"] });
    let out = ""; p.stdout.on("data", (d: Buffer) => (out += d)); p.stderr.on("data", (d: Buffer) => (out += d));
    p.on("close", (code) => resolve({ code, out }));
  });
}

describe("real-mode readiness check", () => {
  it("a complete real configuration is READY (exit 0) and nothing it read is printed", async () => {
    const r = await run(good());
    expect(r.code).toBe(0);
    expect(r.out).toMatch(/nothing missing/);
    for (const secret of [SECRET, "AKIDNEVERPRINT", "db-password-never-printed"]) expect(r.out).not.toContain(secret);
  });
  it.each([
    ["simulation store left on", { API_STORE: "memory" }, /API_STORE/],
    ["development simulation left on", { DEV_SIMULATE_SPEED: "1" }, /DEV_SIMULATE/],
    ["local storage", { STORAGE_DRIVER: "local" }, /STORAGE_DRIVER must be s3/],
    ["no database", { DATABASE_URL_API: undefined }, /DATABASE_URL_API/],
    ["no bucket secret", { S3_SECRET_ACCESS_KEY: undefined }, /S3_SECRET_ACCESS_KEY/],
    ["wildcard CORS", { API_CORS_ORIGINS: "*" }, /contains \*/],
    ["anonymous users allowed", { AUTH_ALLOW_ANONYMOUS: "1" }, /anonymous/],
    ["no auth key", { AUTH_JWKS_URL: undefined }, /neither AUTH_JWKS_URL nor AUTH_JWT_SECRET/],
    ["both auth keys", { AUTH_JWT_SECRET: "x".repeat(40) }, /exactly one/],
    ["missing registry file", { TEMPLATE_REGISTRY_PATH: path.join(dir, "nope.json") }, /TEMPLATE_REGISTRY_PATH/],
  ])("refuses: %s", async (_name, patch, re) => {
    const r = await run({ ...good(), ...patch });
    expect(r.code).toBe(1);
    expect(r.out).toMatch(re);
    expect(r.out).not.toContain(SECRET);
  });
  it("checks the catalog against the registry: missing title, mock template, two-person slot labels", async () => {
    const r = await run({ ...good(), TEMPLATE_REGISTRY_PATH: reg([{ id: "solo_a", faces: 1 }, { id: "duo_a", faces: 2 }, { id: "mock_solo_1", faces: 1 }, { id: "orphan", faces: 1 }]),
      CATALOG_PATH: cat({ solo_a: { title: "Solo A" }, duo_a: { title: "Duo A" }, mock_solo_1: { title: "M" } }) });
    expect(r.code).toBe(1);
    expect(r.out).toMatch(/duo_a: two-person template without two slot_labels/);
    expect(r.out).toMatch(/mock_solo_1: a mock template is in the real registry/);
    expect(r.out).toMatch(/orphan: no entry in the catalog/);
  });
});
