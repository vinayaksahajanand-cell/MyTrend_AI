// The tunnel guard: a request from this PC is untouched; tunnel traffic never reaches the dev admin, needs the access code, and is refused outright when no code is configured.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { COOKIE, decide, isRemote } from "../devtunnel.ts";

const CODE = "c0de".repeat(6);
const local = { host: "localhost:5173" };
const tunnel = (extra: Record<string, string> = {}) => ({ host: "abc.ngrok-free.dev", "x-forwarded-for": "203.0.113.5", ...extra });

describe("tunnel guard", () => {
  it("detects remote traffic by the forwarding header or a non-local Host", () => {
    assert.equal(isRemote(local), false);
    assert.equal(isRemote({ host: "127.0.0.1:5173" }), false);
    assert.equal(isRemote({ host: "localhost:5173", "x-forwarded-for": "1.2.3.4" }), true);
    assert.equal(isRemote({ host: "abc.ngrok-free.dev" }), true);
  });
  it("leaves local requests alone, even to the admin", () => {
    assert.deepEqual(decide(local, "/__dev/admin/state", CODE), { kind: "pass" });
    assert.deepEqual(decide(local, "/", undefined), { kind: "pass" });
  });
  it("never lets tunnel traffic reach the admin or the candidate catalogue, even with a valid cookie", () => {
    for (const p of ["/__dev/admin/state", "/__dev/admin/upload/x", "/__dev/catalogue"]) {
      assert.deepEqual(decide(tunnel({ cookie: `${COOKIE}=${CODE}` }), p, CODE), { kind: "deny", status: 403, message: "Not available through the tunnel." });
    }
  });
  it("needs the access code: no cookie is 401; the right ?access= grants a cookie and redirects without it", () => {
    assert.equal((decide(tunnel(), "/", CODE) as any).status, 401);
    assert.equal((decide(tunnel({ cookie: `${COOKIE}=wrong` }), "/", CODE) as any).status, 401);
    assert.equal((decide(tunnel(), "/?access=wrong", CODE) as any).status, 401);
    assert.deepEqual(decide(tunnel(), `/?access=${CODE}&x=1`, CODE), { kind: "grant", redirectTo: "/?x=1" });
    assert.deepEqual(decide(tunnel({ cookie: `a=b; ${COOKIE}=${CODE}` }), "/v1/templates", CODE), { kind: "pass" });
  });
  it("open mode (the owner chose no code): everything is open except the admin and the catalogue", () => {
    assert.deepEqual(decide(tunnel(), "/", undefined, true), { kind: "pass" });
    assert.deepEqual(decide(tunnel(), "/v1/templates", undefined, true), { kind: "pass" });
    assert.equal((decide(tunnel(), "/__dev/admin/state", undefined, true) as any).status, 403);
    assert.equal((decide(tunnel(), "/__dev/catalogue", undefined, true) as any).status, 403);
    assert.equal((decide(tunnel(), "/", undefined, false) as any).status, 403);                // not opened by accident
  });
  it("fails closed: with no code configured all tunnel traffic is refused", () => {
    assert.equal((decide(tunnel(), "/", undefined) as any).status, 403);
    assert.equal((decide(tunnel({ cookie: `${COOKIE}=` }), "/", "") as any).status, 403);
  });
});
