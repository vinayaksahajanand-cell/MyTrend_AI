import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listStaged, setFaceSelection, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { parseFaceSelection, toFaceSlots } from "../lib/face_selection";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/face-selection/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.objects.set(k, d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-face-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir; delete process.env.ADMIN_WORKER_FACE_SLOT_MODE;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "romance_kissing", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);
const put = (id: string, b: unknown, token: string | null = TOKEN) => call(route.POST, "POST", `/v1/admin/templates/${id}/face-selection`, { token, body: JSON.stringify(b), headers: { "content-type": "application/json" }, params: { id } });
const regOf = (store: FakeStore) => JSON.parse(store.objects.get(REGISTRY_KEY)!.toString()).templates as Array<Record<string, unknown>>;

describe("face selection values", () => {
  it("accepts the three modes and refuses anything else", () => {
    expect(parseFaceSelection({ mode: "default" })).toEqual({ mode: "default" });
    expect(parseFaceSelection({ mode: "position" })).toEqual({ mode: "position" });
    expect(parseFaceSelection({ mode: "reference", reference_frame: 94, distance: 0.35 })).toEqual({ mode: "reference", reference_frame: 94, distance: 0.35 });
    expect(parseFaceSelection({ mode: "reference" })).toEqual({ mode: "reference", reference_frame: 0, distance: 0.3 });
    for (const b of [null, [], "x", {}, { mode: "x" }, { mode: "position", distance: 0.3 }, { mode: "reference", distance: 0.33 }, { mode: "reference", distance: 0 }, { mode: "reference", distance: 1.05 },
      { mode: "reference", reference_frame: -1 }, { mode: "reference", reference_frame: 1.5 }, { mode: "reference", reference_frame: 100001 }, { mode: "reference", extra: 1 }]) expect(() => parseFaceSelection(b)).toThrow();
  });
  it("writes the slots the worker's registry parser expects", () => {
    expect(toFaceSlots({ mode: "default" })).toBeNull();
    expect(toFaceSlots({ mode: "position" })).toEqual([{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }]);
    expect(toFaceSlots({ mode: "reference", reference_frame: 94, distance: 0.35 })).toEqual([
      { order: "left-right", position: 0, reference_frame: 94, distance: 0.35 }, { order: "left-right", position: 1, reference_frame: 94, distance: 0.35 }]);
  });
});

describe("POST /v1/admin/templates/<id>/face-selection", () => {
  it("is off without the admin settings, needs the owner token, and 404s an unknown template", async () => {
    await stage("duo_one", 2);
    expect((await put("duo_one", { mode: "position" }, null)).status).toBe(401);
    expect((await put("duo_one", { mode: "position" }, "wrong")).status).toBe(401);
    expect((await put("no_such", { mode: "position" })).status).toBe(404);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await put("duo_one", { mode: "position" })).status).toBe(404);
  });
  it("stores the choice, shows it in the staged list and returns to default", async () => {
    await stage("duo_one", 2);
    expect((await listStaged(cfg))[0].face_selection).toEqual({ mode: "default" });
    const r = await put("duo_one", { mode: "reference", reference_frame: 94, distance: 0.35 });
    expect(r.status).toBe(200); expect(r.body.template.face_selection).toEqual({ mode: "reference", reference_frame: 94, distance: 0.35 });
    expect((await listStaged(cfg))[0].face_selection).toEqual({ mode: "reference", reference_frame: 94, distance: 0.35 });
    expect((await put("duo_one", { mode: "default" })).body.template.face_selection).toEqual({ mode: "default" });
  });
  it("refuses a bad value and a one-person template", async () => {
    await stage("duo_one", 2); await stage("solo_one", 1);
    expect((await put("duo_one", { mode: "reference", distance: 0.33 })).status).toBe(400);
    expect((await put("solo_one", { mode: "position" })).status).toBe(400);
    expect((await listStaged(cfg)).find((t) => t.id === "solo_one")!.face_selection).toBeUndefined();
  });
});

