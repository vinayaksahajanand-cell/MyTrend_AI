import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listStaged, setContact, setSegments, stageTemplate, type AdminConfig, type Facts, type Probe } from "../lib/admin_templates";
import { publishTemplate, REGISTRY_KEY, type Bake, type PublishStore } from "../lib/admin_publish";
import { attachContact, contactFileName, parseContactForm, parseContactRemove, requireNewWorkerForContact, type ContactPack } from "../lib/contact";
import { call, makeEnv, type TestEnv } from "./helpers";
import * as route from "../app/v1/admin/templates/[id]/contact/route";

const TOKEN = "owner-test-token-0123456789abcdef";
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const matte = (frames: number, tag: string, size = "") => mp4(`FRAMES=${frames};${tag};${size}`);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const png = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
class FakeStore implements PublishStore { objects = new Map<string, Buffer>(); puts: string[] = []; async get(k: string) { return this.objects.get(k) ?? null; } async put(k: string, d: Buffer) { this.puts.push(k); this.objects.set(k, d); } }
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };
/** A matte file says how many frames it has in its bytes (FRAMES=n); anything else is the template itself. */
const probe: Probe = async (file) => {
  const m = /FRAMES=(\d+);(?:W(\d+)x(\d+);)?(?:FPS(\d+);)?/.exec(readFileSync(file).toString("latin1"));
  if (!m) return facts;
  return { width: m[2] ? Number(m[2]) : facts.width, height: m[3] ? Number(m[3]) : facts.height, fps: m[4] ? Number(m[4]) : facts.fps, frames: Number(m[1]), duration_s: Number(m[1]) / 30 };
};
const brokenProbe: Probe = async () => { throw new Error("ffprobe failed"); };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-contact-")); writeFileSync(path.join(dir, "label.png"), png);
  cfg = { tokenSha256: sha(TOKEN), dir, ffprobe: "ffprobe", labelPng: path.join(dir, "label.png") };
  env = makeEnv(); process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(TOKEN); process.env.ADMIN_TEMPLATES_DIR = dir;
  delete process.env.ADMIN_WORKER_FACE_SLOT_MODE; delete process.env.ADMIN_WORKER_SEGMENTS; delete process.env.ADMIN_WORKER_CONTACT;
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });
const stage = (id: string, faces: 1 | 2) => stageTemplate(cfg, { video: mp4(id), originalName: "c.mp4", title: "T " + id, description: "d", category: "general", faces, slotLabels: faces === 2 ? ["Left", "Right"] : null, id }, async () => facts);
const HUG = { parts: [
  { start: 0, mask: "occlusion", face_selection: { mode: "reference", reference_frame: 4, distance: 0.4 }, enhancer: { blend: 50 } },
  { start: 100, mask: "region", face_selection: { mode: "position" }, enhancer: { blend: 50 } },
] };
const pack = (part: number, frames: number, photo1: "A" | "B" = "A", tag = "") => ({ part, remove: false as const, photo1, a: matte(frames, "A" + tag), b: matte(frames, "B" + tag) });
const files = () => (existsSync(path.join(dir, "contact", "t_duo")) ? readdirSync(path.join(dir, "contact", "t_duo")) : []);
const reg = (s: FakeStore) => JSON.parse(s.objects.get(REGISTRY_KEY)!.toString()).templates as Array<Record<string, any>>;
const form = (fields: Record<string, string>, fileFields: Record<string, Buffer> = {}) => { const fd = new FormData(); for (const [k, v] of Object.entries(fields)) fd.append(k, v); for (const [k, v] of Object.entries(fileFields)) fd.append(k, new Blob([new Uint8Array(v)]), k + ".mp4"); return fd; };
const GOOD = () => form({ part: "2", photo1: "B" }, { matte_a: matte(50, "A"), matte_b: matte(50, "B") });

