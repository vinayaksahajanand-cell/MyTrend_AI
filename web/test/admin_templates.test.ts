import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { adminConfigFromEnv, deleteStaged, listStaged, parseNewTemplate, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as listRoute from "../app/v1/admin/templates/route";
import * as itemRoute from "../app/v1/admin/templates/[id]/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const mp4 = (extra = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(extra)]);
const facts = (d = 5): Facts => ({ width: 1080, height: 1920, fps: 30, frames: Math.round(d * 30), duration_s: d });
function fd(f: Record<string, string>, video: Buffer | null = mp4()) {
  const x = new FormData();
  for (const [k, v] of Object.entries(f)) x.append(k, v);
  if (video) x.append("video", new Blob([new Uint8Array(video)]), "clip.mp4");
  return x;
}

let dir: string; let cfg: AdminConfig; let env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-admin-"));
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe" };
  env = makeEnv();
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });

describe("admin config", () => {
  it("is off unless both settings are present and the hash is valid", () => {
    expect(adminConfigFromEnv({})).toBeNull();
    expect(adminConfigFromEnv({ ADMIN_TOKEN_SHA256: sha(TOKEN) })).toBeNull();
    expect(adminConfigFromEnv({ ADMIN_TEMPLATES_DIR: dir })).toBeNull();
    expect(adminConfigFromEnv({ ADMIN_TOKEN_SHA256: "not-a-hash", ADMIN_TEMPLATES_DIR: dir })).toBeNull();
    expect(adminConfigFromEnv({ ADMIN_TOKEN_SHA256: sha(TOKEN), ADMIN_TEMPLATES_DIR: dir })?.dir).toBe(path.resolve(dir));
  });
});

describe("routes", () => {
  it("answer the generic 404 when the admin is not enabled (even with a token)", async () => {
    delete process.env.ADMIN_TOKEN_SHA256; delete process.env.ADMIN_TEMPLATES_DIR;
    for (const r of [await call(listRoute.GET, "GET", "/v1/admin/templates", { token: TOKEN }), await call(itemRoute.DELETE, "DELETE", "/v1/admin/templates/x", { token: TOKEN, params: { id: "x" } })]) {
      expect(r.status).toBe(404); expect(r.body.error.code).toBe("NOT_FOUND");
    }
  });
  it("refuse a missing, wrong, user-style or partner-style token with 401", async () => {
    process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
    for (const token of [null, "wrong", "mtk_" + TOKEN, TOKEN + "x"]) expect((await call(listRoute.GET, "GET", "/v1/admin/templates", { token })).status).toBe(401);
  });
  it("list (empty), reject bad forms, and delete an unknown id", async () => {
    process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
    expect((await call(listRoute.GET, "GET", "/v1/admin/templates", { token: TOKEN })).body).toEqual({ templates: [] });
    expect((await call(listRoute.POST, "POST", "/v1/admin/templates", { token: TOKEN, body: JSON.stringify({}), headers: { "content-type": "application/json" } })).status).toBe(415);
    expect((await call(listRoute.POST, "POST", "/v1/admin/templates", { token: TOKEN, body: fd({ title: "No video", faces: "1" }, null) })).status).toBe(400);
    expect((await call(listRoute.POST, "POST", "/v1/admin/templates", { token: TOKEN, body: fd({ title: "Not mp4", faces: "1" }, Buffer.from("hello world, not a video")) })).status).toBe(400);
    expect((await call(itemRoute.DELETE, "DELETE", "/v1/admin/templates/nope", { token: TOKEN, params: { id: "nope" } })).status).toBe(404);
    expect((await call(itemRoute.GET, "GET", "/v1/admin/templates/Bad..id", { token: TOKEN, params: { id: "Bad..id" } })).status).toBe(404);
  });
});