describe("Publish writes the face selection into the registry", () => {
  it("default adds no face_slots; reference adds two reference slots", async () => {
    await stage("duo_def", 2); await stage("duo_ref", 2);
    await setFaceSelection(cfg, "duo_ref", { mode: "reference", reference_frame: 169, distance: 0.25 });
    const store = new FakeStore();
    await publishTemplate(cfg, "duo_def", { store, bake: fakeBake, probe: async () => facts });
    await publishTemplate(cfg, "duo_ref", { store, bake: fakeBake, probe: async () => facts });
    const t = regOf(store);
    expect(t.find((x) => x.id === "duo_def")).not.toHaveProperty("face_slots");
    expect(t.find((x) => x.id === "duo_ref")!.face_slots).toEqual([
      { order: "left-right", position: 0, reference_frame: 169, distance: 0.25 }, { order: "left-right", position: 1, reference_frame: 169, distance: 0.25 }]);
  });
  it("refuses position slots until the owner says the worker is new enough, and then writes them", async () => {
    await stage("duo_pos", 2);
    await setFaceSelection(cfg, "duo_pos", { mode: "position" });
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "duo_pos", { store, bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);                                                  // nothing uploaded, the registry is untouched
    process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1";
    await publishTemplate(cfg, "duo_pos", { store, bake: fakeBake, probe: async () => facts });
    expect(regOf(store)[0].face_slots).toEqual([{ mode: "position", order: "left-right" }, { mode: "position", order: "right-left" }]);
  });
});

describe("position + tight reference for photo 2 (position_reference)", () => {
  it("parses it like a reference selection with a tighter default distance, and refuses bad values", () => {
    expect(parseFaceSelection({ mode: "position_reference" })).toEqual({ mode: "position_reference", reference_frame: 0, distance: 0.25 });
    expect(parseFaceSelection({ mode: "position_reference", reference_frame: 65, distance: 0.2 })).toEqual({ mode: "position_reference", reference_frame: 65, distance: 0.2 });
    expect(parseFaceSelection({ mode: "position_reference", swap: true })).toEqual({ mode: "position_reference", reference_frame: 0, distance: 0.25, swap: true });
    expect(parseFaceSelection({ mode: "reference" })).toEqual({ mode: "reference", reference_frame: 0, distance: 0.3 });        // the plain reference default is unchanged
    for (const b of [{ mode: "position_reference", distance: 0.33 }, { mode: "position_reference", distance: 0 }, { mode: "position_reference", distance: 1.05 }, { mode: "position_reference", reference_frame: -1 },
      { mode: "position_reference", reference_frame: 1.5 }, { mode: "position_reference", extra: 1 }, { mode: "position_reference", swap: "yes" }]) expect(() => parseFaceSelection(b), JSON.stringify(b)).toThrow();
    expect(() => parseFaceSelection({ mode: "position+reference" })).toThrow();
  });
  it("writes photo 1 as a position slot and photo 2 as a reference slot on the second person", () => {
    expect(toFaceSlots({ mode: "position_reference", reference_frame: 65, distance: 0.25 })).toEqual([
      { mode: "position", order: "left-right" }, { order: "left-right", position: 1, reference_frame: 65, distance: 0.25 }]);
    expect(toFaceSlots({ mode: "position_reference", reference_frame: 65, distance: 0.25, swap: true })).toEqual([
      { mode: "position", order: "right-left" }, { order: "left-right", position: 0, reference_frame: 65, distance: 0.25 }]);
  });
  it("is stored by the route and shown in the staged list", async () => {
    await stage("duo_mix", 2);
    const r = await put("duo_mix", { mode: "position_reference", reference_frame: 65, distance: 0.25 });
    expect(r.status).toBe(200); expect(r.body.template.face_selection).toEqual({ mode: "position_reference", reference_frame: 65, distance: 0.25 });
    expect((await listStaged(cfg))[0].face_selection).toEqual({ mode: "position_reference", reference_frame: 65, distance: 0.25 });
    expect((await put("duo_mix", { mode: "position_reference", distance: 0.33 })).status).toBe(400);
    expect((await put("duo_mix", { mode: "default" })).body.template.face_selection).toEqual({ mode: "default" });
  });
  it("Publish refuses it until the owner says the worker is new enough (its first slot is a position slot), then writes both slots", async () => {
    await stage("duo_mix", 2);
    await setFaceSelection(cfg, "duo_mix", { mode: "position_reference", reference_frame: 65, distance: 0.25 });
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "duo_mix", { store, bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 409 });
    expect(store.objects.size).toBe(0);                                                  // nothing uploaded, the registry is untouched
    process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1";
    await publishTemplate(cfg, "duo_mix", { store, bake: fakeBake, probe: async () => facts });
    expect(regOf(store)[0].face_slots).toEqual([{ mode: "position", order: "left-right" }, { order: "left-right", position: 1, reference_frame: 65, distance: 0.25 }]);
  });
});