describe("contact pack values", () => {
  it("parses the upload form and the remove request", async () => {
    expect(await parseContactForm(GOOD())).toMatchObject({ part: 2, remove: false, photo1: "B" });
    expect(parseContactRemove({ part: 3, remove: true })).toEqual({ part: 3, remove: true });
  });
  it("refuses a bad form: unknown or repeated fields, a missing or non-MP4 matte, a bad part or photo1, two identical files", async () => {
    const ok = { matte_a: matte(50, "A"), matte_b: matte(50, "B") };
    const bad: Array<[string, FormData]> = [
      ["unknown field", form({ part: "2", photo1: "A", extra: "1" }, ok)],
      ["no matte_b", form({ part: "2", photo1: "A" }, { matte_a: ok.matte_a })],
      ["not mp4", form({ part: "2", photo1: "A" }, { matte_a: Buffer.from("not a video at all"), matte_b: ok.matte_b })],
      ["photo1 C", form({ part: "2", photo1: "C" }, ok)],
      ["no photo1", form({ part: "2" }, ok)],
      ["part 0", form({ part: "0", photo1: "A" }, ok)],
      ["part 7", form({ part: "7", photo1: "A" }, ok)],
      ["part x", form({ part: "x", photo1: "A" }, ok)],
      ["identical mattes", form({ part: "2", photo1: "A" }, { matte_a: ok.matte_a, matte_b: ok.matte_a })],
    ];
    for (const [why, fd] of bad) await expect(parseContactForm(fd), why).rejects.toThrow();
    const repeated = form({ part: "2", photo1: "A" }, ok); repeated.append("part", "3");
    await expect(parseContactForm(repeated)).rejects.toThrow();
    const asText = form({ part: "2", photo1: "A", matte_a: "text" }, { matte_b: ok.matte_b });
    await expect(parseContactForm(asText)).rejects.toThrow();
    for (const raw of [null, [], "x", { part: 2 }, { part: 2, remove: false }, { part: 2, remove: true, extra: 1 }, { part: 9, remove: true }]) expect(() => parseContactRemove(raw), JSON.stringify(raw)).toThrow();
  });
  it("the worker only accepts the pack once the owner says it is new enough", () => {
    const p = [{ part: 2 }] as unknown as ContactPack[];
    expect(() => requireNewWorkerForContact(p, {})).toThrow(/needs the new worker/);
    expect(() => requireNewWorkerForContact(p, { ADMIN_WORKER_CONTACT: "0" })).toThrow();
    expect(() => requireNewWorkerForContact(p, { ADMIN_WORKER_CONTACT: "1" })).not.toThrow();
    expect(() => requireNewWorkerForContact(undefined, {})).not.toThrow();
    expect(() => requireNewWorkerForContact([], {})).not.toThrow();
  });
  it("names the matte files so the worker's file-name rule accepts them", () => {
    const n = contactFileName("a_very_long_template_id_0123456789abcdef0", 2, "a", "f".repeat(64));
    expect(n).toMatch(/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.mp4$/);
    expect(n).toBe("a_very_long_template_id_0123456789abcdef0-c2a-ffffffffffff.mp4");
  });
});

