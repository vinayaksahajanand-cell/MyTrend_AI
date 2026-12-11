import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listStaged, setRenderSettings, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { parseRenderSettings, toRegistryFields } from "../lib/render_settings";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/render-settings/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.objects.set(k, d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-rs-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir; delete process.env.ADMIN_WORKER_FACE_SLOT_MODE;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "general", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);
const post = (id: string, b: unknown, token: string | null = TOKEN) => call(route.POST, "POST", `/v1/admin/templates/${id}/render-settings`, { token, body: JSON.stringify(b), headers: { "content-type": "application/json" }, params: { id } });
const reg = (s: FakeStore) => JSON.parse(s.objects.get(REGISTRY_KEY)!.toString()).templates as Array<Record<string, unknown>>;

describe("render settings values", () => {
  it("accepts valid values and refuses the rest (same limits as the worker's registry parser)", () => {
    expect(parseRenderSettings({})).toEqual({ mask: "box" });
    expect(parseRenderSettings({ mask: "occlusion", mask_blur: 0.5, mask_padding: [0, 10, 5, 10], detector_score: 0.3, enhancer: { blend: 70 } }))
      .toEqual({ mask: "occlusion", mask_blur: 0.5, mask_padding: [0, 10, 5, 10], detector_score: 0.3, enhancer: { model: "gfpgan_1.4", blend: 70 } });
    for (const b of [null, [], "x", { mask: "xseg" }, { mask_blur: 0.33 }, { mask_blur: 1.5 }, { mask_padding: [1, 2, 3] }, { mask_padding: [0, 0, 0, 101] }, { mask_padding: [0, 0, 0, 1.5] },
      { detector_score: 0.05 }, { detector_score: 0.95 }, { detector_score: 0.33 }, { enhancer: { blend: 0 } }, { enhancer: { blend: 101 } }, { enhancer: { model: "codeformer" } }, { enhancer: { extra: 1 } }, { extra: 1 }]) expect(() => parseRenderSettings(b)).toThrow();
  });
  it("writes only what differs from the default, and always the mask", () => {
    expect(toRegistryFields(undefined)).toEqual({ mask: "box" });
    expect(toRegistryFields({ mask: "occlusion", mask_padding: [1, 2, 3, 4], enhancer: { model: "gfpgan_1.4", blend: 60 } })).toEqual({ mask: "occlusion", mask_padding: [1, 2, 3, 4], enhancer: { model: "gfpgan_1.4", blend: 60 } });
  });
});

describe("POST /v1/admin/templates/<id>/render-settings", () => {
  it("needs the owner token, is off without the admin settings, and 404s an unknown template", async () => {
    await stage("t_one", 1);
    expect((await post("t_one", { mask: "occlusion" }, null)).status).toBe(401);
    expect((await post("t_one", { mask: "occlusion" }, "wrong")).status).toBe(401);
    expect((await post("no_such", { mask: "occlusion" })).status).toBe(404);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await post("t_one", { mask: "occlusion" })).status).toBe(404);
  });
  it("stores the settings, shows them in the staged list, and a plain default clears them", async () => {
    await stage("t_one", 1);
    expect((await listStaged(cfg))[0].render_settings).toEqual({ mask: "box" });
    const r = await post("t_one", { mask: "occlusion", mask_blur: 0.5 });
    expect(r.status).toBe(200); expect(r.body.template.render_settings).toEqual({ mask: "occlusion", mask_blur: 0.5 });
    expect((await post("t_one", { mask: "box" })).body.template.render_settings).toEqual({ mask: "box" });
    expect((await post("t_one", { mask: "xseg" })).status).toBe(400);
  });
});

describe("Publish writes the render settings", () => {
  it("default keeps mask box and no tuning keys; chosen settings land in the registry entry", async () => {
    await stage("solo_def", 1); await stage("solo_occ", 1);
    await setRenderSettings(cfg, "solo_occ", { mask: "occlusion", mask_blur: 0.2, mask_padding: [0, 5, 0, 5], detector_score: 0.3, enhancer: { blend: 60 } });
    const store = new FakeStore();
    await publishTemplate(cfg, "solo_def", { store, bake: fakeBake, probe: async () => facts });
    await publishTemplate(cfg, "solo_occ", { store, bake: fakeBake, probe: async () => facts });
    const t = reg(store);
    const d = t.find((x) => x.id === "solo_def")!; expect(d.mask).toBe("box");
    for (const k of ["mask_blur", "mask_padding", "detector_score", "enhancer"]) expect(d).not.toHaveProperty(k);
    expect(t.find((x) => x.id === "solo_occ")).toMatchObject({ mask: "occlusion", mask_blur: 0.2, mask_padding: [0, 5, 0, 5], detector_score: 0.3, enhancer: { model: "gfpgan_1.4", blend: 60 } });
  });
  it("refuses an enhancer on a two-person template until the owner says the worker is new enough", async () => {
    await stage("duo_enh", 2);
    await setRenderSettings(cfg, "duo_enh", { enhancer: { blend: 70 } });
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "duo_enh", { store, bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);
    process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1";
    await publishTemplate(cfg, "duo_enh", { store, bake: fakeBake, probe: async () => facts });
    expect(reg(store)[0].enhancer).toEqual({ model: "gfpgan_1.4", blend: 70 });
  });
});
