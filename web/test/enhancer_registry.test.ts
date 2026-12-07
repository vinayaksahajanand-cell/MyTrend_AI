// The optional per-template `enhancer` key of the worker registry: the API must ignore it (it only reads facts), and the prepared solo variant catalog (out/pod_variants, private test) must list
// the baseline and the variants as one-person templates, while the production-strict review still withholds them. The second block is skipped when the prepared files are absent.
import { existsSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { Catalog, build } from "../lib/catalog";

const REPO = path.resolve(__dirname, "..", "..");
const REG = path.join(REPO, "out", "pod_variants", "api_registry.json"), CAT = path.join(REPO, "out", "pod_variants", "api_catalog.json");

describe("registry entries with an enhancer", () => {
  it("are listed like any other one-person template (the API ignores the enhancer key)", () => {
    const reg = { templates: [
      { id: "solo_a", frames: 100, fps: 25, width: 1080, height: 1920, faces: 1 },
      { id: "solo_a_e70", frames: 100, fps: 25, width: 1080, height: 1920, faces: 1, enhancer: { model: "gfpgan_1.4", blend: 70 } },
    ] };
    const cat = { templates: { solo_a: { title: "Base" }, solo_a_e70: { title: "Enhanced 70" } } };
    const out = [...build(reg, cat).values()];
    expect(out.map((t) => t.id)).toEqual(["solo_a", "solo_a_e70"]);
    expect(out.every((t) => t.faces === 1 && !("enhancer" in t))).toBe(true);           // nothing about the enhancer reaches a client
  });
});

const d = existsSync(REG) && existsSync(CAT) ? describe : describe.skip;
d("private solo variant catalog (out/pod_variants)", () => {
  it("lists the baseline and the enhancer variants as one-person templates, in order", () => {
    const list = new Catalog(REG, CAT).list();
    expect(list.map((t) => t.id)).toEqual(["drishyam_solo_01", "drishyam_solo_01_e50", "drishyam_solo_01_e75", "drishyam_solo_01_e100"]);
    expect(list.every((t) => t.faces === 1 && t.width === 1080 && t.height === 1920 && t.duration_s === 7.28)).toBe(true);
    expect(list[1].title).toBe("Private test: movie scene, enhancer 50%");
  });
  it("the production-strict review withholds all of them (third-party footage)", () => {
    const strict = new Catalog(REG, CAT, { strict: true });
    expect(strict.list()).toEqual([]);
    expect(strict.excluded).toHaveLength(4);
  });
});