describe("saving a pack", () => {
  it("stores both files, shows the pack in the staged list (never the files) and keeps the template's other data", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    const t = await setContact(cfg, "t_duo", pack(2, 50, "B"), probe);
    expect(t.contact).toEqual([{ part: 2, photo1: "B", frames: 50 }]);
    expect((await listStaged(cfg))[0].contact).toEqual([{ part: 2, photo1: "B", frames: 50 }]);
    expect(t.segments).toHaveLength(2);
    expect(files()).toHaveLength(2);
    expect(JSON.stringify(t)).not.toContain("matte_a");
  });
  it("replaces the pack of the same part and deletes the old files", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    await setContact(cfg, "t_duo", pack(2, 50, "A", "1"), probe);
    const before = files();
    await setContact(cfg, "t_duo", pack(2, 50, "B", "2"), probe);
    const after = files();
    expect(after).toHaveLength(2);
    expect(after.some((f) => before.includes(f))).toBe(false);
    expect((await listStaged(cfg))[0].contact).toEqual([{ part: 2, photo1: "B", frames: 50 }]);
  });
  it("removes a pack and its files, and refuses to remove one that is not there", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    await setContact(cfg, "t_duo", pack(2, 50), probe);
    expect((await setContact(cfg, "t_duo", { part: 2, remove: true }, probe)).contact).toBeUndefined();
    expect(files()).toEqual([]);
    await expect(setContact(cfg, "t_duo", { part: 2, remove: true }, probe)).rejects.toThrow(/no contact protection/);
  });
  it("refuses a one-person template, a template without parts, a part that does not exist and an unknown template", async () => {
    await stage("t_solo", 1); await stage("t_duo", 2);
    await expect(setContact(cfg, "t_solo", pack(1, 50), probe)).rejects.toThrow(/two-person/);
    await expect(setContact(cfg, "t_duo", pack(2, 50), probe)).rejects.toThrow(/save the parts first/);
    await setSegments(cfg, "t_duo", HUG);
    await expect(setContact(cfg, "t_duo", pack(3, 50), probe)).rejects.toThrow(/does not exist/);
    await expect(setContact(cfg, "no_such", pack(2, 50), probe)).rejects.toThrow();
    expect(files()).toEqual([]);
  });
  it("refuses a matte of the wrong size or frame rate, too few frames, two different lengths or an unreadable file, and leaves no file behind", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    const wrongSize = { ...pack(2, 50), a: mp4("FRAMES=50;W540x960;A") };
    const wrongFps = { ...pack(2, 50), b: mp4("FRAMES=50;FPS24;B") };
    const tooShort = pack(2, 3);
    const uneven = { ...pack(2, 50), b: matte(49, "B") };
    for (const [why, p] of [["size", wrongSize], ["fps", wrongFps], ["short", tooShort], ["uneven", uneven]] as const) await expect(setContact(cfg, "t_duo", p, probe), why).rejects.toThrow();
    await expect(setContact(cfg, "t_duo", pack(2, 50), brokenProbe)).rejects.toThrow(/could not be read/);
    expect(files()).toEqual([]);
    expect((await listStaged(cfg))[0].contact).toBeUndefined();
  });
  it("a failed replacement keeps the earlier pack and its files", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    await setContact(cfg, "t_duo", pack(2, 50, "A", "1"), probe);
    const before = files();
    await expect(setContact(cfg, "t_duo", { ...pack(2, 50, "B", "2"), b: matte(3, "B2") }, probe)).rejects.toThrow();
    expect(files()).toEqual(before);
    expect((await listStaged(cfg))[0].contact).toEqual([{ part: 2, photo1: "A", frames: 50 }]);
  });
  it("a pack goes with its part: removing the parts, or fewer parts, drops it and its files", async () => {
    await stage("t_duo", 2);
    await setSegments(cfg, "t_duo", { parts: [{ start: 0 }, { start: 50 }, { start: 100 }] });
    await setContact(cfg, "t_duo", pack(2, 50, "A", "x"), probe); await setContact(cfg, "t_duo", pack(3, 50, "B", "y"), probe);
    expect(files()).toHaveLength(4);
    expect((await setSegments(cfg, "t_duo", { parts: [{ start: 0 }, { start: 50 }] })).contact).toEqual([{ part: 2, photo1: "A", frames: 50 }]);
    expect(files()).toHaveLength(2);
    expect((await setSegments(cfg, "t_duo", { parts: [] })).contact).toBeUndefined();
    expect(files()).toEqual([]);
  });
});

