// The simple partner API: X-API-Key, POST /v1/generate (category or template_id), GET /v1/generate/{task_id}. SYNTHETIC catalog and photos; a throwaway key; no network.
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as generate from "../app/v1/generate/route";
import * as task from "../app/v1/generate/[id]/route";
import * as categories from "../app/v1/categories/route";
import * as byCategory from "../app/v1/categories/[id]/templates/route";
import * as templates from "../app/v1/templates/route";
import { Catalog } from "../lib/catalog";
import { createPartnerVerifier } from "../lib/partner_keys";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const ID = "ab12cd34", SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef", KEY = `mtk_${ID}_${SECRET}`;
const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
const KEYHDR = { "x-api-key": KEY };

let dir: string; let env: TestEnv;
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "mytrend-simple-"));
  const reg = path.join(dir, "registry.json"), cat = path.join(dir, "catalog.json"), keys = path.join(dir, "keys.json");
  writeFileSync(reg, JSON.stringify({ templates: [entry("d_one"), entry("d_two"), entry("a_one"), entry("d_duo", { faces: 2 })] }));
  writeFileSync(cat, JSON.stringify({ templates: { d_one: { title: "D1", category: "dance" }, d_two: { title: "D2", category: "dance" }, a_one: { title: "A1", category: "action" }, d_duo: { title: "DD", category: "dance", slot_labels: ["Left", "Right"] } } }));
  writeFileSync(keys, JSON.stringify({ keys: [{ id: ID, name: "Test", hash: createHash("sha256").update(SECRET).digest("hex"), status: "active", created: "2026-12-10T00:00:00Z", expires: null }] }));
  env = makeEnv(); env.rt.catalog = new Catalog(reg, cat); env.rt.partners = createPartnerVerifier(keys);
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); });

const start = (fields: Record<string, string>, files: Record<string, Buffer>, headers: Record<string, string> = KEYHDR) =>
  call(generate.POST, "POST", "/v1/generate", { token: null, headers, body: form(fields, {}, Object.entries(files)) });
const OK = { age_confirmed: "true", rights_confirmed: "true" };

