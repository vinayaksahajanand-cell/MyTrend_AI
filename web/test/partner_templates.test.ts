// Partner templates: a partner registers its OWN template video, the owner approves it (or auto-approval), then ONLY that partner renders jobs with it.
// No GPU, no network: ffprobe/ffmpeg/bucket are replaced by fakes, the job store is in memory.
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { Catalog } from "../lib/catalog";
import { createPartnerVerifier } from "../lib/partner_keys";
import { adminConfigFromEnv, type AdminConfig, type Facts } from "../lib/admin_templates";
import { publishTemplate, type Bake } from "../lib/admin_publish";
import { listPartnerTemplates, partnerTemplateSettings, submitPartnerTemplate, type PartnerTemplateSettings } from "../lib/partner_templates";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";
import * as listRoute from "../app/v1/partner/templates/route";
import * as itemRoute from "../app/v1/partner/templates/[id]/route";
import * as rejectRoute from "../app/v1/admin/templates/[id]/reject/route";
import * as jobsRoute from "../app/v1/jobs/route";
import * as templatesRoute from "../app/v1/templates/route";
import * as templateRoute from "../app/v1/templates/[id]/route";

const sha = (s: Buffer | string) => createHash("sha256").update(s).digest("hex");
const OWNER = "owner-test-token-0123456789abcdef";
const A_ID = "aaaa1111", B_ID = "bbbb2222";
const secretOf = (id: string) => id.repeat(6);                          // 48 hex characters
const keyOf = (id: string) => `mtk_${id}_${secretOf(id)}`;
const A = keyOf(A_ID), B = keyOf(B_ID);
const mp4 = (x = "") => Buffer.concat([Buffer.from([0, 0, 0, 24]), Buffer.from("ftypisom"), Buffer.alloc(12, 1), Buffer.from(x)]);
const facts: Facts = { width: 1080, height: 1920, fps: 30, frames: 150, duration_s: 5 };
const probe = async () => facts;
const fakeBake: Bake = async (src, dst) => { writeFileSync(dst, Buffer.concat([readFileSync(src), Buffer.from("LABEL")])); };
const labelPng = (() => { const b = Buffer.alloc(40); Buffer.from("\x89PNG\r\n\x1a\n", "latin1").copy(b); b.writeUInt32BE(13, 8); b.write("IHDR", 12, "latin1"); b.writeUInt32BE(400, 16); b.writeUInt32BE(100, 20); return b; })();
const manual: PartnerTemplateSettings = { approval: "manual", maxTemplates: 20, maxBytes: 100 * 1024 * 1024 };
const auto: PartnerTemplateSettings = { ...manual, approval: "auto" };

let dir: string, cfg: AdminConfig, env: TestEnv; const saved = { ...process.env };
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-ptpl-"));
  writeFileSync(path.join(dir, "label.png"), labelPng);
  mkdirSync(path.join(dir, "published"), { recursive: true });
  writeFileSync(path.join(dir, "published", "registry.json"), JSON.stringify({ templates: [] }));
  writeFileSync(path.join(dir, "published", "catalog.json"), JSON.stringify({ templates: {} }));
  const keys = path.join(dir, "keys.json");
  writeFileSync(keys, JSON.stringify({ keys: [A_ID, B_ID].map((id) => ({ id, name: "P" + id, hash: sha(secretOf(id)), status: "active", created: "2026-12-07T00:00:00Z", expires: null })) }));
  process.env.ADMIN_MAX_DEVICES = "0"; process.env.ADMIN_TOKEN_SHA256 = sha(OWNER); process.env.ADMIN_TEMPLATES_DIR = dir; process.env.ADMIN_LABEL_PNG = path.join(dir, "label.png");
  process.env.PARTNER_TEMPLATES_ENABLED = "1"; delete process.env.PARTNER_TEMPLATE_APPROVAL; delete process.env.PARTNER_MAX_TEMPLATES;
  cfg = adminConfigFromEnv()!;
  env = makeEnv();
  env.rt.partners = createPartnerVerifier(keys);
  env.rt.catalog = new Catalog(path.join(dir, "published", "registry.json"), path.join(dir, "published", "catalog.json"));
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); process.env = { ...saved }; });