describe("parseNewTemplate", () => {
  it("accepts any owner-chosen category: free text becomes a safe id, empty or unusable text falls back to general, over-long text is cut", async () => {
    const cat = async (c: string) => (await parseNewTemplate(fd({ title: "T", faces: "1", category: c }))).category;
    expect(await cat("Festival Wishes!")).toBe("festival_wishes");
    expect(await cat("  --Movie   scene--  ")).toBe("movie_scene");
    expect(await cat("Brand 2026")).toBe("brand_2026");
    expect(await cat("!!!")).toBe("general");
    expect(await cat("")).toBe("general");
    expect((await cat("a".repeat(60))).length).toBe(40);
    expect((await parseNewTemplate(fd({ title: "T", faces: "1" }))).category).toBe("general");              // no category field at all
  });
  it("builds the id from the title, adds rk_ for romance_kissing, and keeps solo/duo rules", async () => {
    expect((await parseNewTemplate(fd({ title: "Hero street entry!", faces: "1" }))).id).toBe("hero_street_entry");
    const r = await parseNewTemplate(fd({ title: "Rain walk", faces: "2", category: "Romance Kissing", slot_label_1: "Her", slot_label_2: "Him" }));
    expect(r.id).toBe("rk_rain_walk"); expect(r.category).toBe("romance_kissing"); expect(r.slotLabels).toEqual(["Her", "Him"]);
    expect((await parseNewTemplate(fd({ title: "Pair", faces: "2" }))).slotLabels).toEqual(["Person on the left", "Person on the right"]);
    await expect(parseNewTemplate(fd({ title: "Pair", faces: "2", slot_label_1: "A", slot_label_2: "A" }))).rejects.toThrow();
    await expect(parseNewTemplate(fd({ title: "Solo", faces: "1", slot_label_1: "A" }))).rejects.toThrow();
    await expect(parseNewTemplate(fd({ title: "Solo", faces: "3" }))).rejects.toThrow();
    await expect(parseNewTemplate(fd({ title: "x", faces: "1", id: "BAD ID" }))).rejects.toThrow();
    await expect(parseNewTemplate(fd({ title: "x", faces: "1", extra: "1" }))).rejects.toThrow();
  });
});

describe("stage / list / delete", () => {
  it("stores the video under its SHA-256, writes the dev-admin layout and the staged pair, and never overwrites", async () => {
    const n = await parseNewTemplate(fd({ title: "Cape entry", faces: "1", description: "Wind and cape" }, mp4("a")));
    const t = await stageTemplate(cfg, n, async () => facts(5));
    expect(t).toMatchObject({ id: "cape_entry", faces: 1, validation: "not_run", published: false, duration_s: 5 });
    expect(existsSync(path.join(dir, "uploads", "cape_entry", t.sha256 + ".mp4"))).toBe(true);
    expect(t.sha256).toBe(createHash("sha256").update(mp4("a")).digest("hex"));
    const state = JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8"));
    expect(state.entries.cape_entry.upload.sha256).toBe(t.sha256); expect(state.custom.cape_entry.title).toBe("Cape entry");
    const reg = JSON.parse(readFileSync(path.join(dir, "local_api", "registry.json"), "utf8")).templates;
    expect(reg).toHaveLength(1); expect(reg[0]).toMatchObject({ id: "cape_entry", faces: 1, frames: 150, fps: 30 });
    expect(JSON.parse(readFileSync(path.join(dir, "local_api", "catalog.json"), "utf8")).templates.cape_entry.title).toBe("Cape entry");
    await expect(stageTemplate(cfg, await parseNewTemplate(fd({ title: "Cape entry", faces: "1" }, mp4("b"))), async () => facts())).rejects.toMatchObject({ status: 409 });
    expect((await listStaged(cfg)).map((x) => x.id)).toEqual(["cape_entry"]);
  });
  it("refuses a video over 15 s or one ffprobe cannot read, and leaves nothing behind", async () => {
    await expect(stageTemplate(cfg, await parseNewTemplate(fd({ title: "Long", faces: "1" })), async () => facts(15.5))).rejects.toMatchObject({ status: 400 });
    await expect(stageTemplate(cfg, await parseNewTemplate(fd({ title: "Broken", faces: "1" })), async () => { throw new Error("x"); })).rejects.toMatchObject({ status: 400 });
    expect(await listStaged(cfg)).toEqual([]);
    expect(existsSync(path.join(dir, "uploads", "long"))).toBe(false); expect(existsSync(path.join(dir, "uploads", "broken"))).toBe(false);
    await stageTemplate(cfg, await parseNewTemplate(fd({ title: "Exactly fifteen", faces: "1" })), async () => facts(15));
  });
  it("delete removes the file and the staged entry, and the id can be staged again", async () => {
    const t = await stageTemplate(cfg, await parseNewTemplate(fd({ title: "Gone", faces: "1" })), async () => facts());
    await deleteStaged(cfg, "gone");
    expect(existsSync(path.join(dir, "uploads", "gone"))).toBe(false);
    expect(await listStaged(cfg)).toEqual([]);
    expect(JSON.parse(readFileSync(path.join(dir, "local_api", "registry.json"), "utf8")).templates).toEqual([]);
    await expect(deleteStaged(cfg, "gone")).rejects.toMatchObject({ status: 404 });
    await stageTemplate(cfg, await parseNewTemplate(fd({ title: "Gone", faces: "1" }, mp4("again"))), async () => facts());
    expect((await listStaged(cfg)).map((x) => x.id)).toEqual(["gone"]);
  });
});

