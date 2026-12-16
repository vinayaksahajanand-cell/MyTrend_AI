import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listStaged, setFaceSelection, setRenderSettings, setSegments, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { parseSegments, requireNewWorkerForSegments, toRegistrySegments } from "../lib/segments";
import { parseFaceSelection, toFaceSlots } from "../lib/face_selection";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/segments/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.objects.set(k, d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-seg-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
  delete process.env.ADMIN_WORKER_FACE_SLOT_MODE; delete process.env.ADMIN_WORKER_SEGMENTS;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "general", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);
const post = (id: string, b: unknown, token: string | null = TOKEN) => call(route.POST, "POST", `/v1/admin/templates/${id}/segments`, { token, body: JSON.stringify(b), headers: { "content-type": "application/json" }, params: { id } });
const reg = (s: FakeStore) => JSON.parse(s.objects.get(REGISTRY_KEY)!.toString()).templates as Array<Record<string, unknown>>;
const HUG = { parts: [
  { start: 0, mask: "occlusion", face_selection: { mode: "reference", reference_frame: 4, distance: 0.4 }, enhancer: { blend: 50 } },
  { start: 100, mask: "region", face_selection: { mode: "position" }, enhancer: { blend: 50 } },
] };

describe("parts values", () => {
  it("accepts valid parts, fills in the defaults and removes the parts for an empty list", () => {
    expect(parseSegments({ parts: [{ start: 0 }, { start: 30 }] }, 1)).toEqual([{ start: 0, mask: "box", enhancer: null }, { start: 30, mask: "box", enhancer: null }]);
    expect(parseSegments({ parts: [{ start: 0 }, { start: 30 }] }, 2)).toEqual([{ start: 0, mask: "box", face_selection: { mode: "default" }, enhancer: null }, { start: 30, mask: "box", face_selection: { mode: "default" }, enhancer: null }]);
    expect(parseSegments(HUG, 2)![1]).toEqual({ start: 100, mask: "region", face_selection: { mode: "position" }, enhancer: { model: "gfpgan_1.4", blend: 50 } });
    expect(parseSegments({ parts: [] }, 2)).toBeNull();
    expect(parseSegments({ parts: null }, 2)).toBeNull();
  });
  it("refuses the rest (same limits as the worker's registry parser)", () => {
    const two = (b: unknown) => ({ parts: [{ start: 0 }, b] });
    for (const raw of [null, [], "x", { parts: "x" }, { parts: [{ start: 0 }] }, { extra: 1 }, { parts: Array.from({ length: 7 }, (_, i) => ({ start: i * 10 })) },
      { parts: [{ start: 1 }, { start: 30 }] }, two({ start: 0 }), two({ start: 3 }), two({ start: 30.5 }), two({ start: -1 }), two({ start: 30, mask: "xseg" }), two({ start: 30, extra: 1 }),
      two({ start: 30, enhancer: { blend: 0 } }), two({ start: 30, enhancer: { blend: 101 } }), two({ start: 30, enhancer: { model: "codeformer" } }), two({ start: 30, enhancer: { extra: 1 } }),
      two({ start: 30, face_selection: { mode: "nope" } }), { parts: [{ start: 0 }, { start: 30 }, { start: 30 }] }, { parts: [{ start: 0 }, "x"] }]) {
      expect(() => parseSegments(raw, 2), JSON.stringify(raw)).toThrow();
    }
    expect(() => parseSegments({ parts: [{ start: 0 }, { start: 30, face_selection: { mode: "position" } }] }, 1)).toThrow();      // a one-person template has no face selection
  });
  it("turns the parts into the registry's segments: each part ends where the next one starts, the last at the video's last frame, and a default duo selection becomes explicit slots", () => {
    const seg = toRegistrySegments(parseSegments({ parts: [{ start: 0, mask: "occlusion" }, { start: 100, mask: "region", face_selection: { mode: "position" } }] }, 2)!, 150, 2);
    expect(seg).toEqual([
      { start: 0, end: 100, mask: "occlusion", face_slots: [{ order: "left-right", position: 0 }, { order: "left-right", position: 1 }], enhancer: null },
      { start: 100, end: 150, mask: "region", face_slots: [{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }], enhancer: null },
    ]);
    expect(toRegistrySegments(parseSegments({ parts: [{ start: 0 }, { start: 20, mask: "occlusion" }] }, 1)!, 60, 1)[1]).toEqual({ start: 20, end: 60, mask: "occlusion", enhancer: null });
  });
  it("refuses at Publish time a last part that would be shorter than 6 frames of the real video", () => {
    expect(() => toRegistrySegments(parseSegments({ parts: [{ start: 0 }, { start: 146 }] }, 1)!, 150, 1)).toThrow(expect.objectContaining({ status: 400, messageOverride: expect.stringContaining("part 2 would be 4 frames") }));
  });
});