describe("POST /v1/admin/templates/<id>/contact", () => {
  const post = (id: string, o: Parameters<typeof call>[3]) => call(route.POST, "POST", `/v1/admin/templates/${id}/contact`, { ...o, params: { id } });
  const multipart = async (fd: FormData) => { const r = new Response(fd); return { body: new Uint8Array(await r.arrayBuffer()), headers: { "content-type": r.headers.get("content-type")! } }; };
  it("needs the owner token, is off without the admin settings and wants multipart or the JSON remove", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    const m = await multipart(GOOD());
    expect((await post("t_duo", { ...m, token: null })).status).toBe(401);
    expect((await post("t_duo", { ...m, token: "wrong" })).status).toBe(401);
    expect((await post("t_duo", { token: TOKEN, body: "x", headers: { "content-type": "text/plain" } })).status).toBe(415);
    delete process.env.ADMIN_TOKEN_SHA256;
    expect((await post("t_duo", { ...m, token: TOKEN })).status).toBe(404);
  });
  // the route reads the real ffprobe, so this one test makes two real tiny clips with ffmpeg (skipped where ffmpeg is not installed)
  const haveFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0 && spawnSync("ffprobe", ["-version"]).status === 0;
  const clip = (name: string, src: string) => { const f = path.join(dir, name); const r = spawnSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", `${src}=size=160x284:rate=25`, "-frames:v", "12", "-pix_fmt", "yuv420p", f]); if (r.status !== 0) throw new Error(String(r.stderr)); return readFileSync(f); };
  it.skipIf(!haveFfmpeg)("saves a pack from a multipart upload and removes it with the JSON request", async () => {
    await stageTemplate(cfg, { video: mp4("t_duo"), originalName: "c.mp4", title: "T", description: "d", category: "general", faces: 2, slotLabels: ["Left", "Right"], id: "t_duo" }, async () => ({ width: 160, height: 284, fps: 25, frames: 150, duration_s: 6 }));
    await setSegments(cfg, "t_duo", HUG);
    const m = await multipart(form({ part: "2", photo1: "B" }, { matte_a: clip("a.mp4", "testsrc"), matte_b: clip("b.mp4", "testsrc2") }));
    const r = await post("t_duo", { ...m, token: TOKEN });
    expect(r.status, JSON.stringify(r.body)).toBe(200); expect(r.body.template.contact).toEqual([{ part: 2, photo1: "B", frames: 12 }]);
    const rm = await post("t_duo", { token: TOKEN, body: JSON.stringify({ part: 2, remove: true }), headers: { "content-type": "application/json" } });
    expect(rm.status).toBe(200); expect(rm.body.template.contact).toBeUndefined();
    expect((await post("t_duo", { token: TOKEN, body: JSON.stringify({ part: 2, remove: true }), headers: { "content-type": "application/json" } })).status).toBe(400);
  });
  it("a file that is not a readable video is answered with 400 (the route uses the real ffprobe)", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    const r = await post("t_duo", { ...(await multipart(GOOD())), token: TOKEN });
    expect(r.status).toBe(400);
    expect(files()).toEqual([]);
  });
  it("answers 400 for a bad form and 404 for an unknown template", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    expect((await post("t_duo", { ...(await multipart(form({ part: "2", photo1: "Z" }, { matte_a: matte(50, "A"), matte_b: matte(50, "B") }))), token: TOKEN })).status).toBe(400);
    expect((await post("no_such", { ...(await multipart(GOOD())), token: TOKEN })).status).toBe(404);
  });
});

