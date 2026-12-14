import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, existsSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listStaged, stageTemplate, type AdminConfig, type Facts } from "../lib/admin_templates";
import { planLabel, publishTemplate, pngSize, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { build } from "../lib/catalog";

const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();

class FakeStore implements PublishStore {
  objects = new Map<string, Buffer>(); puts: string[] = [];
  async get(k: string) { return this.objects.get(k) ?? null; }
  async put(k: string, d: Buffer) { this.puts.push(k); this.objects.set(k, d); }
}
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };

let dir: string; let cfg: AdminConfig;
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mt-pub-")); writeFileSync(path.join(dir, "label.png"), png); cfg = { tokenSha256: sha("t"), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") }; });
afterEach(() => rmSync(dir, { recursive: true, force: true }));
const stage = (id: string, faces: 1 | 2 = 1) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "Cape " + id, description: "d", category: "general", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);

describe("label placement", () => {
  it("matches worker/prep_template.py plan_label", () => {
    expect(planLabel(1080, 1920, 400, 100)).toEqual([670, 1794, 378, 94]);      // w=round(1080*.35/2)*2=378, h=round(378*100/400/2)*2=94, m=32
    expect(pngSize(png)).toEqual([400, 100]);
    expect(() => planLabel(100, 100, 400, 100)).toThrow();
  });
});

describe("publishTemplate", () => {
  it("bakes, uploads the video then the registry last, writes the live files and marks it published", async () => {
    await stage("cape_entry");
    const store = new FakeStore();
    const r = await publishTemplate(cfg, "cape_entry", { store, bake: fakeBake, probe: async () => facts });
    expect(r.uploaded).toBe(true);
    expect(store.puts).toEqual([`templates/${r.file}`, REGISTRY_KEY]);              // registry LAST
    expect(r.file).toBe(`cape_entry-${r.sha256.slice(0, 12)}.mp4`);
    expect(sha(store.objects.get(`templates/${r.file}`)!)).toBe(r.sha256);
    const reg = JSON.parse(readFileSync(path.join(dir, "published", "registry.json"), "utf8"));
    expect(Buffer.from(readFileSync(path.join(dir, "published", "registry.json"))).equals(Buffer.from(JSON.stringify(JSON.parse(store.objects.get(REGISTRY_KEY)!.toString()), null, 2) + "\n"))).toBe(true);
    expect(sha(store.objects.get(REGISTRY_KEY)!)).toBe(r.registry_sha256);
    expect(reg.templates[0]).toMatchObject({ id: "cape_entry", faces: 1, active: true, mask: "box", label_region: [670, 1794, 378, 94], sha256: r.sha256 });
    const cat = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8"));
    expect(cat.templates.cape_entry.title).toBe("Cape cape_entry");
    expect(build(reg, cat).get("cape_entry")).toMatchObject({ faces: 1, duration_s: 5 });     // the API lists it
    expect((await listStaged(cfg))[0].published).toBe(true);
  });
  it("keeps other templates already in the bucket's registry and replaces the same id", async () => {
    await stage("a_one"); await stage("b_two", 2);
    const store = new FakeStore();
    store.objects.set(REGISTRY_KEY, Buffer.from(JSON.stringify({ templates: [{ id: "old_one", file: "old_one-abc.mp4", sha256: "x" }] })));
    await publishTemplate(cfg, "a_one", { store, bake: fakeBake, probe: async () => facts });
    await publishTemplate(cfg, "b_two", { store, bake: fakeBake, probe: async () => facts });
    await publishTemplate(cfg, "a_one", { store, bake: fakeBake, probe: async () => facts });
    const ids = JSON.parse(store.objects.get(REGISTRY_KEY)!.toString()).templates.map((t: { id: string }) => t.id);
    expect(ids).toEqual(["a_one", "b_two", "old_one"]);
    const cat = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8"));
    expect(cat.templates.b_two.slot_labels).toEqual(["Left", "Right"]);
  });
  it("without bucket settings it uploads nothing and writes nothing live", async () => {
    await stage("cape_entry");
    const r = await publishTemplate(cfg, "cape_entry", { store: null, bake: fakeBake, probe: async () => facts });
    expect(r.uploaded).toBe(false);
  });
  it("writes nothing live when the upload fails", async () => {
    await stage("cape_entry");
    const store = new FakeStore(); store.put = async () => { throw new Error("down"); };
    await expect(publishTemplate(cfg, "cape_entry", { store, bake: fakeBake, probe: async () => facts })).rejects.toThrow();
    expect(existsSync(path.join(dir, "published", "registry.json"))).toBe(false);
    expect((await listStaged(cfg))[0].published).toBe(false);
  });
  it("refuses an unknown id, a failed bake and a bake that changed the frame count", async () => {
    await expect(publishTemplate(cfg, "nope", { store: new FakeStore(), bake: fakeBake, probe: async () => facts })).rejects.toMatchObject({ status: 404 });
    await stage("cape_entry");
    await expect(publishTemplate(cfg, "cape_entry", { store: new FakeStore(), bake: async () => { throw new Error("x"); }, probe: async () => facts })).rejects.toMatchObject({ status: 500 });
    await expect(publishTemplate(cfg, "cape_entry", { store: new FakeStore(), bake: fakeBake, probe: async () => ({ ...facts, frames: 100 }) })).rejects.toMatchObject({ status: 500 });
    // up to 10 frames of difference (offset or variable-rate source) are accepted; 11 is refused
    await expect(publishTemplate(cfg, "cape_entry", { store: new FakeStore(), bake: fakeBake, probe: async () => ({ ...facts, frames: facts.frames - 11 }) })).rejects.toMatchObject({ status: 500 });
    const ok = await publishTemplate(cfg, "cape_entry", { store: new FakeStore(), bake: fakeBake, probe: async () => ({ ...facts, frames: facts.frames - 10 }) });
    expect(ok.uploaded).toBe(true);
  });
});

describe("publishTemplate: category and template URL in the catalog", () => {
  it("writes the category and, with a public base URL, the preview_url the API then lists", async () => {
    await stageTemplate(cfg, { video: mp4("dance"), originalName: "c.mp4", title: "Dance one", description: "d", category: "dance", faces: 1, slotLabels: null, id: "dance_one" }, async () => facts);
    const r = await publishTemplate(cfg, "dance_one", { store: null, bake: fakeBake, probe: async () => facts, previewBase: "https://cdn.example.invalid/templates" });
    const reg = JSON.parse(readFileSync(path.join(dir, "published", "registry.json"), "utf8")), cat = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8"));
    expect(cat.templates.dance_one).toMatchObject({ category: "dance", preview_url: `https://cdn.example.invalid/templates/${r.file}` });
    expect(build(reg, cat).get("dance_one")).toMatchObject({ category: "dance", type: "solo", preview_url: `https://cdn.example.invalid/templates/${r.file}` });
  });
  it("keeps an existing preview_url when no base URL is configured", async () => {
    await stageTemplate(cfg, { video: mp4("x"), originalName: "c.mp4", title: "Keep", description: "", category: "general", faces: 1, slotLabels: null, id: "keep_me" }, async () => facts);
    mkdirSync(path.join(dir, "published"), { recursive: true });
    writeFileSync(path.join(dir, "published", "catalog.json"), JSON.stringify({ templates: { keep_me: { title: "Keep", preview_url: "https://p.example.invalid/keep.mp4" } } }));
    await publishTemplate(cfg, "keep_me", { store: null, bake: fakeBake, probe: async () => facts, previewBase: undefined });
    expect(JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8")).templates.keep_me.preview_url).toBe("https://p.example.invalid/keep.mp4");
  });
});
