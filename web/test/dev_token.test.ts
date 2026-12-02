// Regression tests for the 2026-12-02 incident: "the token generator produces a JWT but GET /v1/templates answers 401, even after restarting the server".
// ROOT CAUSE: the server was started from a terminal that already had AUTH_JWT_SECRET set (an older value). A variable already in the environment always wins over web/.env.local (Next and
// `node --env-file` both), so the server verified with the OLD secret while `npm run token`, run from a clean terminal, signed with the file's NEW secret. Verification and minting were each
// correct; nothing made the mismatch visible. These tests pin: the mint script and the verifier agree on every setting, the mismatch IS rejected (no weakening) and is now explained
// (server log reason, start-up fingerprint and override warning, token script self-check), and no log or output ever contains a secret or a token.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as templates from "../app/v1/templates/route";
import { createVerifier, fingerprint, rejectReason } from "../lib/auth";
import { devAuthDiagnostics, parseEnvText } from "../lib/devdiag";
import { runtimeFromEnv, setRuntimeForTests } from "../lib/runtime";
import { ISSUER, TEST_SECRET, call, makeEnv, mint, type TestEnv } from "./helpers";

const SCRIPT = path.resolve(__dirname, "..", "scripts", "mint-dev-token.mjs");
const SECRET_A = "secret-A-the-one-the-server-inherited-from-the-shell-0123456789";   // 63 chars: test values only
const SECRET_B = "secret-B-the-new-one-written-in-the-env-local-file-9876543210ab";   // 62 chars: test values only
const UUID = "5b2c1f9e-3c4d-4a6b-8e7f-0a1b2c3d4e5f";
const JWT_RE = /^eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;

function runMint(args: string[], env: Record<string, string | undefined>, cwd = process.cwd()): Promise<{ code: number | null; stdout: string; stderr: string }> {
  const clean: Record<string, string> = {};
  for (const [k, v] of Object.entries({ ...process.env, AUTH_ISSUER: undefined, AUTH_JWT_SECRET: undefined, AUTH_AUDIENCE: undefined, NODE_ENV: undefined, API_BASE_URL: undefined, ...env } as Record<string, string | undefined>)) if (v !== undefined) clean[k] = v;
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [SCRIPT, ...args], { env: clean as unknown as NodeJS.ProcessEnv, cwd, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "", stderr = "";
    p.stdout.on("data", (d: Buffer) => (stdout += d)); p.stderr.on("data", (d: Buffer) => (stderr += d));
    p.on("close", (code) => resolve({ code, stdout, stderr }));
  });
}
const listen = (status: number | null, hits: { n: number }): Promise<{ server: Server; url: string }> => new Promise((resolve) => {
  const server = createServer((_req, res) => { hits.n++; if (status === null) { res.destroy(); return; } res.writeHead(status, { "content-type": "application/json" }); res.end("{}"); });
  server.listen(0, "127.0.0.1", () => resolve({ server, url: `http://127.0.0.1:${(server.address() as { port: number }).port}` }));
});

describe("the mint script and the verifier agree on every setting (the contract that was never tested directly)", () => {
  it("a token minted with the script's own settings is accepted by a verifier built from the same settings, and is a single clean JWT line on stdout", async () => {
    const r = await runMint([UUID, "--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B });
    expect(r.code).toBe(0);
    expect(r.stdout.trim().split("\n")).toHaveLength(1);
    expect(r.stdout.trim()).toMatch(JWT_RE);
    expect(await createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_B })(r.stdout.trim())).toEqual({ userId: UUID });
  });
  it("it honours AUTH_AUDIENCE and the default audience 'authenticated'", async () => {
    const t1 = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();
    const t2 = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B, AUTH_AUDIENCE: "my-app" })).stdout.trim();
    await expect(createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_B })(t1)).resolves.toBeTruthy();
    await expect(createVerifier({ issuer: ISSUER, audience: "my-app", secret: SECRET_B })(t2)).resolves.toBeTruthy();
    await expect(createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_B })(t2)).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
  });
  it("end to end through the real route: a token from the script opens GET /v1/templates when the server uses the same secret", async () => {
    const env: TestEnv = makeEnv();
    try {
      env.rt.verify = createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_B });
      const tok = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();
      const ok = await call(templates.GET, "GET", "/v1/templates", { token: tok });
      expect([ok.status, ok.body.templates.length]).toEqual([200, 3]);
    } finally { env.cleanup(); }
  });
});

