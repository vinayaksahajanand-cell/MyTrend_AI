import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { Catalog } from "../lib/catalog";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/catalog/route";

// The owner's list of what is LIVE (published) on this API, optionally only the Private tab. Synthetic registry and catalog in a temp folder.
const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
let dir: string, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-admcat-"));
  const r = path.join(dir, "registry.json"), c = path.join(dir, "catalog.json");
  writeFileSync(r, JSON.stringify({ templates: [entry("t_dance"), entry("rk_rose_gift", { faces: 2 }), entry("rk_duo_sunset_kiss", { faces: 2 })] }));
  writeFileSync(c, JSON.stringify({ templates: { t_dance: { title: "Dance", sort: 1 }, rk_rose_gift: { title: "Rose", sort: 2, slot_labels: ["Left", "Right"] }, rk_duo_sunset_kiss: { title: "Sunset", sort: 3, slot_labels: ["Left", "Right"] } } }));
  env = makeEnv(); env.rt.catalog = new Catalog(r, c);                      // the installed runtime serves THIS synthetic catalog
  process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const get = (qs = "", token: string | null = TOKEN) => call(route.GET, "GET", "/v1/admin/catalog" + qs, { token });

describe("admin: published templates", () => {
  it("is invisible (404) when the admin is off, 401 for a wrong or missing owner token", async () => {
    for (const token of [null, "wrong", "mtk_x"]) expect((await get("", token)).status).toBe(401);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await get()).status).toBe(404);
  });
  it("lists all, only private, or only main; a bad section is 400", async () => {
    expect((await get()).body.templates.map((t: any) => t.id)).toEqual(["t_dance", "rk_rose_gift", "rk_duo_sunset_kiss"]);
    const priv = await get("?section=private");
    expect(priv.status).toBe(200);
    expect(priv.body.templates.map((t: any) => [t.id, t.section, t.private_category])).toEqual([["rk_rose_gift", "private", "romance"], ["rk_duo_sunset_kiss", "private", "kissing"]]);
    expect((await get("?section=main")).body.templates.map((t: any) => t.id)).toEqual(["t_dance"]);
    expect((await get("?section=other")).status).toBe(400);
  });
});
