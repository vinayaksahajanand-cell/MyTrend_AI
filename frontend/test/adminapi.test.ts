// The production admin client: token handling, request shape, error mapping. No network: fetch is a fake.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { AdminApiError, adminPageEnabled, createPartner, deleteStaged, fetchStagedVideo, listPartners, listPublished, revokePartner, rejectTemplate, listStaged, removeFromLive, setFaceSelection, setSlotLabels, setRenderSettings, setSegments, stageTemplate, type Fetch } from "../src/adminApi.ts";

const reply = (status: number, body: unknown): Response => new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
function fake(status: number, body: unknown) { const calls: { url: string; init: RequestInit }[] = []; const f = (async (url: string, init: RequestInit) => { calls.push({ url, init }); return reply(status, body); }) as unknown as Fetch; return { f, calls }; }
const hdr = (c: { init: RequestInit }) => (c.init.headers as Record<string, string>).Authorization;

describe("admin client", () => {
  it("fetches a staged video as a blob with the token (a <video> tag cannot send headers)", async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    const f = (async (url: string, init: RequestInit) => { calls.push({ url, init }); return new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { "Content-Type": "video/mp4" } }); }) as unknown as Fetch;
    const b = await fetchStagedVideo(f, "https://api.test/", "tok", "a b");
    assert.equal(b.size, 3);
    assert.equal(calls[0].url, "https://api.test/v1/admin/templates/a%20b/video");
    assert.equal((calls[0].init.headers as Record<string, string>).Authorization, "Bearer tok");
    await assert.rejects(fetchStagedVideo(fake(404, { error: { code: "NOT_FOUND", message: "The video file is missing on the server." } }).f, "https://a", "t", "x"), /missing/);
  });
  it("sends the token only as a Bearer header and trims the base URL", async () => {
    const { f, calls } = fake(200, { templates: [{ id: "a" }] });
    assert.deepEqual((await listStaged(f, "https://api.test/", "  tok  ")).map((t) => t.id), ["a"]);
    assert.equal(calls[0].url, "https://api.test/v1/admin/templates"); assert.equal(hdr(calls[0]), "Bearer tok"); assert.ok(!calls[0].url.includes("tok"));
  });
  it("lists the published (live) templates, optionally only the Private tab, with the token as Bearer", async () => {
    const { f, calls } = fake(200, { templates: [{ id: "rk_a", section: "private" }], withheld: [{ id: "rk_b", reasons: ["x"] }] });
    const r = await listPublished(f, "https://api.test/", "tok", "private");
    assert.equal(calls[0].url, "https://api.test/v1/admin/catalog?section=private"); assert.equal(hdr(calls[0]), "Bearer tok");
    assert.deepEqual(r.templates.map((t) => t.id), ["rk_a"]); assert.deepEqual(r.withheld.map((w) => w.id), ["rk_b"]);
    const all = fake(200, {}); assert.deepEqual(await listPublished(all.f, "https://a", "t"), { templates: [], withheld: [] }); assert.equal(all.calls[0].url, "https://a/v1/admin/catalog");
  });
  it("saves a face selection with POST and the token, and returns the updated template", async () => {
    const t = { id: "duo_one", faces: 2, face_selection: { mode: "reference", reference_frame: 94, distance: 0.35 } };
    const { f, calls } = fake(200, { template: t });
    const out = await setFaceSelection(f, "https://api.example.com/", "tok", "duo_one", { mode: "reference", reference_frame: 94, distance: 0.35 });
    assert.equal(calls[0].url, "https://api.example.com/v1/admin/templates/duo_one/face-selection");
    assert.equal(calls[0].init.method, "POST"); assert.equal(hdr(calls[0]), "Bearer tok");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { mode: "reference", reference_frame: 94, distance: 0.35 });
    assert.deepEqual(out.face_selection, t.face_selection);
  });
  it("saves the position + tight reference selection with POST", async () => {
    const sel = { mode: "position_reference" as const, reference_frame: 65, distance: 0.25 };
    const { f, calls } = fake(200, { template: { id: "duo_one", faces: 2, face_selection: sel } });
    const out = await setFaceSelection(f, "https://api.example.com/", "tok", "duo_one", sel);
    assert.equal(calls[0].url, "https://api.example.com/v1/admin/templates/duo_one/face-selection");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), sel);
    assert.deepEqual(out.face_selection, sel);
  });
  it("saves who is who (slot labels) with POST and the token", async () => {
    const t = { id: "duo_one", faces: 2, slot_labels: ["Woman on the left", "Man on the right"] };
    const { f, calls } = fake(200, { template: t });
    const out = await setSlotLabels(f, "https://api.example.com/", "tok", "duo_one", ["Woman on the left", "Man on the right"]);
    assert.equal(calls[0].url, "https://api.example.com/v1/admin/templates/duo_one/slot-labels");
    assert.equal(calls[0].init.method, "POST"); assert.equal(hdr(calls[0]), "Bearer tok");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { slot_labels: ["Woman on the left", "Man on the right"] });
    assert.deepEqual(out.slot_labels, t.slot_labels);
  });
  it("saves render settings with POST and the token", async () => {
    const t = { id: "t_one", faces: 1, render_settings: { mask: "occlusion", mask_blur: 0.5 } };
    const { f, calls } = fake(200, { template: t });
    const out = await setRenderSettings(f, "https://api.example.com/", "tok", "t_one", { mask: "occlusion", mask_blur: 0.5 });
    assert.equal(calls[0].url, "https://api.example.com/v1/admin/templates/t_one/render-settings");
    assert.equal(calls[0].init.method, "POST"); assert.equal(hdr(calls[0]), "Bearer tok");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { mask: "occlusion", mask_blur: 0.5 });
    assert.deepEqual(out.render_settings, t.render_settings);
  });
  it("saves the optional many-occlusion mask on the template and on a part", async () => {
    const t = { id: "t_one", faces: 1, render_settings: { mask: "occlusion_many" } };
    const { f, calls } = fake(200, { template: t });
    const out = await setRenderSettings(f, "https://api.example.com/", "tok", "t_one", { mask: "occlusion_many" });
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { mask: "occlusion_many" });
    assert.equal(out.render_settings?.mask, "occlusion_many");
    const parts = [{ start: 0, mask: "box" as const, enhancer: null }, { start: 60, mask: "occlusion_many" as const, enhancer: null }];
    const p = fake(200, { template: { id: "t_one", faces: 1, segments: parts } });
    await setSegments(p.f, "https://api.example.com", "tok", "t_one", parts);
    assert.deepEqual(JSON.parse(String(p.calls[0].init.body)), { parts });
  });
  it("saves the parts with POST and the token, and an empty list removes them", async () => {
    const parts = [{ start: 0, mask: "occlusion" as const, face_selection: { mode: "reference" as const, reference_frame: 4, distance: 0.4 }, enhancer: null }, { start: 100, mask: "region" as const, face_selection: { mode: "position" as const }, enhancer: { model: "gfpgan_1.4" as const, blend: 50 } }];
    const t = { id: "hug", faces: 2, segments: parts };
    const { f, calls } = fake(200, { template: t });
    const out = await setSegments(f, "https://api.example.com/", "tok", "hug", parts);
    assert.equal(calls[0].url, "https://api.example.com/v1/admin/templates/hug/segments");
    assert.equal(calls[0].init.method, "POST"); assert.equal(hdr(calls[0]), "Bearer tok");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { parts });
    assert.deepEqual(out.segments, parts);
    const e = fake(200, { template: { id: "hug", faces: 2 } });
    await setSegments(e.f, "https://api.example.com", "tok", "hug", []);
    assert.deepEqual(JSON.parse(String(e.calls[0].init.body)), { parts: [] });
  });
  it("refuses to call without a token", async () => {
    const { f, calls } = fake(200, {});
    await assert.rejects(listStaged(f, "https://api.test", "  "), (e: any) => e instanceof AdminApiError && /token/i.test(e.message));
    assert.equal(calls.length, 0);
  });
  it("maps 401, 404 (admin off), other errors and an unreachable API", async () => {
    await assert.rejects(listStaged(fake(401, { error: { code: "UNAUTHENTICATED" } }).f, "https://a", "t"), /refused/);
    await assert.rejects(listStaged(fake(404, { error: { code: "NOT_FOUND" } }).f, "https://a", "t"), /not enabled/);
    await assert.rejects(deleteStaged(fake(404, { error: { code: "NOT_FOUND", message: "No such template." } }).f, "https://a", "t", "x"), /No such template/);
    await assert.rejects(listStaged((async () => { throw new TypeError("net"); }) as unknown as Fetch, "https://a", "t"), /Could not reach/);
    // an older API refuses the device headers in its CORS answer: the call is retried with the token only
    const seen: Array<Record<string, string>> = [];
    const old = (async (_u: string, init: RequestInit) => { const h = init.headers as Record<string, string>; seen.push(h); if ("X-Mytrend-Device" in h) throw new TypeError("blocked by CORS"); return new Response(JSON.stringify({ templates: [] }), { status: 200 }); }) as unknown as Fetch;
    await listStaged(old, "https://a", "t");
    assert.equal(seen.length, 2);
    assert.ok(!("X-Mytrend-Device" in seen[1]) && seen[1].Authorization === "Bearer t");
  });
  it("posts the multipart form with the documented field names (slot labels only for two people)", async () => {
    const solo = fake(201, { template: { id: "x" } });
    await stageTemplate(solo.f, "https://a", "t", { video: new Blob(["v"]), title: "Cape", description: "d", category: "action", faces: 1, slotLabels: ["A", "B"] });
    const fd1 = solo.calls[0].init.body as FormData;
    assert.equal(solo.calls[0].init.method, "POST"); assert.equal(fd1.get("faces"), "1"); assert.equal(fd1.get("title"), "Cape"); assert.equal(fd1.get("category"), "action"); assert.equal(fd1.get("slot_label_1"), null); assert.ok(fd1.get("video") instanceof Blob);
    const duo = fake(201, { template: { id: "y" } });
    await stageTemplate(duo.f, "https://a", "t", { video: new Blob(["v"]), title: "Pair", faces: 2, slotLabels: ["Her", "Him"] });
    const fd2 = duo.calls[0].init.body as FormData; assert.equal(fd2.get("slot_label_1"), "Her"); assert.equal(fd2.get("slot_label_2"), "Him");
  });
  it("delete uses DELETE on an encoded id and accepts 204", async () => {
    const { f, calls } = fake(204, null);
    await deleteStaged(f, "https://a", "t", "a/b"); assert.equal(calls[0].init.method, "DELETE"); assert.equal(calls[0].url, "https://a/v1/admin/templates/a%2Fb");
  });
  it("reject posts a JSON reason to the encoded id", async () => {
    const { f, calls } = fake(200, { template: { id: "pt_ab12cd34_x", status: "rejected" } });
    assert.equal((await rejectTemplate(f, "https://a", "t", "pt_ab12cd34_x", "No logos")).status, "rejected");
    assert.equal(calls[0].url, "https://a/v1/admin/templates/pt_ab12cd34_x/reject"); assert.equal(calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { reason: "No logos" });
  });
  it("API users: list, create (returns the key once, JSON body), revoke", async () => {
    assert.deepEqual(await listPartners(fake(200, { partners: [{ id: "ab12cd34" }] }).f, "https://a", "t"), [{ id: "ab12cd34" }]);
    const c = fake(201, { partner: { id: "ab12cd34", name: "Acme" }, key: "mtk_ab12cd34_x" });
    const r = await createPartner(c.f, "https://a", "t", "Acme", "2999-12-31");
    assert.equal(r.key, "mtk_ab12cd34_x"); assert.equal(c.calls[0].url, "https://a/v1/admin/partners"); assert.equal(c.calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(c.calls[0].init.body)), { name: "Acme", expires: "2999-12-31" });
    assert.deepEqual(JSON.parse(String((await (async () => { const x = fake(201, { partner: {}, key: "k" }); await createPartner(x.f, "https://a", "t", "N"); return x.calls[0].init.body; })()))), { name: "N" });
    const v = fake(200, { partner: { id: "ab12cd34", status: "revoked" } });
    assert.equal((await revokePartner(v.f, "https://a", "t", "ab12cd34")).status, "revoked"); assert.equal(v.calls[0].init.method, "DELETE");
  });
  it("the page exists only when VITE_ADMIN_PAGE=1", () => { assert.equal(adminPageEnabled({}), false); assert.equal(adminPageEnabled({ VITE_ADMIN_PAGE: "0" }), false); assert.equal(adminPageEnabled({ VITE_ADMIN_PAGE: "1" }), true); });
  it("removes one template from the live list with DELETE and the owner token", async () => {
    const ok = fake(200, { removed: { id: "dance_1", remaining: 3, uploaded: true } });
    assert.deepEqual(await removeFromLive(ok.f, "https://a/", "tok", "dance_1"), { id: "dance_1", remaining: 3, uploaded: true });
    assert.equal(ok.calls[0].url, "https://a/v1/admin/catalog/dance_1"); assert.equal(ok.calls[0].init.method, "DELETE"); assert.equal(hdr(ok.calls[0]), "Bearer tok");
    await assert.rejects(removeFromLive(fake(404, { error: { code: "NOT_FOUND", message: "x", category: "service" } }).f, "https://a", "tok", "gone"), AdminApiError);
  });
});
