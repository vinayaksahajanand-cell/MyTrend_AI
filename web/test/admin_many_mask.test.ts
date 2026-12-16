// The optional "occlusion_many" mask (2026-12-16): FaceFusion's occluder "many" (xseg_1+xseg_2+xseg_3), for hands with motion blur. Never the default; Publish refuses it until the owner says the worker image has it.
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setRenderSettings, setSegments, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { parseRenderSettings } from "../lib/render_settings";
import { parseSegments, requireNewWorkerForManyMask } from "../lib/segments";
import { makeEnv, type TestEnv } from "./helpers";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.objects.set(k, d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-many-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
  delete process.env.ADMIN_WORKER_FACE_SLOT_MODE; delete process.env.ADMIN_WORKER_SEGMENTS; delete process.env.ADMIN_WORKER_MANY_MASK;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "general", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);
const reg = (s: FakeStore) => JSON.parse(s.objects.get(REGISTRY_KEY)!.toString()).templates as Array<Record<string, unknown>>;
const pub = (store: FakeStore, id: string) => publishTemplate(cfg, id, { store, bake: fakeBake, probe: async () => facts });

describe("validation", () => {
  it("occlusion_many is a valid render setting and a valid part mask; other spellings are not", () => {
    expect(parseRenderSettings({ mask: "occlusion_many" }).mask).toBe("occlusion_many");
    for (const m of ["many", "occlusion-many", "Occlusion_many", "xseg", 1, null]) expect(() => parseRenderSettings({ mask: m })).toThrow();
    expect(parseSegments({ parts: [{ start: 0 }, { start: 100, mask: "occlusion_many" }] }, 1)![1].mask).toBe("occlusion_many");
    expect(() => parseSegments({ parts: [{ start: 0 }, { start: 100, mask: "many" }] }, 1)).toThrow();
  });
  it("the default stays box and the existing masks still parse", () => {
    expect(parseRenderSettings({}).mask ?? "box").toBe("box");
    for (const m of ["box", "occlusion", "region"]) expect(parseRenderSettings({ mask: m }).mask).toBe(m);
  });
});

describe("the worker gate", () => {
  it("only a template or part that uses the mask is gated, and only the exact flag value 1 opens it", () => {
    const none = {} as Record<string, string | undefined>;
    expect(() => requireNewWorkerForManyMask(undefined, { mask: "box" }, none)).not.toThrow();
    expect(() => requireNewWorkerForManyMask([{ start: 0, mask: "occlusion", enhancer: null }, { start: 50, mask: "region", enhancer: null }], { mask: "occlusion" }, none)).not.toThrow();
    expect(() => requireNewWorkerForManyMask(undefined, { mask: "occlusion_many" }, none)).toThrow(/needs the new worker/);
    expect(() => requireNewWorkerForManyMask([{ start: 0, mask: "box", enhancer: null }, { start: 50, mask: "occlusion_many", enhancer: null }], undefined, none)).toThrow(/needs the new worker/);
    for (const v of ["0", "true", "yes", ""]) expect(() => requireNewWorkerForManyMask(undefined, { mask: "occlusion_many" }, { ADMIN_WORKER_MANY_MASK: v })).toThrow();
    expect(() => requireNewWorkerForManyMask(undefined, { mask: "occlusion_many" }, { ADMIN_WORKER_MANY_MASK: " 1 " })).not.toThrow();
  });
});

describe("Publish", () => {
  it("refuses a template with the mask until ADMIN_WORKER_MANY_MASK=1, writes nothing, then publishes it", async () => {
    await stage("solo_many", 1);
    await setRenderSettings(cfg, "solo_many", { mask: "occlusion_many" });
    const store = new FakeStore();
    await expect(pub(store, "solo_many")).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);
    process.env.ADMIN_WORKER_SEGMENTS = "1";                                    // the parts flag does not open it
    await expect(pub(store, "solo_many")).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);
    process.env.ADMIN_WORKER_MANY_MASK = "1";
    await pub(store, "solo_many");
    expect(reg(store)[0]).toMatchObject({ id: "solo_many", mask: "occlusion_many" });
  });
  it("a part with the mask needs BOTH the parts flag and the mask flag", async () => {
    await stage("hug", 2);
    await setSegments(cfg, "hug", { parts: [{ start: 0 }, { start: 100, mask: "occlusion_many" }] });
    const store = new FakeStore();
    await expect(pub(store, "hug")).rejects.toMatchObject({ status: 409 });
    process.env.ADMIN_WORKER_MANY_MASK = "1";
    await expect(pub(store, "hug")).rejects.toMatchObject({ status: 409 });     // the parts rule still applies
    expect(store.objects.size).toBe(0);
    process.env.ADMIN_WORKER_SEGMENTS = "1";
    await pub(store, "hug");
    const segs = reg(store)[0].segments as Array<Record<string, unknown>>;
    expect(segs.map((s) => s.mask)).toEqual(["box", "occlusion_many"]);
    expect(reg(store)[0].mask).toBe("box");
  });
  it("a template that does not use it publishes as before, with no flag set", async () => {
    await stage("solo_plain", 1); await stage("solo_occ", 1);
    await setRenderSettings(cfg, "solo_occ", { mask: "occlusion" });
    const store = new FakeStore();
    await pub(store, "solo_plain"); await pub(store, "solo_occ");
    expect(Object.fromEntries(reg(store).map((t) => [t.id, t.mask]))).toEqual({ solo_plain: "box", solo_occ: "occlusion" });
  });
});
