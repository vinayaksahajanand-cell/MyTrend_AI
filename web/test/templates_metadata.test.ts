// The template list as an integration surface for other apps: GET /v1/templates carries everything needed to show a template and then use it
// (id, title, description, faces, type solo|duo, category, slot_labels, duration, size, preview_url), plus category counts and filters. SYNTHETIC registry/catalog in a temp folder.
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as templates from "../app/v1/templates/route";
import * as one from "../app/v1/templates/[id]/route";
import { Catalog } from "../lib/catalog";
import { previewBaseFromEnv } from "../lib/admin_publish";
import { call, makeEnv, mint, type TestEnv } from "./helpers";

const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
const LR = { slot_labels: ["Groom", "Bride"] };
let dir: string, env: TestEnv, tok: string;
const files = () => ({ r: path.join(dir, "registry.json"), c: path.join(dir, "catalog.json") });
function write(reg: unknown[], cat: Record<string, unknown>) { const { r, c } = files(); writeFileSync(r, JSON.stringify({ templates: reg })); writeFileSync(c, JSON.stringify({ templates: cat })); }
beforeEach(async () => {
  dir = mkdtempSync(path.join(tmpdir(), "mt-meta-"));
  write([entry("dance_a"), entry("dance_b"), entry("movie_a"), entry("duo_wed", { faces: 2 }), entry("plain_x")], {
    dance_a: { title: "Dance A", description: "A dance.", category: "dance", preview_url: "https://cdn.example.invalid/t/dance_a.mp4", sort: 1 },
    dance_b: { title: "Dance B", category: "dance", sort: 2 }, movie_a: { title: "Movie A", category: "movie_scene", sort: 3 },
    duo_wed: { title: "Wedding duo", category: "dance", ...LR, sort: 4 }, plain_x: { title: "Plain", sort: 5 },
  });
  env = makeEnv(); env.rt.catalog = new Catalog(files().r, files().c); tok = await mint("11111111-1111-4111-8111-111111111111");
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); });
const get = (q = "") => call(templates.GET, "GET", "/v1/templates" + q, { token: tok });

describe("what a template carries", () => {
  it("has id, title, description, faces, type, category, slot labels, size, duration and the template URL", async () => {
    const r = await get();
    expect(r.status).toBe(200);
    const a = r.body.templates.find((t: any) => t.id === "dance_a");
    expect(a).toEqual({ id: "dance_a", title: "Dance A", description: "A dance.", faces: 1, type: "solo", category: "dance", duration_s: 10, width: 720, height: 1280, preview_url: "https://cdn.example.invalid/t/dance_a.mp4", section: "main" });
    const d = r.body.templates.find((t: any) => t.id === "duo_wed");
    expect(d).toMatchObject({ faces: 2, type: "duo", category: "dance", slot_labels: ["Groom", "Bride"], preview_url: null });
    expect(r.body.templates.find((t: any) => t.id === "plain_x")).toMatchObject({ category: null, type: "solo" });
    expect(JSON.stringify(r.body)).not.toMatch(/sha256|files\/|"file"/);                  // no registry internals
  });
  it("GET /v1/templates/{id} carries the same fields", async () => {
    const r = await call(one.GET, "GET", "/x", { token: tok, params: { id: "duo_wed" } });
    expect(r.body).toMatchObject({ id: "duo_wed", type: "duo", category: "dance", faces: 2 });
  });
  it("lists the categories with counts, sorted, without the uncategorised ones", async () => {
    expect((await get()).body.categories).toEqual([{ id: "dance", count: 3 }, { id: "movie_scene", count: 1 }]);
  });
});

describe("filters", () => {
  it("category, faces and section combine; categories stay the whole list's summary", async () => {
    expect((await get("?category=dance")).body.templates.map((t: any) => t.id)).toEqual(["dance_a", "dance_b", "duo_wed"]);
    expect((await get("?faces=2")).body.templates.map((t: any) => t.id)).toEqual(["duo_wed"]);
    expect((await get("?category=dance&faces=1")).body.templates.map((t: any) => t.id)).toEqual(["dance_a", "dance_b"]);
    expect((await get("?category=nothing_here")).body.templates).toEqual([]);
    expect((await get("?category=dance")).body.categories).toEqual([{ id: "dance", count: 3 }, { id: "movie_scene", count: 1 }]);
  });
  it("rejects a bad category or faces value, and still needs sign-in", async () => {
    for (const q of ["?category=Dance", "?category=a-b", "?faces=3", "?faces=", "?section=x"]) expect((await get(q)).status, q).toBe(400);
    expect((await call(templates.GET, "GET", "/v1/templates", { token: null })).status).toBe(401);
  });
});

describe("category validation when the catalog loads", () => {
  it("refuses a malformed category (the last good catalog keeps serving)", () => {
    write([entry("t1")], { t1: { title: "T", category: "Not Valid" } });
    expect(() => new Catalog(files().r, files().c)).toThrow(/category/);
    write([entry("t1")], { t1: { title: "T", category: 5 } });
    expect(() => new Catalog(files().r, files().c)).toThrow(/category/);
    write([entry("t1")], { t1: { title: "T", category: null } });
    expect(new Catalog(files().r, files().c).get("t1")!.category).toBeNull();
  });
});

describe("template URL base for published templates", () => {
  it("takes only a plain https URL and drops trailing slashes", () => {
    expect(previewBaseFromEnv({ TEMPLATE_PREVIEW_BASE_URL: "https://cdn.example.invalid/templates/" })).toBe("https://cdn.example.invalid/templates");
    for (const bad of ["http://x.invalid/t", "ftp://x", "https://x.invalid/t?a=1", "https://x invalid", "", undefined]) expect(previewBaseFromEnv({ TEMPLATE_PREVIEW_BASE_URL: bad })).toBeUndefined();
  });
  void readFileSync;
});
