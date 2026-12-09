// The Private tab over the API: GET /v1/templates?section=private|main. SYNTHETIC registry/catalog in a temp folder; no real template involved.
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as templates from "../app/v1/templates/route";
import { Catalog } from "../lib/catalog";
import { call, makeEnv, mint } from "./helpers";

const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
let dir: string;
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mytrend-section-")); });
afterEach(() => rmSync(dir, { recursive: true, force: true }));
function make() {
  const r = path.join(dir, "registry.json"), c = path.join(dir, "catalog.json");
  const two = { slot_labels: ["Left", "Right"] };
  writeFileSync(r, JSON.stringify({ templates: [entry("t_dance"), entry("rk_rose_gift", { faces: 2 }), entry("rk_duo_sunset_kiss", { faces: 2 }), entry("rk_candle_toast")] }));
  writeFileSync(c, JSON.stringify({ templates: { t_dance: { title: "Dance", sort: 1 }, rk_rose_gift: { title: "Rose", sort: 2, ...two }, rk_duo_sunset_kiss: { title: "Sunset", sort: 3, ...two }, rk_candle_toast: { title: "Toast", sort: 4 } } }));
  return new Catalog(r, c);
}

describe("template sections (Private tab)", () => {
  it("tags every template with its section; rk_ ids are private with a category", () => {
    const all = make().list();
    expect(all.map((t) => [t.id, t.section, t.private_category])).toEqual([
      ["t_dance", "main", undefined], ["rk_rose_gift", "private", "romance"], ["rk_duo_sunset_kiss", "private", "kissing"], ["rk_candle_toast", "private", "romance"],
    ]);
  });
  it("list('private') returns exactly the private templates, list('main') the rest, list() all", () => {
    const c = make();
    expect(c.list("private").map((t) => t.id)).toEqual(["rk_rose_gift", "rk_duo_sunset_kiss", "rk_candle_toast"]);
    expect(c.list("main").map((t) => t.id)).toEqual(["t_dance"]);
    expect(c.list()).toHaveLength(4);
  });
  it("a main template has no private_category key at all", () => {
    expect("private_category" in make().get("t_dance")!).toBe(false);
  });
});

describe("GET /v1/templates?section=", () => {
  it("filters by section, rejects an unknown one, and needs sign-in", async () => {
    const env = makeEnv();
    try {
      env.rt.catalog = make();
      const tok = await mint("11111111-1111-4111-8111-111111111111");
      const priv = await call(templates.GET, "GET", "/v1/templates?section=private", { token: tok });
      expect([priv.status, priv.body.templates.map((t: any) => t.id)]).toEqual([200, ["rk_rose_gift", "rk_duo_sunset_kiss", "rk_candle_toast"]]);
      expect(priv.body.templates.every((t: any) => t.section === "private" && ["romance", "kissing"].includes(t.private_category))).toBe(true);
      const main = await call(templates.GET, "GET", "/v1/templates?section=main", { token: tok });
      expect(main.body.templates.map((t: any) => t.id)).toEqual(["t_dance"]);
      const all = await call(templates.GET, "GET", "/v1/templates", { token: tok });
      expect(all.body.templates).toHaveLength(4);
      const bad = await call(templates.GET, "GET", "/v1/templates?section=adult", { token: tok });
      expect([bad.status, bad.body.error.code]).toEqual([400, "INVALID_REQUEST"]);
      expect((await call(templates.GET, "GET", "/v1/templates?section=private")).status).toBe(401);
    } finally { env.cleanup(); }
  });
});