describe("THE INCIDENT: the server verifies with another secret than the one the token was signed with", () => {
  let env: TestEnv; let warn: ReturnType<typeof vi.spyOn>;
  beforeEach(() => { env = makeEnv(); warn = vi.spyOn(console, "warn").mockImplementation(() => undefined); });
  afterEach(() => { env.cleanup(); vi.restoreAllMocks(); });

  it("is still REJECTED (authentication is not weakened): 401 with the same fixed message, whatever the reason", async () => {
    env.rt.verify = createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_A });                  // what the polluted server verifies with
    const tok = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();       // what `npm run token` signs with
    const r = await call(templates.GET, "GET", "/v1/templates", { token: tok });
    expect([r.status, r.body]).toEqual([401, { error: { code: "UNAUTHENTICATED", message: "Please sign in again.", category: "service" } }]);
    expect(r.text).not.toMatch(/signature|secret|fingerprint|key/i);                                                  // the CLIENT learns nothing
  });
  it("and the SERVER LOG now says why, without the token or any secret", async () => {
    env.rt.verify = createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_A });
    const tok = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();
    await call(templates.GET, "GET", "/v1/templates", { token: tok });
    expect(warn).toHaveBeenCalledTimes(1);
    const line = String(warn.mock.calls[0][0]);
    expect(line).toMatch(/^auth_rejected reason=signature/);
    for (const forbidden of [tok, tok.split(".")[2], SECRET_A, SECRET_B, UUID]) expect(JSON.stringify(warn.mock.calls)).not.toContain(forbidden);
  });
  it("the same token is accepted once the server uses the file's secret (the fix is configuration, not code)", async () => {
    const tok = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();
    env.rt.verify = createVerifier({ issuer: ISSUER, audience: "authenticated", secret: SECRET_B });
    expect((await call(templates.GET, "GET", "/v1/templates", { token: tok })).status).toBe(200);
  });
  it("a runtime built from the OVERRIDDEN environment rejects the file's token; one built from the file accepts it (the real runtime path)", async () => {
    const base = { NODE_ENV: "development", AUTH_ISSUER: ISSUER, STORAGE_DRIVER: "local", LOCAL_STORAGE_DIR: env.dir, PUBLIC_BASE_URL: "http://x", MEDIA_SIGNING_SECRET: "m".repeat(40), API_STORE: "memory", DEV_SAMPLE_VIDEO: __filename,
      TEMPLATE_REGISTRY_PATH: path.resolve(__dirname, "fixtures", "registry.json"), CATALOG_PATH: path.resolve(__dirname, "fixtures", "catalog.json") };
    const tok = (await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B })).stdout.trim();
    setRuntimeForTests(runtimeFromEnv({ ...base, AUTH_JWT_SECRET: SECRET_A }));
    expect((await call(templates.GET, "GET", "/v1/templates", { token: tok })).status).toBe(401);
    setRuntimeForTests(runtimeFromEnv({ ...base, AUTH_JWT_SECRET: SECRET_B }));
    expect((await call(templates.GET, "GET", "/v1/templates", { token: tok })).status).toBe(200);
  });
});

describe("rejection reasons in the log (never to the client)", () => {
  afterEach(() => vi.restoreAllMocks());
  const reasonFor = async (token: string, cfg = { issuer: ISSUER, audience: "authenticated", secret: TEST_SECRET }) => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    warn.mockClear();                                   // spyOn on an already-spied method returns the same spy: start each probe empty
    await createVerifier(cfg)(token).catch(() => undefined);
    const out = warn.mock.calls.map((c) => String(c[0]));
    expect(JSON.stringify(out)).not.toContain(token); expect(JSON.stringify(out)).not.toContain(cfg.secret);
    return out;
  };
  it("labels each failure kind", async () => {
    expect((await reasonFor(await mint(UUID, {}, { secret: "another-secret-another-secret-another-secret!!" })))[0]).toMatch(/^auth_rejected reason=signature/);
    expect((await reasonFor(await mint(UUID, {}, { exp: Math.floor(Date.now() / 1000) - 3600 })))[0]).toMatch(/reason=expired/);
    expect((await reasonFor(await mint(UUID, {}, { iss: "https://other.invalid/auth/v1" })))[0]).toMatch(/reason=claim:iss/);
    expect((await reasonFor(await mint(UUID, {}, { aud: "other-audience" })))[0]).toMatch(/reason=claim:aud/);
    expect((await reasonFor(await mint(UUID, {}, { alg: "HS512" })))[0]).toMatch(/reason=algorithm/);
    expect((await reasonFor("not-a-token"))[0]).toMatch(/reason=malformed/);
  });
  it("logs nothing for an accepted token, and nothing identifying for a rejected one", async () => {
    const ok = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    await createVerifier({ issuer: ISSUER, audience: "authenticated", secret: TEST_SECRET })(await mint(UUID));
    expect(ok).not.toHaveBeenCalled();
    expect(rejectReason(new Error("x"))).toBe("other");
    expect(rejectReason({ code: "ERR_JWT_CLAIM_VALIDATION_FAILED", claim: "bad value with spaces and $ymbols" })).toMatch(/^claim:\? /);   // a claim name is only echoed when it is a plain label
  });
});

