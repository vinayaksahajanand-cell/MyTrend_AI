import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createPartnerVerifier } from "../lib/partner_keys";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as listRoute from "../app/v1/admin/partners/route";
import * as itemRoute from "../app/v1/admin/partners/[id]/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const J = { "content-type": "application/json" };
let dir: string, file: string, env: TestEnv; const saved = { ...process.env };
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mt-partners-")); file = path.join(dir, "keys.json"); env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir; process.env.PARTNER_KEYS_PATH = file; });
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const post = (b: unknown, token: string | null = TOKEN) => call(listRoute.POST, "POST", "/v1/admin/partners", { token, body: JSON.stringify(b), headers: J });

describe("admin partner keys", () => {
  it("are invisible (404) without PARTNER_KEYS_PATH or admin settings, and 401 for a wrong token", async () => {
    delete process.env.PARTNER_KEYS_PATH;
    expect((await call(listRoute.GET, "GET", "/v1/admin/partners", { token: TOKEN })).status).toBe(404);
    process.env.PARTNER_KEYS_PATH = file; delete process.env.ADMIN_TOKEN_SHA256;
    expect((await call(listRoute.GET, "GET", "/v1/admin/partners", { token: TOKEN })).status).toBe(404);
    process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN);
    for (const token of [null, "wrong", "mtk_x"]) expect((await call(listRoute.GET, "GET", "/v1/admin/partners", { token })).status).toBe(401);
  });
  it("creates a key shown once, stores only its hash, and the real verifier accepts it; revoke stops it", async () => {
    const r = await post({ name: "Acme app", expires: "2999-12-31" });
    expect(r.status).toBe(201);
    const key: string = r.body.key; const m = /^mtk_([a-f0-9]{8})_([a-f0-9]{48})$/.exec(key)!; expect(m).toBeTruthy();
    expect(r.body.partner).toMatchObject({ id: m[1], name: "Acme app", status: "active" });
    const disk = readFileSync(file, "utf8"); expect(disk).not.toContain(m[2]); expect(disk).toContain(sha(m[2]));
    const listed = await call(listRoute.GET, "GET", "/v1/admin/partners", { token: TOKEN });
    expect(JSON.stringify(listed.body)).not.toContain(m[2]); expect(JSON.stringify(listed.body)).not.toContain("hash");
    expect(listed.body.partners).toHaveLength(1);
    const verify = createPartnerVerifier(file);
    expect(verify(key, "user-1").keyId).toBe(m[1]);
    const rv = await call(itemRoute.DELETE, "DELETE", "/v1/admin/partners/" + m[1], { token: TOKEN, params: { id: m[1] } });
    expect(rv.status).toBe(200); expect(rv.body.partner.status).toBe("revoked");
    expect(() => verify(key, "user-1")).toThrow();
  });
  it("keeps keys made by the CLI tool and rejects bad input", async () => {
    writeFileSync(file, JSON.stringify({ keys: [{ id: "ab12cd34", name: "Old", hash: sha("s"), status: "active", created: "2026-01-01T00:00:00Z", expires: null }] }));
    await post({ name: "New" });
    expect((await call(listRoute.GET, "GET", "/v1/admin/partners", { token: TOKEN })).body.partners.map((p: any) => p.name)).toEqual(["Old", "New"]);
    expect((await post({})).status).toBe(400);
    expect((await post({ name: "x", expires: "not a date" })).status).toBe(400);
    expect((await post({ name: "x", expires: "2020-01-01" })).status).toBe(400);
    expect((await call(itemRoute.DELETE, "DELETE", "/v1/admin/partners/ffffffff", { token: TOKEN, params: { id: "ffffffff" } })).status).toBe(404);
    expect((await call(itemRoute.DELETE, "DELETE", "/v1/admin/partners/../x", { token: TOKEN, params: { id: "../x" } })).status).toBe(404);
  });
});
