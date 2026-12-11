// Owner admin login: only the first 4 devices may use the token. SYNTHETIC token and device ids in a temp folder.
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { checkAdminDevice, maxDevicesFromEnv } from "../lib/admin_devices";
import { adminConfigFromEnv, requireAdmin, type AdminConfig } from "../lib/admin_templates";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as listRoute from "../app/v1/admin/templates/route";
import * as devRoute from "../app/v1/admin/devices/route";
import * as devItem from "../app/v1/admin/devices/[id]/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const dev = (n: number) => "device-id-number-" + String(n).padStart(4, "0");           // 20 chars, valid
const req = (device?: string, token = TOKEN, name?: string) => new Request("http://x/v1/admin/templates", { headers: { authorization: "Bearer " + token, ...(device ? { "x-mytrend-device": device } : {}), ...(name ? { "x-mytrend-device-name": name } : {}) } });
const status = (fn: () => unknown): number | "ok" => { try { fn(); return "ok"; } catch (e: any) { return e.status; } };

let dir: string; let cfg: AdminConfig; let env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-admdev-"));
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", maxDevices: 4 };
  env = makeEnv();
  process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir; delete process.env.ADMIN_MAX_DEVICES;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });

describe("owner login device limit", () => {
  it("the first 4 devices are registered, the 5th is refused with 403, and the 4 keep working", () => {
    for (let i = 1; i <= 4; i++) expect(status(() => requireAdmin(req(dev(i)), cfg))).toBe("ok");
    expect(status(() => requireAdmin(req(dev(5)), cfg))).toBe(403);
    for (let i = 1; i <= 4; i++) expect(status(() => requireAdmin(req(dev(i)), cfg))).toBe("ok");
  });
  it("a missing or malformed device id is refused (403) when the limit is on, and not registered", () => {
    expect(status(() => requireAdmin(req(undefined), cfg))).toBe(403);
    expect(status(() => requireAdmin(req("short"), cfg))).toBe(403);
    expect(existsSync(path.join(dir, "admin_devices.json"))).toBe(false);
  });
  it("a wrong token never registers a device or fills a slot (401, file untouched)", () => {
    for (let i = 1; i <= 6; i++) expect(status(() => requireAdmin(req(dev(i), "wrong-token-wrong-token"), cfg))).toBe(401);
    expect(existsSync(path.join(dir, "admin_devices.json"))).toBe(false);
    expect(status(() => requireAdmin(req(dev(1)), cfg))).toBe("ok");
  });
  it("stores only a hash of the device id, never the id", () => {
    requireAdmin(req(dev(1), TOKEN, "Windows (PC)"), cfg);
    const text = readFileSync(path.join(dir, "admin_devices.json"), "utf8");
    expect(text).not.toContain(dev(1));
    expect(text).toContain(sha(dev(1)));
    expect(text).toContain("Windows (PC)");
  });
  it("without maxDevices (or 0) the limit is off, exactly as before", () => {
    const off = { ...cfg, maxDevices: 0 };
    expect(status(() => requireAdmin(req(undefined), off))).toBe("ok");
    const unset: AdminConfig = { tokenSha256: cfg.tokenSha256, dir, ffprobe: "ffprobe" };
    expect(status(() => requireAdmin(req(undefined), unset))).toBe("ok");
  });
  it("a damaged device file fails closed instead of opening every slot", () => {
    writeFileSync(path.join(dir, "admin_devices.json"), "{not json");
    expect(status(() => checkAdminDevice(req(dev(1)), dir, 4))).toBe(503);
  });
  it("ADMIN_MAX_DEVICES: unset = 4, a number sets it, 0 turns it off, junk falls back to 4", () => {
    expect([maxDevicesFromEnv({}), maxDevicesFromEnv({ ADMIN_MAX_DEVICES: "2" }), maxDevicesFromEnv({ ADMIN_MAX_DEVICES: "0" }), maxDevicesFromEnv({ ADMIN_MAX_DEVICES: "abc" }), maxDevicesFromEnv({ ADMIN_MAX_DEVICES: "-1" })]).toEqual([4, 2, 0, 4, 4]);
    expect(adminConfigFromEnv({ ADMIN_TOKEN_SHA256: sha(TOKEN), ADMIN_TEMPLATES_DIR: dir })?.maxDevices).toBe(4);
  });
});

describe("device routes", () => {
  const withDev = (device: string, init: { body?: BodyInit | null; params?: Record<string, string> } = {}) => ({ token: TOKEN, headers: { "x-mytrend-device": device } as Record<string, string>, ...init });
  it("a 5th device gets 403 on a real admin route; list shows 4 with 'current'; removing one frees a slot", async () => {
    for (let i = 1; i <= 4; i++) expect((await call(listRoute.GET, "GET", "/v1/admin/templates", withDev(dev(i)))).status).toBe(200);
    const blocked = await call(listRoute.GET, "GET", "/v1/admin/templates", withDev(dev(5)));
    expect([blocked.status, blocked.body.error.code]).toEqual([403, "UNAUTHENTICATED"]);
    expect(blocked.body.error.message).toMatch(/4 devices/);
    const l = await call(devRoute.GET, "GET", "/v1/admin/devices", withDev(dev(1)));
    expect([l.status, l.body.max_devices, l.body.devices.length, l.body.devices.filter((d: any) => d.current).length]).toEqual([200, 4, 4, 1]);
    expect(JSON.stringify(l.body)).not.toContain(dev(1));
    const other = l.body.devices.find((d: any) => !d.current).id;
    const self = l.body.devices.find((d: any) => d.current).id;
    const mine = await call(devItem.DELETE, "DELETE", "/v1/admin/devices/" + self, { ...withDev(dev(1)), params: { id: self } });
    expect(mine.status).toBe(400);
    const del = await call(devItem.DELETE, "DELETE", "/v1/admin/devices/" + other, { ...withDev(dev(1)), params: { id: other } });
    expect(del.status).toBe(200);
    expect((await call(listRoute.GET, "GET", "/v1/admin/templates", withDev(dev(5)))).status).toBe(200);
    const gone = await call(devItem.DELETE, "DELETE", "/v1/admin/devices/" + other, { ...withDev(dev(1)), params: { id: other } });
    expect(gone.status).toBe(404);
  });
  it("device routes need the owner token too", async () => {
    expect((await call(devRoute.GET, "GET", "/v1/admin/devices", { token: "nope-nope-nope-nope", headers: { "x-mytrend-device": dev(1) } })).status).toBe(401);
  });
});