describe("fingerprints", () => {
  it("are short, deterministic, differ between secrets, and say (unset) for nothing; they are not the secret", () => {
    expect(fingerprint(SECRET_A)).toMatch(/^[0-9a-f]{10}$/);
    expect(fingerprint(SECRET_A)).toBe(fingerprint(SECRET_A));
    expect(fingerprint(SECRET_A)).not.toBe(fingerprint(SECRET_B));
    expect(fingerprint(undefined)).toBe("(unset)");
    expect(SECRET_A).not.toContain(fingerprint(SECRET_A));
  });
});

describe("start-up diagnostics (development only)", () => {
  const dev = (o: Record<string, string | undefined> = {}) => ({ NODE_ENV: "development", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_A, ...o });
  const file = (o: Record<string, string> = {}) => ["# comment", "", `AUTH_ISSUER=${ISSUER}`, `AUTH_JWT_SECRET=${SECRET_A}`, ...Object.entries(o).map(([k, v]) => `${k}=${v}`)].join("\n");
  it("prints the key fingerprint and no warning when the environment and the file agree", () => {
    const lines = devAuthDiagnostics(dev(), file());
    expect(lines).toHaveLength(1);
    expect(lines[0]).toContain(fingerprint(SECRET_A));
    expect(lines.join("\n")).not.toMatch(/WARNING/);
  });
  it("WARNS when the environment's secret differs from .env.local, naming both fingerprints and the fix, never a secret", () => {
    const lines = devAuthDiagnostics(dev({ AUTH_JWT_SECRET: SECRET_A }), file().replace(SECRET_A, SECRET_B));
    const text = lines.join("\n");
    expect(text).toMatch(/WARNING: AUTH_JWT_SECRET/);
    expect(text).toContain(fingerprint(SECRET_A)); expect(text).toContain(fingerprint(SECRET_B));
    expect(text).toMatch(/Remove-Item Env:AUTH_JWT_SECRET/);
    expect(text).toMatch(/IGNORES the file's value/);
    expect(text).not.toContain(SECRET_A); expect(text).not.toContain(SECRET_B);
  });
  it("warns for a differing issuer or audience too (non-secret: shows both values)", () => {
    const text = devAuthDiagnostics(dev({ AUTH_ISSUER: "https://shell.invalid/auth/v1" }), file()).join("\n");
    expect(text).toMatch(/WARNING: AUTH_ISSUER/); expect(text).toContain("https://shell.invalid/auth/v1"); expect(text).toContain(ISSUER);
  });
  it("says nothing extra without a .env.local, or when the file does not define the setting", () => {
    expect(devAuthDiagnostics(dev(), null)).toHaveLength(1);
    expect(devAuthDiagnostics(dev(), "STORAGE_DRIVER=local\n")).toHaveLength(1);
  });
  it("is silent in production, and explains a missing key", () => {
    expect(devAuthDiagnostics({ ...dev(), NODE_ENV: "production" }, file().replace(SECRET_A, SECRET_B))).toEqual([]);
    expect(devAuthDiagnostics({ NODE_ENV: "development" }, null)[0]).toMatch(/NO verification key configured/);
    expect(devAuthDiagnostics({ NODE_ENV: "development", AUTH_JWKS_URL: "https://x.invalid/jwks" }, null)[0]).toMatch(/asymmetric keys/);
  });
  it("parses CRLF files, quotes and comments the way a .env file is written", () => {
    expect(parseEnvText('# c\r\nA=1\r\nB="two words"\r\nC=\'x\'\r\n\r\nnot a pair\r\n')).toEqual({ A: "1", B: "two words", C: "x" });
  });
  it("instrumentation.register() prints exactly this at server start (development), reading web/.env.local from the working directory", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "instr-")); const cwd = process.cwd();
    const saved = { ...process.env };
    const log = vi.spyOn(console, "log").mockImplementation(() => undefined);
    try {
      writeFileSync(path.join(dir, ".env.local"), file().replace(SECRET_A, SECRET_B));
      process.chdir(dir);
      Object.assign(process.env, { NEXT_RUNTIME: "nodejs", NODE_ENV: "development", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_A });
      await (await import("../instrumentation")).register();
      const out = log.mock.calls.map((c) => String(c[0])).join("\n");
      expect(out).toContain(fingerprint(SECRET_A)); expect(out).toMatch(/WARNING: AUTH_JWT_SECRET/); expect(out).not.toContain(SECRET_A); expect(out).not.toContain(SECRET_B);
      log.mockClear(); (process.env as Record<string, string>).NODE_ENV = "production";
      await (await import("../instrumentation")).register();
      expect(log).not.toHaveBeenCalled();
    } finally { process.chdir(cwd); for (const k of Object.keys(process.env)) if (!(k in saved)) delete process.env[k]; Object.assign(process.env, saved); rmSync(dir, { recursive: true, force: true }); vi.restoreAllMocks(); }
  });
});

