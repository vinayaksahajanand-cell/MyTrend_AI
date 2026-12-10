// Path-style category API: GET /v1/categories and GET /v1/categories/{id}/templates. SYNTHETIC registry/catalog in a temp folder; no real template or footage.
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as categories from "../app/v1/categories/route";
import * as byCategory from "../app/v1/categories/[id]/templates/route";
import * as templates from "../app/v1/templates/route";
import { Catalog } from "../lib/catalog";
import { call, makeEnv, mint, type TestEnv } from "./helpers";

const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });

let dir: string; let env: TestEnv; let tok: string;
beforeEach(async () => {
  dir = mkdtempSync(path.join(tmpdir(), "mytrend-cat-"));
  const reg = path.join(dir, "registry.json"), cat = path.join(dir, "catalog.json");
  writeFileSync(reg, JSON.stringify({ templates: [entry("d_one"), entry("d_two"), entry("a_one"), entry("m_duo", { faces: 2 }), entry("nocat")] }));
  writeFileSync(cat, JSON.stringify({ templates: { d_one: { title: "D1", category: "dance" }, d_two: { title: "D2", category: "dance" }, a_one: { title: "A1", category: "action" }, m_duo: { title: "M", category: "dance", slot_labels: ["Left", "Right"] }, nocat: { title: "N" } } }));
  env = makeEnv(); env.rt.catalog = new Catalog(reg, cat);
  tok = await mint("11111111-1111-4111-8111-111111111111");
});
afterEach(() => { env.cleanup(); rmSync(dir, { recursive: true, force: true }); });

describe("path-style category API", () => {
  it("GET /v1/categories lists each category once with its count, sorted, and skips templates without a category", async () => {
    const r = await call(categories.GET, "GET", "/v1/categories", { token: tok });
    expect(r.status).toBe(200);
    expect(r.body).toEqual({ categories: [{ id: "action", count: 1 }, { id: "dance", count: 3 }] });
  });
  it("GET /v1/categories/{id}/templates returns that category in the same shape as /v1/templates?category=", async () => {
    const a = await call(byCategory.GET, "GET", "/v1/categories/dance/templates", { token: tok, params: { id: "dance" } });
    const b = await call(templates.GET, "GET", "/v1/templates?category=dance", { token: tok });
    expect(a.status).toBe(200);
    expect(a.body.category).toBe("dance");
    expect(a.body.templates.map((t: { id: string }) => t.id).sort()).toEqual(["d_one", "d_two", "m_duo"]);
    expect(a.body.templates).toEqual(b.body.templates);
  });
  it("the faces filter works on the category path", async () => {
    const r = await call(byCategory.GET, "GET", "/v1/categories/dance/templates?faces=2", { token: tok, params: { id: "dance" } });
    expect(r.body.templates.map((t: { id: string }) => t.id)).toEqual(["m_duo"]);
  });
  it("a well-formed category nobody has is an empty list; bad input is 400", async () => {
    const none = await call(byCategory.GET, "GET", "/v1/categories/nothing/templates", { token: tok, params: { id: "nothing" } });
    expect([none.status, none.body.templates]).toEqual([200, []]);
    for (const [p, id] of [["/v1/categories/Dance/templates", "Dance"], ["/v1/categories/a-b/templates", "a-b"], ["/v1/categories/dance/templates?faces=3", "dance"], ["/v1/categories/dance/templates?section=x", "dance"]] as const) {
      const r = await call(byCategory.GET, "GET", p, { token: tok, params: { id } });
      expect([p, r.status, r.body.error.code]).toEqual([p, 400, "INVALID_REQUEST"]);
    }
    expect((await call(categories.GET, "GET", "/v1/categories?section=x", { token: tok })).status).toBe(400);
  });
  it("needs a sign-in like every other route", async () => {
    expect((await call(categories.GET, "GET", "/v1/categories", { token: null })).status).toBe(401);
    expect((await call(byCategory.GET, "GET", "/v1/categories/dance/templates", { token: null, params: { id: "dance" } })).status).toBe(401);
  });
});