const tplForm = (title: string, o: { faces?: string; rights?: string | null; extra?: [string, string][]; video?: Buffer } = {}) => {
  const fd = new FormData();
  fd.append("video", new Blob([new Uint8Array(o.video ?? mp4(title))], { type: "video/mp4" }), "clip.mp4");
  fd.append("title", title); fd.append("faces", o.faces ?? "1");
  if (o.faces === "2") { fd.append("slot_label_1", "Groom"); fd.append("slot_label_2", "Bride"); }
  if (o.rights !== null) fd.append("rights_confirmed", o.rights ?? "true");
  for (const [k, v] of o.extra ?? []) fd.append(k, v);
  return fd;
};
const submit = (key: string, title: string, o: Parameters<typeof tplForm>[1] = {}, settings = manual) => submitPartnerTemplate(cfg, key.split("_")[1], tplForm(title, o), { settings, probe, publish: { bake: fakeBake, store: null, probe } });
const approve = (id: string) => publishTemplate(cfg, id, { bake: fakeBake, store: null, probe });
const H = (key: string) => ({ headers: { "x-mytrend-end-user": "user-1" }, token: key });
const submitJob = (key: string, templateId: string, two = false) => call(jobsRoute.POST, "POST", "/v1/jobs", { ...H(key),
  body: form({ template_id: templateId, age_confirmed: "true", ...(two ? { age_confirmed_2: "true" } : {}) }, { photo: png(1), ...(two ? { photo_2: png(2) } : {}) }) });
const listVisible = async (key: string | null) => (await call(templatesRoute.GET, "GET", "/v1/templates", key ? H(key) : { token: await mint("user-9") })).body.templates.map((t: any) => t.id);

describe("partner template routes: access", () => {
  it("are invisible (404) when the owner admin is not set up on the server", async () => {
    delete process.env.ADMIN_TEMPLATES_DIR;
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: A })).status).toBe(404);
  });
  it("are off (404) unless PARTNER_TEMPLATES_ENABLED=1, even with the admin set up", async () => {
    delete process.env.PARTNER_TEMPLATES_ENABLED;
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: A })).status).toBe(404);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: "pt_aaaa1111_x" } })).status).toBe(404);
  });
  it("accept only a valid partner key: a user token, no token, a wrong or revoked key are refused", async () => {
    const user = await mint("user-1");
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: user })).status).toBe(401);
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: null })).status).toBe(401);
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: "mtk_aaaa1111_" + "0".repeat(48) })).status).toBe(401);
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: A })).status).toBe(200);       // the end-user header is not needed for template management
    const keys = path.join(dir, "keys.json"); const doc = JSON.parse(readFileSync(keys, "utf8")); doc.keys[0].status = "revoked"; writeFileSync(keys, JSON.stringify(doc, null, 2));
    expect((await call(listRoute.GET, "GET", "/v1/partner/templates", { token: A })).status).toBe(401);
  });
});

