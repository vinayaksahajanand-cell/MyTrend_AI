// The production admin client: token handling, request shape, error mapping. No network: fetch is a fake.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { AdminApiError, adminPageEnabled, deleteStaged, listStaged, stageTemplate, type Fetch } from "../src/adminApi.ts";

const reply = (status: number, body: unknown): Response => new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
function fake(status: number, body: unknown) { const calls: { url: string; init: RequestInit }[] = []; const f = (async (url: string, init: RequestInit) => { calls.push({ url, init }); return reply(status, body); }) as unknown as Fetch; return { f, calls }; }
const hdr = (c: { init: RequestInit }) => (c.init.headers as Record<string, string>).Authorization;

describe("admin client", () => {
  it("sends the token only as a Bearer header and trims the base URL", async () => {
    const { f, calls } = fake(200, { templates: [{ id: "a" }] });
    assert.deepEqual((await listStaged(f, "https://api.test/", "  tok  ")).map((t) => t.id), ["a"]);
    assert.equal(calls[0].url, "https://api.test/v1/admin/templates"); assert.equal(hdr(calls[0]), "Bearer tok"); assert.ok(!calls[0].url.includes("tok"));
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
  it("the page exists only when VITE_ADMIN_PAGE=1", () => { assert.equal(adminPageEnabled({}), false); assert.equal(adminPageEnabled({ VITE_ADMIN_PAGE: "0" }), false); assert.equal(adminPageEnabled({ VITE_ADMIN_PAGE: "1" }), true); });
});