describe("simple partner API", () => {
  it("a partner browses categories and templates with ONLY its key (X-API-Key), no end-user header", async () => {
    const c = await call(categories.GET, "GET", "/v1/categories", { token: null, headers: KEYHDR });
    expect([c.status, c.body.categories]).toEqual([200, [{ id: "action", count: 1 }, { id: "dance", count: 3 }]]);
    expect((await call(byCategory.GET, "GET", "/v1/categories/dance/templates", { token: null, headers: KEYHDR, params: { id: "dance" } })).body.templates).toHaveLength(3);
    expect((await call(templates.GET, "GET", "/v1/templates", { token: null, headers: KEYHDR })).status).toBe(200);
    expect((await call(categories.GET, "GET", "/v1/categories", { token: KEY })).status).toBe(200);                       // the Bearer form keeps working
  });

  it("starts a video from a category with the key alone, then reports the finished video's link in the same status call", async () => {
    const r = await start({ category: "dance", ...OK }, { image: png(1) });
    expect(r.status).toBe(202);
    expect(r.body).toMatchObject({ status: "queued", template_id: "d_one", created: true });           // the first one-person template of the category
    const id = r.body.task_id as string;
    const q = await call(task.GET, "GET", `/v1/generate/${id}`, { token: null, headers: KEYHDR, params: { id } });
    expect(q.body).toMatchObject({ task_id: id, status: "queued", template_id: "d_one" });
    expect(q.body.video_url).toBeUndefined();
    env.store.setState(id, { state: "completed", progress: 100, finished_at: 1, output_key: `outputs/${id}.mp4` });
    await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftypmp42-fake"));
    const done = await call(task.GET, "GET", `/v1/generate/${id}`, { token: null, headers: KEYHDR, params: { id } });
    expect(done.body).toMatchObject({ task_id: id, status: "completed", progress: 100 });
    expect(done.body.video_url).toMatch(/^https?:\/\//);
    expect(typeof done.body.video_url_expires_at).toBe("number");
  });

  it("the same photo and category again returns the same live task instead of a second one", async () => {
    const a = await start({ category: "dance", ...OK }, { image: png(2) });
    const b = await start({ category: "dance", ...OK }, { image: png(2) });
    expect([a.status, b.status, b.body.created]).toEqual([202, 200, false]);
    expect(b.body.task_id).toBe(a.body.task_id);
  });

  it("template_id works too; a second photo picks a two-person template and needs the second person's declarations", async () => {
    expect((await start({ template_id: "a_one", ...OK }, { image: png(3) })).body.template_id).toBe("a_one");
    const duo = await start({ category: "dance", ...OK, age_confirmed_2: "true", rights_confirmed_2: "true" }, { image: png(4), image_2: png(5) });
    expect([duo.status, duo.body.template_id]).toEqual([202, "d_duo"]);
    const noDecl = await start({ category: "dance", ...OK }, { image: png(6), image_2: png(7) });
    expect([noDecl.status, noDecl.body.error.code]).toEqual([422, "AGE_NOT_CONFIRMED"]);
  });

  it("refuses bad requests with the API's usual errors", async () => {
    const code = async (r: Promise<any>) => { const x = await r; return [x.status, x.body.error?.code]; };
    expect(await code(start({ ...OK }, { image: png(1) }))).toEqual([400, "INVALID_REQUEST"]);                                   // neither category nor template_id
    expect(await code(start({ category: "dance", template_id: "d_one", ...OK }, { image: png(1) }))).toEqual([400, "INVALID_REQUEST"]);
    expect(await code(start({ category: "Dance!", ...OK }, { image: png(1) }))).toEqual([400, "INVALID_REQUEST"]);
    expect(await code(start({ category: "nothing", ...OK }, { image: png(1) }))).toEqual([404, "UNKNOWN_TEMPLATE"]);
    expect(await code(start({ category: "dance", rights_confirmed: "true" }, { image: png(1) }))).toEqual([422, "AGE_NOT_CONFIRMED"]);
    expect(await code(start({ category: "dance", ...OK }, {}))).toEqual([400, "INVALID_REQUEST"]);                               // no photo
    expect(await code(start({ category: "dance", ...OK, surprise: "1" }, { image: png(1) }))).toEqual([400, "INVALID_REQUEST"]);
    expect(await code(start({ category: "dance", ...OK }, { image: png(1), photo: png(2) }))).toEqual([400, "INVALID_REQUEST"]);   // both spellings of the same field
    expect(env.store.rows.size).toBe(0);                                                                                           // nothing was stored by any refused request
  });

  it("a failed task says whether a retry makes sense and why", async () => {
    const id = (await start({ category: "action", ...OK }, { image: png(8) })).body.task_id as string;
    env.store.setState(id, { state: "failed", error_code: "NO_FACE", finished_at: 1 });
    const f = await call(task.GET, "GET", `/v1/generate/${id}`, { token: null, headers: KEYHDR, params: { id } });
    expect(f.body).toMatchObject({ status: "failed", can_retry: true, error_category: "photo" });
    expect(f.body.video_url).toBeUndefined();
  });

  it("is partner-only: no key, a user token, a bad key and a non-partner X-API-Key are all refused", async () => {
    const user = await mint("11111111-1111-4111-8111-111111111111");
    for (const h of [{} as Record<string, string>, { "x-api-key": "not-a-key" }, { "x-api-key": `mtk_${ID}_${"f".repeat(48)}` }, { "x-api-key": user }]) expect((await start({ category: "dance", ...OK }, { image: png(1) }, h)).status).toBe(401);
    const asUser = await call(generate.POST, "POST", "/v1/generate", { token: user, body: form({ category: "dance", ...OK } as any, {}, [["image", png(1)]]) });
    expect(asUser.status).toBe(401);
    expect(env.store.rows.size).toBe(0);
  });

  it("separates end users: a task is visible only to the end user that made it, and the default user is its own", async () => {
    const mine = (await start({ category: "dance", ...OK }, { image: png(9) }, { ...KEYHDR, "x-mytrend-end-user": "alice" })).body.task_id as string;
    const seen = (h: Record<string, string>) => call(task.GET, "GET", `/v1/generate/${mine}`, { token: null, headers: h, params: { id: mine } });
    expect((await seen({ ...KEYHDR, "x-mytrend-end-user": "alice" })).status).toBe(200);
    expect((await seen({ ...KEYHDR, "x-mytrend-end-user": "bob" })).status).toBe(404);
    expect((await seen(KEYHDR)).status).toBe(404);                                                  // the key's default user is a different end user
    expect((await start({ category: "dance", ...OK }, { image: png(9) }, { ...KEYHDR, "x-mytrend-end-user": "bad id!" })).status).toBe(400);
  });
});

import * as inPath from "../app/v1/categories/[id]/generate/route";
describe("category in the URL", () => {
  it("POST /v1/categories/{id}/generate starts a task from the path category; a two-photo call picks the duo", async () => {
    const go = (cat: string, fields: Record<string, string>, files: Record<string, Buffer>) =>
      call(inPath.POST, "POST", `/v1/categories/${cat}/generate`, { token: null, headers: KEYHDR, params: { id: cat }, body: form(fields, {}, Object.entries(files)) });
    const a = await go("action", OK, { image: png(21) });
    expect([a.status, a.body.template_id]).toEqual([202, "a_one"]);
    const d = await go("dance", { ...OK, age_confirmed_2: "true", rights_confirmed_2: "true" }, { image: png(22), image_2: png(23) });
    expect(d.body.template_id).toBe("d_duo");
    expect((await go("nothing", OK, { image: png(24) })).body.error?.code).toBe("UNKNOWN_TEMPLATE");
    expect((await go("dance", { ...OK, category: "action" } as Record<string, string>, { image: png(25) })).status).toBe(400);
  });
});

describe("a key limited to some categories", () => {
  it("sees and starts only those categories; everything else looks like it does not exist", async () => {
    writeFileSync(path.join(dir, "keys.json"), JSON.stringify({ keys: [{ id: ID, name: "Kiss app", hash: createHash("sha256").update(SECRET).digest("hex"), status: "active", created: "2026-12-10T00:00:00Z", expires: null, categories: ["action"] }] }));
    const c = await call(categories.GET, "GET", "/v1/categories", { token: null, headers: KEYHDR });
    expect(c.body.categories).toEqual([{ id: "action", count: 1 }]);
    expect((await call(byCategory.GET, "GET", "/v1/categories/dance/templates", { token: null, headers: KEYHDR, params: { id: "dance" } })).body.templates).toEqual([]);
    expect((await start({ category: "action", ...OK }, { image: png(31) })).status).toBe(202);
    expect((await start({ category: "dance", ...OK }, { image: png(32) })).status).toBe(404);
    expect((await start({ template_id: "d_one", ...OK }, { image: png(33) })).status).toBe(404);
  });
});