describe("swap (which photo goes on which person)", () => {
  it("parses swap on position and reference, refuses it elsewhere, and a plain selection stays exactly as before", () => {
    expect(parseFaceSelection({ mode: "position" })).toEqual({ mode: "position" });
    expect(parseFaceSelection({ mode: "position", swap: true })).toEqual({ mode: "position", swap: true });
    expect(parseFaceSelection({ mode: "position", swap: false })).toEqual({ mode: "position" });
    expect(parseFaceSelection({ mode: "reference", reference_frame: 4, distance: 0.4, swap: true })).toEqual({ mode: "reference", reference_frame: 4, distance: 0.4, swap: true });
    for (const raw of [{ mode: "default", swap: true }, { mode: "position", swap: "yes" }, { mode: "position", extra: 1 }, { mode: "reference", swap: 1 }]) expect(() => parseFaceSelection(raw), JSON.stringify(raw)).toThrow();
  });
  it("a swap puts photo 1 on the rightmost face (position) or on reference position 1 (reference)", () => {
    expect(toFaceSlots({ mode: "position", swap: true })).toEqual([{ mode: "position", order: "right-left" }, { mode: "position", order: "left-right" }]);
    expect(toFaceSlots({ mode: "position" })).toEqual([{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }]);
    expect(toFaceSlots({ mode: "reference", reference_frame: 4, distance: 0.4, swap: true })!.map((x) => x.position)).toEqual([1, 0]);
    expect(toFaceSlots({ mode: "reference", reference_frame: 4, distance: 0.4 })!.map((x) => x.position)).toEqual([0, 1]);
  });
  it("a HUG-like template keeps ONE photo on the same person in both parts: part 1 swapped, part 2 not", () => {
    const seg = toRegistrySegments(parseSegments({ parts: [
      { start: 0, mask: "occlusion", face_selection: { mode: "reference", reference_frame: 4, distance: 0.4, swap: true } },
      { start: 140, mask: "region", face_selection: { mode: "position" } }] }, 2)!, 243, 2);
    expect((seg[0].face_slots as Array<Record<string, unknown>>).map((x) => x.position)).toEqual([1, 0]);
    expect(seg[1].face_slots).toEqual([{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }]);
  });
});

describe("position_reference inside a part", () => {
  const parts = () => parseSegments({ parts: [{ start: 0, mask: "occlusion" }, { start: 140, mask: "occlusion", face_selection: { mode: "position_reference", reference_frame: 150, distance: 0.25 } }] }, 2)!;
  it("is parsed and written as a position slot plus a reference slot with the part's own reference frame", () => {
    expect(parts()[1].face_selection).toEqual({ mode: "position_reference", reference_frame: 150, distance: 0.25 });
    const seg = toRegistrySegments(parts(), 243, 2);
    expect(seg[1].face_slots).toEqual([{ mode: "position", order: "left-right" }, { order: "left-right", position: 1, reference_frame: 150, distance: 0.25 }]);
  });
  it("needs the new worker for position slots like a plain position part does", () => {
    expect(() => requireNewWorkerForSegments(parts(), undefined, 2, { ADMIN_WORKER_SEGMENTS: "1" })).toThrow();
    expect(() => requireNewWorkerForSegments(parts(), undefined, 2, { ADMIN_WORKER_SEGMENTS: "1", ADMIN_WORKER_FACE_SLOT_MODE: "1" })).not.toThrow();
  });
});

describe("POST /v1/admin/templates/<id>/segments", () => {
  it("needs the owner token, is off without the admin settings, and 404s an unknown template", async () => {
    await stage("t_duo", 2);
    expect((await post("t_duo", HUG, null)).status).toBe(401);
    expect((await post("t_duo", HUG, "wrong")).status).toBe(401);
    expect((await post("no_such", HUG)).status).toBe(404);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await post("t_duo", HUG)).status).toBe(404);
  });
  it("stores the parts, shows them in the staged list and an empty list clears them", async () => {
    await stage("t_duo", 2);
    expect((await listStaged(cfg))[0].segments).toBeUndefined();
    const r = await post("t_duo", HUG);
    expect(r.status).toBe(200); expect(r.body.template.segments).toHaveLength(2);
    expect((await listStaged(cfg))[0].segments![1]).toMatchObject({ start: 100, mask: "region" });
    expect((await post("t_duo", { parts: [] })).body.template.segments).toBeUndefined();
    expect((await listStaged(cfg))[0].segments).toBeUndefined();
  });
  it("refuses invalid parts, a last part past the end of the video and a face selection on a one-person template", async () => {
    await stage("t_duo", 2); await stage("t_solo", 1);
    expect((await post("t_duo", { parts: [{ start: 0 }, { start: 3 }] })).status).toBe(400);
    expect((await post("t_duo", { parts: [{ start: 0 }, { start: 150 }] })).status).toBe(400);               // the video has 150 frames
    expect((await post("t_solo", HUG)).status).toBe(400);
    expect((await listStaged(cfg)).every((t) => t.segments === undefined)).toBe(true);
  });
  it("the region mask is accepted as a render setting", async () => {
    await stage("t_solo", 1);
    expect((await setRenderSettings(cfg, "t_solo", { mask: "region" })).render_settings.mask).toBe("region");
  });
});