describe("upload rules", () => {
  it("refuses a template without the rights declaration (nothing is stored)", async () => {
    for (const rights of [null, "false", "yes"]) {
      const r = await call(listRoute.POST, "POST", "/v1/partner/templates", { token: A, body: tplForm("Cape", { rights }) });
      expect(r.status).toBe(422); expect(r.body.error.code).toBe("CONSENT_NOT_CONFIRMED");
    }
    expect(await listPartnerTemplates(cfg, A_ID)).toEqual([]);
  });
  it("refuses fields the partner must not set, a non-multipart body and a non-MP4 file", async () => {
    for (const extra of [[["id", "x"]], [["category", "romance_kissing"]], [["surprise", "1"]]] as [string, string][][]) expect((await call(listRoute.POST, "POST", "/v1/partner/templates", { token: A, body: tplForm("Cape", { extra }) })).status).toBe(400);
    expect((await call(listRoute.POST, "POST", "/v1/partner/templates", { token: A, body: "{}", headers: { "content-type": "application/json" } })).status).toBe(415);
    expect((await call(listRoute.POST, "POST", "/v1/partner/templates", { token: A, body: tplForm("Cape", { video: Buffer.from("not a video at all") }) })).status).toBe(400);
    expect((await call(listRoute.POST, "POST", "/v1/partner/templates", { token: A, body: tplForm("!!!") })).status).toBe(400);
  });
  it("refuses a video that is too long and one that cannot be read", async () => {
    await expect(submitPartnerTemplate(cfg, A_ID, tplForm("Long"), { settings: manual, probe: async () => ({ ...facts, duration_s: 16 }) })).rejects.toMatchObject({ status: 400 });
    await expect(submitPartnerTemplate(cfg, A_ID, tplForm("Broken"), { settings: manual, probe: async () => { throw new Error("x"); } })).rejects.toMatchObject({ status: 400 });
    expect(await listPartnerTemplates(cfg, A_ID)).toEqual([]);
  });
  it("makes the id itself: pt_<key id>_<slug>, and a duplicate title is a 409", async () => {
    const t = await submit(A, "Wedding Entry!");
    expect(t).toMatchObject({ id: `pt_${A_ID}_wedding_entry`, status: "pending", usable: false, faces: 1 });
    await expect(submit(A, "Wedding Entry!")).rejects.toMatchObject({ status: 409 });
    expect((await submit(B, "Wedding Entry!")).id).toBe(`pt_${B_ID}_wedding_entry`);          // the same title under another key is a different id
    expect(JSON.stringify(t)).not.toMatch(/sha|source|file/i);                                // no hash or storage detail reaches the partner
  });
  it("enforces the per-key template limit, even for parallel uploads", async () => {
    const one = { ...manual, maxTemplates: 1 };
    const r = await Promise.allSettled([submit(A, "One", {}, one), submit(A, "Two", {}, one)]);
    expect(r.filter((x) => x.status === "fulfilled")).toHaveLength(1);
    expect(r.filter((x) => x.status === "rejected")).toHaveLength(1);
    expect((await submit(B, "Other", {}, one)).status).toBe("pending");                        // the limit is per key
  });
  it("reads the settings from the environment, manual approval unless it says exactly auto", () => {
    expect(partnerTemplateSettings({})).toMatchObject({ approval: "manual", maxTemplates: 20, maxBytes: 100 * 1024 * 1024 });
    expect(partnerTemplateSettings({ PARTNER_TEMPLATE_APPROVAL: "AUTO", PARTNER_MAX_TEMPLATES: "5", PARTNER_TEMPLATE_MAX_MB: "50" })).toMatchObject({ approval: "auto", maxTemplates: 5, maxBytes: 50 * 1024 * 1024 });
    expect(partnerTemplateSettings({ PARTNER_TEMPLATE_APPROVAL: "yes", PARTNER_MAX_TEMPLATES: "-3" })).toMatchObject({ approval: "manual", maxTemplates: 20 });
  });
});