describe("Publish writes the contact protection", () => {
  const flags = () => { process.env.ADMIN_WORKER_SEGMENTS = "1"; process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1"; process.env.ADMIN_WORKER_CONTACT = "1"; };
  const ready = async (frames = 50) => { await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG); await setContact(cfg, "t_duo", pack(2, frames, "B"), probe); };
  it("puts `contact` into the right part, uploads both matte files BEFORE the registry and keeps the other part untouched", async () => {
    flags(); await ready();
    const store = new FakeStore();
    await publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe });
    const e = reg(store)[0];
    const a = matte(50, "A"), b = matte(50, "B");
    expect(e.segments[1].contact).toEqual({ photo1: "B", matte_a: { file: contactFileName("t_duo", 2, "a", sha(a)), sha256: sha(a) }, matte_b: { file: contactFileName("t_duo", 2, "b", sha(b)), sha256: sha(b) } });
    expect(e.segments[0].contact).toBeUndefined();
    for (const f of [e.segments[1].contact.matte_a, e.segments[1].contact.matte_b]) {
      expect(sha(store.objects.get(`templates/${f.file}`)!)).toBe(f.sha256);
      expect(store.puts.indexOf(`templates/${f.file}`)).toBeLessThan(store.puts.indexOf(REGISTRY_KEY));
      expect(existsSync(path.join(dir, "published", "templates", f.file))).toBe(true);
    }
    expect(store.puts[store.puts.length - 1]).toBe(REGISTRY_KEY);
  });
  it("publishes without the object store too (local files only)", async () => {
    flags(); await ready();
    await publishTemplate(cfg, "t_duo", { store: null, bake: fakeBake, probe });
    const e = JSON.parse(readFileSync(path.join(dir, "published", "registry.json"), "utf8")).templates[0];
    expect(existsSync(path.join(dir, "published", "templates", e.segments[1].contact.matte_a.file))).toBe(true);
  });
  it("refuses until the owner says the worker is new enough, and writes nothing", async () => {
    process.env.ADMIN_WORKER_SEGMENTS = "1"; process.env.ADMIN_WORKER_FACE_SLOT_MODE = "1";
    await ready();
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe })).rejects.toThrow(/needs the new worker/);
    expect(store.puts).toEqual([]);
    expect(existsSync(path.join(dir, "published", "registry.json"))).toBe(false);
  });
  it("refuses a contact part that uses position + tight reference for photo 2 (the contact passes run on the original clip), and writes nothing", async () => {
    flags(); await stage("t_duo", 2);
    await setSegments(cfg, "t_duo", { parts: [HUG.parts[0], { start: 100, mask: "region", face_selection: { mode: "position_reference", reference_frame: 150, distance: 0.25 }, enhancer: { blend: 50 } }] });
    await setContact(cfg, "t_duo", pack(2, 50, "B"), probe);
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe })).rejects.toThrow(/ORIGINAL clip/);
    expect(store.puts).toEqual([]);
    expect(existsSync(path.join(dir, "published", "registry.json"))).toBe(false);
  });
  it("refuses a pack whose frame count no longer fits its part (parts changed after the upload) and leaves no temporary file behind", async () => {
    flags(); await ready();
    await setSegments(cfg, "t_duo", { parts: [{ ...HUG.parts[0] }, { ...HUG.parts[1], start: 90 }] });              // part 2 is now 60 frames long, the pack holds 50
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe })).rejects.toThrow(/has 50 frames but the part has 60/);
    expect(store.puts).toEqual([]);
    expect(readdirSync(path.join(dir, "published", "templates")).filter((f) => f.startsWith(".bake-"))).toEqual([]);
  });
  it("refuses a matte of another size than the labelled template and a matte that went missing", async () => {
    flags(); await ready();
    const store = new FakeStore();
    await expect(publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe: async (f) => { const r = await probe(f); return /FRAMES/.test(readFileSync(f, "latin1")) ? { ...r, width: 540 } : r; } })).rejects.toThrow(/540x1920/);
    for (const f of files()) rmSync(path.join(dir, "contact", "t_duo", f));
    await expect(publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe })).rejects.toThrow(/missing or changed/);
    expect(store.puts).toEqual([]);
  });
  it("a template without a pack publishes exactly as before (no contact key anywhere)", async () => {
    flags(); await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG);
    const store = new FakeStore();
    await publishTemplate(cfg, "t_duo", { store, bake: fakeBake, probe });
    expect(JSON.stringify(reg(store)[0])).not.toContain("contact");
    expect(store.puts.filter((k) => k.endsWith(".mp4"))).toHaveLength(1);
  });
  it("attachContact itself refuses a template with no parts and a pack for a part that is gone", async () => {
    await stage("t_duo", 2); await setSegments(cfg, "t_duo", HUG); await setContact(cfg, "t_duo", pack(2, 50), probe);
    const st = JSON.parse(readFileSync(path.join(dir, "state.json"), "utf8"));
    const packs = st.custom.t_duo.contact as ContactPack[];
    await expect(attachContact(dir, "t_duo", packs, null, facts, probe)).rejects.toThrow(/no parts/);
    await expect(attachContact(dir, "t_duo", packs, [{ start: 0, end: 150 }], facts, probe)).rejects.toThrow(/only 1 parts/);
  });
});