describe("Publish writes the parts", () => {
  it("a two-part HUG-like duo template lands in the registry with explicit per-part slots, masks and enhancers", async () => {
    process.env.ADMIN_WORKER_SEGMENTS = "1"; process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1";
    await stage("hug", 2);
    await setSegments(cfg, "hug", HUG);
    const store = new FakeStore();
    await publishTemplate(cfg, "hug", { store, bake: fakeBake, probe: async () => facts });
    const e = reg(store)[0];
    expect(e.segments).toEqual([
      { start: 0, end: 100, mask: "occlusion", face_slots: [{ order: "left-right", position: 0, reference_frame: 4, distance: 0.4 }, { order: "left-right", position: 1, reference_frame: 4, distance: 0.4 }], enhancer: { model: "gfpgan_1.4", blend: 50 } },
      { start: 100, end: 150, mask: "region", face_slots: [{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }], enhancer: { model: "gfpgan_1.4", blend: 50 } },
    ]);
    expect(e.mask).toBe("box");                                                                                // the entry's own settings are unchanged; the parts carry theirs
  });
  it("the parts end at the LABELLED copy's frame count, not the source's", async () => {
    process.env.ADMIN_WORKER_SEGMENTS = "1";
    await stage("solo_seg", 1);
    await setSegments(cfg, "solo_seg", { parts: [{ start: 0 }, { start: 100, mask: "occlusion" }] });
    const store = new FakeStore();
    await publishTemplate(cfg, "solo_seg", { store, bake: fakeBake, probe: async () => ({ ...facts, frames: 153 }) });
    const seg = reg(store)[0].segments as Array<Record<string, unknown>>;
    expect(seg.map((s) => [s.start, s.end])).toEqual([[0, 100], [100, 153]]);
    expect(seg[0]).not.toHaveProperty("face_slots");
  });
  it("refuses parts and the region mask until the owner says the worker is new enough, and writes nothing", async () => {
    await stage("hug", 2); await stage("solo_region", 1);
    await setSegments(cfg, "hug", { parts: [{ start: 0 }, { start: 100, mask: "occlusion" }] });
    await setRenderSettings(cfg, "solo_region", { mask: "region" });
    const store = new FakeStore();
    for (const id of ["hug", "solo_region"]) await expect(publishTemplate(cfg, id, { store, bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);
    process.env.ADMIN_WORKER_SEGMENTS = "1";
    await publishTemplate(cfg, "solo_region", { store, bake: fakeBake, probe: async () => facts });
    expect(reg(store)[0]).toMatchObject({ id: "solo_region", mask: "region" });
    await publishTemplate(cfg, "hug", { store, bake: fakeBake, probe: async () => facts });
    expect(reg(store).find((t) => t.id === "hug")!.segments).toHaveLength(2);
  });
  it("position or an enhancer inside a part also needs the face-slot flag", async () => {
    process.env.ADMIN_WORKER_SEGMENTS = "1";
    await stage("hug", 2);
    await setSegments(cfg, "hug", HUG);
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "hug", { store, bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);
  });
  it("a last part that is too short for the real video is refused and leaves no temporary file behind", async () => {
    process.env.ADMIN_WORKER_SEGMENTS = "1";
    await stage("solo_seg", 1);
    await setSegments(cfg, "solo_seg", { parts: [{ start: 0 }, { start: 140 }] });
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "solo_seg", { store, bake: fakeBake, probe: async () => ({ ...facts, frames: 143 }) })).rejects.toMatchObject({ status: 400 });
    expect(store.objects.size).toBe(0);
    const tpl = path.join(dir, "published", "templates");
    expect(existsSync(tpl) ? readdirSync(tpl) : []).toEqual([]);
  });
  it("a template without parts publishes exactly as before (no segments key)", async () => {
    await stage("plain", 2); await setFaceSelection(cfg, "plain", { mode: "reference", reference_frame: 4, distance: 0.4 });
    const store = new FakeStore();
    await publishTemplate(cfg, "plain", { store, bake: fakeBake, probe: async () => facts });
    expect(reg(store)[0]).not.toHaveProperty("segments");
  });
});