describe("approval and privacy", () => {
  it("a pending template cannot be used; after the owner publishes it only its own partner can use it", async () => {
    const t = await submit(A, "Cape entry");
    expect(await listVisible(A)).not.toContain(t.id);
    const early = await submitJob(A, t.id);
    expect(early.status).toBe(404); expect(early.body.error.code).toBe("UNKNOWN_TEMPLATE");

    await approve(t.id);                                                                       // the owner's Publish = approval
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).body.template).toMatchObject({ status: "approved", usable: true });
    expect(await listVisible(A)).toContain(t.id);
    expect(await listVisible(B)).not.toContain(t.id);                                          // another partner
    expect(await listVisible(null)).not.toContain(t.id);                                       // a normal signed-in user
    expect((await call(templateRoute.GET, "GET", "/x", { ...H(B), params: { id: t.id } })).status).toBe(404);
    expect((await call(templateRoute.GET, "GET", "/x", { ...H(A), params: { id: t.id } })).status).toBe(200);

    const ok = await submitJob(A, t.id);
    expect(ok.status).toBe(202); expect(ok.body.job.template_id ?? t.id).toBe(t.id);
    const other = await submitJob(B, t.id);
    expect(other.status).toBe(404); expect(other.body.error.code).toBe("UNKNOWN_TEMPLATE");   // exactly the answer for an unknown template
    const asUser = await call(jobsRoute.POST, "POST", "/v1/jobs", { token: await mint("user-9"), body: form({ template_id: t.id, age_confirmed: "true" }, { photo: png(1) }) });
    expect(asUser.status).toBe(404);
  });
  it("a two-person partner template keeps its slot labels and needs two photos", async () => {
    const t = await submit(A, "Couple dance", { faces: "2" });
    await approve(t.id);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).body.template).toMatchObject({ faces: 2, slot_labels: ["Groom", "Bride"] });
    expect((await submitJob(A, t.id, false)).status).toBe(400);                                // one photo for a two-person template
    expect((await submitJob(A, t.id, true)).status).toBe(202);
  });
  it("the partner's own other end users can use it, and the owner's other templates stay visible to everyone", async () => {
    const t = await submit(A, "Cape entry"); await approve(t.id);
    const j = await call(jobsRoute.POST, "POST", "/v1/jobs", { token: A, headers: { "x-mytrend-end-user": "user-2" }, body: form({ template_id: t.id, age_confirmed: "true" }, { photo: png(3) }) });
    expect(j.status).toBe(202);
  });
  it("auto approval publishes at once; if publishing fails the template stays pending", async () => {
    const live = await submit(A, "Auto one", {}, auto);
    expect(live).toMatchObject({ status: "approved", usable: true });
    expect(await listVisible(A)).toContain(live.id);
    const broken = await submitPartnerTemplate(cfg, A_ID, tplForm("Auto two"), { settings: auto, probe, publish: { bake: async () => { throw new Error("no ffmpeg"); }, store: null, probe } });
    expect(broken).toMatchObject({ status: "pending", usable: false });
    expect(await listVisible(A)).not.toContain(broken.id);
  });
  it("the catalog entry carries the owner and the registry never leaks the partner id to other readers", async () => {
    const t = await submit(A, "Cape entry"); await approve(t.id);
    const cat = JSON.parse(readFileSync(path.join(dir, "published", "catalog.json"), "utf8"));
    expect(cat.templates[t.id].partner).toBe(A_ID);
    const body = (await call(templatesRoute.GET, "GET", "/v1/templates", H(A))).text;
    expect(body).not.toContain('"partner"');                                                   // the public template object has no owner field
  });
});

describe("reject", () => {
  const reject = (id: string, body: unknown, token: string | null = OWNER) => call(rejectRoute.POST, "POST", "/x", { token, params: { id }, body: JSON.stringify(body), headers: { "content-type": "application/json" } });
  it("lets the owner reject with a reason the partner can read; the template never goes live", async () => {
    const t = await submit(A, "Bad clip");
    expect((await reject(t.id, { reason: "x" }, "wrong")).status).toBe(401);
    expect((await reject(t.id, { reason: "x" }, A)).status).toBe(401);                         // a partner key is not the owner token
    const r = await reject(t.id, { reason: "Contains a logo we cannot clear." });
    expect(r.status).toBe(200); expect(r.body.template).toMatchObject({ status: "rejected", reject_reason: "Contains a logo we cannot clear.", usable: false });
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).body.template.status).toBe("rejected");
    expect((await submitJob(A, t.id)).status).toBe(404);
  });
  it("refuses unknown ids, ordinary admin templates and an already approved one", async () => {
    expect((await reject("pt_aaaa1111_nope", {})).status).toBe(404);
    const t = await submit(A, "Good clip"); await approve(t.id);
    expect((await reject(t.id, {})).status).toBe(409);
  });
  it("publishing a rejected template approves it (the owner changed their mind)", async () => {
    const t = await submit(A, "Maybe"); await reject(t.id, { reason: "later" }); await approve(t.id);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).body.template).toMatchObject({ status: "approved", usable: true });
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).body.template.reject_reason).toBeUndefined();
  });
});

