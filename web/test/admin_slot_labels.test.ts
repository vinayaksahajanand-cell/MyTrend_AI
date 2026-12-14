import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setSlotLabels, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, type Bake } from "../lib/admin_publish";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/slot-labels/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-slots-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv();
  process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
  delete process.env.S3_ENDPOINT;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "romance_kissing", faces, slotLabels: faces === 2 ? ["Person on the left", "Person on the right"] : null, id }, async () => facts);
const publish = (id: string) => publishTemplate(cfg, id, { store: null, bake: fakeBake, probe: async () => facts });
const liveLabels = (id: string) => JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8")).templates[id].slot_labels;
const stateLabels = (id: string) => JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8")).custom[id].slot_labels;

describe("setSlotLabels (who is who, declared by the owner)", () => {
  it("stores the two labels on a staged duo and returns the staged view", async () => {
    await stage("rk_duo", 2);
    const v = await setSlotLabels(cfg, "rk_duo", { slot_labels: ["Woman on the left", "Man on the right"] });
    expect(v.slot_labels).toEqual(["Woman on the left", "Man on the right"]);
    expect(stateLabels("rk_duo")).toEqual(["Woman on the left", "Man on the right"]);
  });
  it("updates the live catalog at once when the template is already published, and touches nothing else there", async () => {
    await stage("rk_duo", 2); await stage("rk_other", 2); await publish("rk_duo"); await publish("rk_other");
    const before = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8")).templates;
    await setSlotLabels(cfg, "rk_duo", { slot_labels: ["Man on the left", "Woman on the right"] });
    expect(liveLabels("rk_duo")).toEqual(["Man on the left", "Woman on the right"]);
    const after = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8")).templates;
    expect(after.rk_other).toEqual(before.rk_other);
    expect({ ...after.rk_duo, slot_labels: undefined }).toEqual({ ...before.rk_duo, slot_labels: undefined });
  });
  it("a staged template that is not live yet writes no catalog", async () => {
    await stage("rk_duo", 2);
    await setSlotLabels(cfg, "rk_duo", { slot_labels: ["Woman on the left", "Man on the right"] });
    expect(() => readFileSync(path.join(dir, "published", "catalog.json"))).toThrow();
  });
  it("rejects a solo template, unknown ids, equal or empty or wrong-shaped labels", async () => {
    await stage("solo_a", 1); await stage("rk_duo", 2);
    await expect(setSlotLabels(cfg, "solo_a", { slot_labels: ["A", "B"] })).rejects.toMatchObject({ status: 400 });
    for (const id of ["nope", "../x", "UP"]) await expect(setSlotLabels(cfg, id, { slot_labels: ["A", "B"] })).rejects.toMatchObject({ status: 404 });
    for (const bad of [["A", "A"], ["A", ""], ["A"], "A", null, ["A", 3], ["  ", "B"]]) expect(() => setSlotLabels(cfg, "rk_duo", { slot_labels: bad })).toThrow();
    expect(stateLabels("rk_duo")).toEqual(["Person on the left", "Person on the right"]);
  });
  it("trims control characters and caps a label at 40 characters", async () => {
    await stage("rk_duo", 2);
    const v = await setSlotLabels(cfg, "rk_duo", { slot_labels: ["Woman\n on the left", "M".repeat(60)] });
    expect(v.slot_labels![0]).toBe("Woman  on the left"); expect(v.slot_labels![1]).toHaveLength(40);
  });
});

describe("POST /v1/admin/templates/<id>/slot-labels", () => {
  const post = (id: string, body: unknown, token: string | null = TOKEN) => call(route.POST, "POST", `/v1/admin/templates/${id}/slot-labels`, { token, params: { id }, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  it("needs the owner token, answers 404 when the admin is off, and saves with it", async () => {
    await stage("rk_duo", 2);
    expect((await post("rk_duo", { slot_labels: ["A", "B"] }, null)).status).toBe(401);
    expect((await post("rk_duo", { slot_labels: ["A", "B"] }, "wrong")).status).toBe(401);
    expect(stateLabels("rk_duo")).toEqual(["Person on the left", "Person on the right"]);
    const ok = await post("rk_duo", { slot_labels: ["Woman on the left", "Man on the right"] });
    expect(ok.status).toBe(200); expect(ok.body.template.slot_labels).toEqual(["Woman on the left", "Man on the right"]);
    expect((await post("rk_duo", { slot_labels: ["A", "A"] })).status).toBe(400);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await post("rk_duo", { slot_labels: ["A", "B"] })).status).toBe(404);
  });
});
