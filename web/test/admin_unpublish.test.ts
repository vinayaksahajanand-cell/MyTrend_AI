import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, unpublishTemplate, type Bake, type PublishStore } from "../lib/admin_publish";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/catalog/[id]/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); corrupt = false; async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.objects.set(k, this.corrupt ? Buffer.from("x") : d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string, cfg: AdminConfig, env: TestEnv, store: FakeStore; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-unpub-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); store = new FakeStore();
  process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
  delete process.env.S3_ENDPOINT;                                   // the route must not reach a real bucket
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const live = async (...ids: string[]) => { for (const id of ids) { await stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "general", faces: 1, slotLabels: null, id }, async () => facts); await publishTemplate(cfg, id, { store, bake: fakeBake, probe: async () => facts }); } };
const regIds = () => (JSON.parse(store.objects.get(REGISTRY_KEY)!.toString()).templates as { id: string }[]).map((t) => t.id);
const localReg = () => (JSON.parse(readFileSync(path.join(dir, "published", "registry.json"), "utf8")).templates as { id: string }[]).map((t) => t.id);
const localCat = () => Object.keys(JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8")).templates);
const state = () => JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8"));

describe("unpublishTemplate (Remove from live)", () => {
  it("removes only that template from the bucket registry, the local registry, the catalog and the published mark, and deletes no video", async () => {
    await live("aa_one", "bb_two", "cc_three");
    const videosBefore = readdirSync(path.join(dir, "published", "templates")).sort();
    const r = await unpublishTemplate(cfg, "bb_two", { store });
    expect(r).toMatchObject({ id: "bb_two", remaining: 2, uploaded: true });
    expect(regIds()).toEqual(["aa_one", "cc_three"]); expect(localReg()).toEqual(["aa_one", "cc_three"]); expect(localCat().sort()).toEqual(["aa_one", "cc_three"]);
    expect(Object.keys(state().published).sort()).toEqual(["aa_one", "cc_three"]);
    expect(readdirSync(path.join(dir, "published", "templates")).sort()).toEqual(videosBefore);
    expect(r.registry_sha256).toBe(sha(store.objects.get(REGISTRY_KEY)!));
  });
  it("works without a bucket (local registry only) and the staged copy can be published again", async () => {
    await live("aa_one", "bb_two");
    const r = await unpublishTemplate(cfg, "aa_one", { store: null });
    expect(r.uploaded).toBe(false); expect(localReg()).toEqual(["bb_two"]);
    await publishTemplate(cfg, "aa_one", { store: null, bake: fakeBake, probe: async () => facts });
    expect(localReg().sort()).toEqual(["aa_one", "bb_two"]);
  });
  it("answers 404 for an id that is not live, and for a malformed id", async () => {
    await live("aa_one", "bb_two");
    for (const id of ["nope", "../x", "UP"]) await expect(unpublishTemplate(cfg, id, { store })).rejects.toMatchObject({ status: 404 });
    expect(regIds()).toEqual(["aa_one", "bb_two"]);
  });
  it("refuses to remove the last live template", async () => {
    await live("aa_one");
    await expect(unpublishTemplate(cfg, "aa_one", { store })).rejects.toMatchObject({ status: 409 });
    expect(regIds()).toEqual(["aa_one"]); expect(localReg()).toEqual(["aa_one"]); expect(existsSync(path.join(dir, "published", "catalog.json"))).toBe(true); expect(localCat()).toEqual(["aa_one"]);
  });
  it("changes nothing locally when the bucket write cannot be verified", async () => {
    await live("aa_one", "bb_two"); store.corrupt = true;
    await expect(unpublishTemplate(cfg, "aa_one", { store })).rejects.toMatchObject({ status: 502 });
    expect(localReg()).toEqual(["aa_one", "bb_two"]); expect(localCat().sort()).toEqual(["aa_one", "bb_two"]); expect(Object.keys(state().published).sort()).toEqual(["aa_one", "bb_two"]);
  });
});

describe("DELETE /v1/admin/catalog/<id>", () => {
  const del = (id: string, token: string | null = TOKEN) => call(route.DELETE, "DELETE", `/v1/admin/catalog/${id}`, { token, params: { id } });
  it("needs the owner token, is hidden when the admin is off, and removes the template with it", async () => {
    await live("aa_one", "bb_two");
    expect((await del("aa_one", null)).status).toBe(401);
    expect((await del("aa_one", "wrong")).status).toBe(401);
    expect(localReg()).toEqual(["aa_one", "bb_two"]);
    const ok = await del("aa_one");
    expect(ok.status).toBe(200); expect(ok.body.removed).toMatchObject({ id: "aa_one", remaining: 1, uploaded: false });
    expect(localReg()).toEqual(["bb_two"]);
    expect((await del("aa_one")).status).toBe(404);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await del("bb_two")).status).toBe(404);
  });
});