describe("the token script's self-check and warnings", () => {
  const env = { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B };
  const servers: Server[] = [];
  afterEach(() => { for (const s of servers.splice(0)) s.close(); });
  it("a server that accepts the token: exit 0, 'verified' on stderr, token alone on stdout", async () => {
    const hits = { n: 0 }; const { server, url } = await listen(200, hits); servers.push(server);
    const r = await runMint([], { ...env, API_BASE_URL: url });
    expect([r.code, hits.n]).toEqual([0, 1]);
    expect(r.stderr).toMatch(/verified: the server at .* accepts this token/);
    expect(r.stdout.trim()).toMatch(JWT_RE);
  });
  it("a server that REJECTS the token: exit code 3, the fingerprint and the likely cause on stderr, the token still on stdout, no secret anywhere", async () => {
    const hits = { n: 0 }; const { server, url } = await listen(401, hits); servers.push(server);
    const r = await runMint([], { ...env, API_BASE_URL: url });
    expect(r.code).toBe(3);
    expect(r.stderr).toMatch(/REJECTED/); expect(r.stderr).toContain(fingerprint(SECRET_B)); expect(r.stderr).toMatch(/already set|ALREADY set/); expect(r.stderr).toMatch(/OLD server is still running/);
    expect(r.stdout.trim()).toMatch(JWT_RE);
    expect(r.stdout + r.stderr).not.toContain(SECRET_B);
    expect(r.stderr).not.toContain(r.stdout.trim());
  });
  it("no server running: exit 0 and a note that the token was not checked; --no-check never calls the server", async () => {
    const down = await runMint([], { ...env, API_BASE_URL: "http://127.0.0.1:9" });
    expect([down.code, /was not checked/.test(down.stderr)]).toEqual([0, true]);
    const hits = { n: 0 }; const { server, url } = await listen(401, hits); servers.push(server);
    const skipped = await runMint(["--no-check"], { ...env, API_BASE_URL: url });
    expect([skipped.code, hits.n]).toEqual([0, 0]);
  });
  it("warns when a value in this shell overrides the .env.local in the working folder", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "mint-"));
    try {
      writeFileSync(path.join(dir, ".env.local"), `AUTH_ISSUER=${ISSUER}\nAUTH_JWT_SECRET=${SECRET_B}\n`);
      const polluted = await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_A }, dir);
      expect(polluted.stderr).toMatch(/WARNING: AUTH_JWT_SECRET is set in THIS shell and overrides web\/\.env\.local/);
      expect(polluted.stderr).toContain(fingerprint(SECRET_A)); expect(polluted.stderr).toContain(fingerprint(SECRET_B));
      expect(polluted.stderr).not.toContain(SECRET_A); expect(polluted.stderr).not.toContain(SECRET_B);
      const clean = await runMint(["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: SECRET_B }, dir);
      expect(clean.stderr).not.toMatch(/WARNING/);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  });
  it("refuses production, a short secret, a missing issuer and a bad user id, printing no token", async () => {
    for (const [args, e] of [[["--no-check"], { ...env, NODE_ENV: "production" }], [["--no-check"], { AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: "short" }], [["--no-check"], { AUTH_JWT_SECRET: SECRET_B }], [["bad user!", "--no-check"], env]] as [string[], Record<string, string>][]) {
      const r = await runMint(args, e);
      expect(r.code, JSON.stringify(args)).toBe(2);
      expect(r.stdout).toBe("");
    }
  });
});