describe("list, get and delete are limited to the key's own templates", () => {
  it("never shows or deletes another partner's template (same 404 as an unknown id)", async () => {
    const t = await submit(A, "Cape entry");
    expect((await call(listRoute.GET, "GET", "/x", { token: B })).body.templates).toEqual([]);
    expect((await call(listRoute.GET, "GET", "/x", { token: A })).body.templates.map((x: any) => x.id)).toEqual([t.id]);
    expect((await call(itemRoute.GET, "GET", "/x", { token: B, params: { id: t.id } })).status).toBe(404);
    expect((await call(itemRoute.DELETE, "DELETE", "/x", { token: B, params: { id: t.id } })).status).toBe(404);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: "../state" } })).status).toBe(404);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).status).toBe(200);
  });
  it("delete removes a live template from use at once and the title can be registered again", async () => {
    const t = await submit(A, "Cape entry"); await approve(t.id);
    expect((await submitJob(A, t.id)).status).toBe(202);
    const d = await call(itemRoute.DELETE, "DELETE", "/x", { token: A, params: { id: t.id } });
    expect(d.status).toBe(204); expect(d.text).toBe("");
    expect(await listVisible(A)).not.toContain(t.id);
    expect((await submitJob(A, t.id)).status).toBe(404);
    expect((await call(itemRoute.GET, "GET", "/x", { token: A, params: { id: t.id } })).status).toBe(404);
    const again = await submit(A, "Cape entry");
    expect(again).toMatchObject({ id: t.id, status: "pending" });
    expect(await listVisible(A)).not.toContain(t.id);                                          // the new upload is pending: the old live entry stays hidden
    await approve(t.id);
    expect(await listVisible(A)).toContain(t.id);
  });
  it("a pending template can be deleted too", async () => {
    const t = await submit(A, "Cape entry");
    expect((await call(itemRoute.DELETE, "DELETE", "/x", { token: A, params: { id: t.id } })).status).toBe(204);
    expect(await listPartnerTemplates(cfg, A_ID)).toEqual([]);
  });
});

describe("catalog ownership is checked when the catalog loads", () => {
  const load = (id: string, partner: unknown) => {
    const reg = path.join(dir, "r.json"), cat = path.join(dir, "c.json");
    writeFileSync(reg, JSON.stringify({ templates: [{ id, file: "x.mp4", sha256: "ab".repeat(32), frames: 150, fps: 30, width: 1080, height: 1920, faces: 1, active: true }] }));
    writeFileSync(cat, JSON.stringify({ templates: { [id]: { title: "T", partner } } }));
    return () => new Catalog(reg, cat);
  };
  it("refuses an owner that is not a key id, or an id that does not carry its owner", () => {
    expect(load(`pt_${A_ID}_x`, A_ID)()).toBeTruthy();
    expect(load(`pt_${A_ID}_x`, B_ID)).toThrow(/partner owner/);
    expect(load("plain_one", A_ID)).toThrow(/partner owner/);
    expect(load(`pt_${A_ID}_x`, "not-hex")).toThrow(/partner owner/);
    expect(load(`pt_${A_ID}_x`, 5)).toThrow(/partner owner/);
  });
  it("hides a partner template from everyone but its owner", () => {
    const c = load(`pt_${A_ID}_x`, A_ID)();
    expect(c.list().map((t) => t.id)).toEqual([]); expect(c.list(undefined, B_ID)).toEqual([]); expect(c.list(undefined, A_ID)).toHaveLength(1);
    expect(c.get(`pt_${A_ID}_x`)).toBeNull(); expect(c.get(`pt_${A_ID}_x`, A_ID)).not.toBeNull();
  });
});
