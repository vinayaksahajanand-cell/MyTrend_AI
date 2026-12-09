// The tunnel preview feed: remote requests see only the templates the Pod registry lists (poster + ranged video); requests from this PC pass through untouched; nothing is writable.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";
import { createPodPreviewHandler, podPreviewIndex } from "../devpodpreview.ts";

function fixture() {
  const d = mkdtempSync(path.join(os.tmpdir(), "podprev-"));
  mkdirSync(path.join(d, "templates")); mkdirSync(path.join(d, "previews"));
  writeFileSync(path.join(d, "templates", "a_one.mp4"), Buffer.alloc(100, 1));
  writeFileSync(path.join(d, "previews", "a_one.jpg"), Buffer.alloc(10, 2));
  writeFileSync(path.join(d, "templates", "b_two.mp4"), Buffer.alloc(50, 3));
  writeFileSync(path.join(d, "api_registry.json"), JSON.stringify({ templates: [
    { id: "a_one", file: "a_one.mp4", sha256: "ab".repeat(32) },
    { id: "b_two", file: "b_two.mp4" },
    { id: "c_missing", file: "c_missing.mp4" },
    { id: "d_off", file: "a_one.mp4", active: false },
    { id: "e_evil", file: "../secret.mp4" },
  ] }));
  return d;
}

function call(handler: ReturnType<typeof createPodPreviewHandler>, url: string, headers: Record<string, string>, method = "GET") {
  const res: any = { statusCode: 0, headers: {} as Record<string, string>, body: Buffer.alloc(0), ended: false,
    setHeader(k: string, v: string) { this.headers[k.toLowerCase()] = v; }, end(b?: any) { if (b) this.body = Buffer.from(b); this.ended = true; },
    write() {}, on() {}, once() {}, emit() {} };
  let passed = false;
  handler({ url, method, headers } as any, res, () => { passed = true; });
  return { res, passed };
}
const tunnel = { host: "x.ngrok-free.dev", "x-forwarded-for": "203.0.113.5" };

describe("pod preview feed", () => {
  it("indexes only active registry entries whose video exists and whose file name is plain", () => {
    const idx = podPreviewIndex(fixture());
    assert.deepEqual([...idx.keys()].sort(), ["a_one", "b_two"]);
    assert.equal(idx.get("a_one")!.poster !== null, true);
    assert.equal(idx.get("b_two")!.poster, null);
  });
  it("answers the index for tunnel traffic", () => {
    const h = createPodPreviewHandler(() => fixture());
    const { res } = call(h, "/__dev/media/index", tunnel);
    assert.equal(res.statusCode, 200);
    const body = JSON.parse(res.body.toString());
    assert.deepEqual(body.a_one, { poster: true, video: true, v: "abababababab" });
    assert.equal(body.b_two.poster, false);
  });
  it("lets this PC's requests fall through to the normal media handler", () => {
    const h = createPodPreviewHandler(() => fixture());
    assert.equal(call(h, "/__dev/media/index", { host: "localhost:5174" }).passed, true);
    assert.equal(call(h, "/somewhere/else", tunnel).passed, true);
  });
  it("404s unknown, inactive and path-like ids; 405s writes", () => {
    const h = createPodPreviewHandler(() => fixture());
    for (const id of ["nope", "d_off", "e_evil", "c_missing"]) assert.equal(call(h, `/__dev/media/${id}/video`, tunnel).res.statusCode, 404, id);
    assert.equal(call(h, "/__dev/media/..%2f..%2fCLAUDE/video", tunnel).res.statusCode, 404);
    assert.equal(call(h, "/__dev/media/a_one/video", tunnel, "POST").res.statusCode, 405);
  });
  it("serves a byte range with 206 and refuses an impossible one with 416", () => {
    const h = createPodPreviewHandler(() => fixture());
    const ok = call(h, "/__dev/media/a_one/video", { ...tunnel, range: "bytes=10-19" }, "HEAD").res;
    assert.equal(ok.statusCode, 206);
    assert.equal(ok.headers["content-range"], "bytes 10-19/100");
    assert.equal(call(h, "/__dev/media/a_one/video", { ...tunnel, range: "bytes=500-600" }).res.statusCode, 416);
  });
});
