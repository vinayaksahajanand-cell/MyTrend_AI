// The local sign-in helper: registration rules (18+, password, duplicate), login, and that the token it issues is exactly what the API verifies (same checks as web/lib/auth.ts).
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { jwtVerify } from "jose";

const dir = mkdtempSync(path.join(tmpdir(), "devauth-"));
const SECRET = "frontend-test-only-secret-0123456789-abcdefghij";
writeFileSync(path.join(dir, "api.env"), `AUTH_ISSUER=https://test.invalid/auth/v1\nAUTH_JWT_SECRET=${SECRET}\n`);
writeFileSync(path.join(dir, "prod.env"), `NODE_ENV=production\nAUTH_ISSUER=https://test.invalid/auth/v1\nAUTH_JWT_SECRET=${SECRET}\n`);
process.env.MYTREND_DEVAUTH_DIR = path.join(dir, "store");
process.env.MYTREND_API_ENV = path.join(dir, "api.env");
const { handleAuth } = await import("../devauth.ts");

const good = { email: "Ann@Example.com", password: "correct horse", adult18: true };

test("registration needs a valid email, a password of 8+, and the 18+ confirmation", async () => {
  assert.equal((await handleAuth("register", { ...good, email: "nope" })).status, 400);
  assert.equal((await handleAuth("register", { ...good, password: "short" })).status, 400);
  assert.equal((await handleAuth("register", { ...good, adult18: false })).status, 400);
  assert.equal((await handleAuth("register", { ...good, adult18: "true" })).status, 400);          // exactly boolean true
  assert.equal((await handleAuth("login", good)).status, 401);                                      // none of the above created an account
});

test("register -> token the API would accept; duplicate refused; login works; wrong password refused", async () => {
  const r = await handleAuth("register", good);
  assert.equal(r.status, 200);
  const b = r.body as { token: string; email: string; expires_at: number };
  assert.equal(b.email, "ann@example.com");
  const { payload, protectedHeader } = await jwtVerify(b.token, new TextEncoder().encode(SECRET), { issuer: "https://test.invalid/auth/v1", audience: "authenticated", algorithms: ["HS256"] });
  assert.equal(protectedHeader.alg, "HS256");
  assert.equal(payload.role, "authenticated");
  assert.match(String(payload.sub), /^[A-Za-z0-9_-]{1,64}$/);
  assert.ok(b.expires_at * 1000 > Date.now() && b.expires_at - Date.now() / 1000 <= 12 * 3600 + 5);
  assert.equal((await handleAuth("register", { ...good, email: "ANN@example.com" })).status, 409);
  const l = await handleAuth("login", { email: "ann@example.com", password: good.password });
  assert.equal(l.status, 200);
  assert.equal((await jwtVerify((l.body as { token: string }).token, new TextEncoder().encode(SECRET))).payload.sub, payload.sub);   // same user id every time
  assert.equal((await handleAuth("login", { email: "ann@example.com", password: "wrong password" })).status, 401);
  assert.equal((await handleAuth("login", { email: "who@example.com", password: "whatever1" })).status, 401);
});

test("responses never contain the password, the hash or the signing secret", async () => {
  const r = JSON.stringify((await handleAuth("login", { email: "ann@example.com", password: good.password })).body);
  assert.ok(!r.includes(good.password) && !r.includes(SECRET) && !/hash|salt/i.test(r));
});

test("refuses to sign anything when the API's .env.local says production", async () => {
  process.env.MYTREND_API_ENV = path.join(dir, "prod.env");
  const r = await handleAuth("login", { email: "ann@example.com", password: good.password });
  assert.equal(r.status, 503);
  assert.ok(!JSON.stringify(r.body).includes(SECRET));
  process.env.MYTREND_API_ENV = path.join(dir, "api.env");
});
