// Self-served template previews: the catalog fills preview_url for a template whose video exists, and GET /v1/templates/{id}/preview serves it (public, byte ranges). SYNTHETIC files in a temp folder.
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as preview from "../app/v1/templates/[id]/preview/route";
import { Catalog } from "../lib/catalog";
import { call, makeEnv, type TestEnv } from "./helpers";

const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, file: string, o: Record<string, unknown> = {}) => ({ id, file, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
let dir: string; let env: TestEnv;
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mt-prev-")); env = makeEnv(); });
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); });

function setup(base: string | undefined) {
  mkdirSync(path.join(dir, "files"), { recursive: true });
  writeFileSync(path.join(dir, "files", "a.mp4"), Buffer.from("0123456789ABCDEF"));
  writeFileSync(path.join(dir, "outside.mp4"), Buffer.from("secret"));
  writeFileSync(path.join(dir, "registry.json"), JSON.stringify({ templates: [
    entry("t_a", "files/a.mp4"), entry("t_missing", "files/none.mp4"), entry("t_escape", "../outside.mp4"), entry("t_own", "files/a.mp4"),
    entry("t_off", "files/a.mp4", { active: false }), entry("t_unlisted", "files/a.mp4"),
  ] }));
  writeFileSync(path.join(dir, "catalog.json"), JSON.stringify({ templates: {
    t_a: { title: "A" }, t_missing: { title: "M" }, t_escape: { title: "E" }, t_own: { title: "Own" }, t_off: { title: "Off" }, t_unlisted: { title: "U", listed: false },
  } }));
  return new Catalog(path.join(dir, "registry.json"), path.join(dir, "catalog.json"), { filesRoot: dir, selfPreviewBase: base });
}

describe("self-served preview_url", () => {
  it("is filled only for a listed template whose video exists inside the template folder", () => {
    const c = setup("");
    expect(c.get("t_a")!.preview_url).toBe("/v1/templates/t_a/preview");
    expect(c.get("t_missing")!.preview_url).toBeNull();
    expect(c.get("t_escape")!.preview_url).toBeNull();                       // a file outside the folder is never served
    expect(c.previewFile("t_escape")).toBeNull();
    expect(c.get("t_off")).toBeNull(); expect(c.previewFile("t_unlisted")).toBeNull();
  });
  it("uses the given base URL, and is off when no base is configured", () => {
    expect(setup("http://host:80/").get("t_a")!.preview_url).toBe("http://host:80/v1/templates/t_a/preview");
    expect(setup(undefined).get("t_a")!.preview_url).toBeNull();
  });
  it("an explicit https preview_url in the catalog always wins", () => {
    setup("");
    const cat = JSON.parse(readFileSync(path.join(dir, "catalog.json"), "utf8"));
    cat.templates.t_a.preview_url = "https://cdn.example/p.mp4";
    writeFileSync(path.join(dir, "catalog.json"), JSON.stringify(cat));
    expect(new Catalog(path.join(dir, "registry.json"), path.join(dir, "catalog.json"), { filesRoot: dir, selfPreviewBase: "" }).get("t_a")!.preview_url).toBe("https://cdn.example/p.mp4");
  });
});

describe("GET /v1/templates/{id}/preview", () => {
  const get = (id: string, headers: Record<string, string> = {}) => call(preview.GET, "GET", `/v1/templates/${id}/preview`, { params: { id }, headers });
  beforeEach(() => { env.rt.catalog = setup(""); });
  it("serves the whole file with no sign-in, as video/mp4", async () => {
    const r = await get("t_a");
    expect([r.status, r.headers.get("content-type"), r.headers.get("accept-ranges"), r.text]).toEqual([200, "video/mp4", "bytes", "0123456789ABCDEF"]);
  });
  it("answers byte ranges (206) and refuses an impossible one (416)", async () => {
    const r = await get("t_a", { range: "bytes=2-5" });
    expect([r.status, r.headers.get("content-range"), r.text]).toEqual([206, "bytes 2-5/16", "2345"]);
    expect((await get("t_a", { range: "bytes=-4" })).text).toBe("CDEF");
    expect((await get("t_a", { range: "bytes=99-" })).status).toBe(416);
  });
  it("is 404 for an unknown, unlisted, inactive, missing-file or escaping template", async () => {
    for (const id of ["nope", "t_unlisted", "t_off", "t_missing", "t_escape", "..%2Fx"]) expect((await get(id)).status, id).toBe(404);
  });
});
