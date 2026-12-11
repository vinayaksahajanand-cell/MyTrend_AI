// The catalog READINESS tool (lib/catalog_review.ts) and the catalog FILES. `npm run catalog:check` runs this file and prints the report for the files named by
//   CATALOG_CHECK_REGISTRY and CATALOG_CHECK_CATALOG      (defaults: the development sample in data/dev)
// It fails on a structurally invalid catalog; with CATALOG_CHECK_STRICT=1 it also fails when a LISTED template still has a blocker (use that before listing anything for real users).
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { build } from "../lib/catalog";
import { renderReport, reviewTemplates } from "../lib/catalog_review";

const web = path.resolve(__dirname, "..");
const read = (p: string) => JSON.parse(readFileSync(path.resolve(web, p), "utf8"));
const reg = (o: object = {}) => ({ id: "real_template", frames: 300, fps: 30, width: 1080, height: 1920, sha256: "4a476d22f3215345a4f9652649d2536aa7560602be53158d1e57642c502a5f53", label_region: [1, 1, 10, 10], ...o });
const good = { title: "A real title", description: "A description.", preview_url: "https://cdn.example.invalid/p.jpg" };
const by = (r: ReturnType<typeof reviewTemplates>, id: string) => r.findings.filter((f) => f.id === id).map((f) => `${f.level}:${f.field}`);

describe("reviewTemplates", () => {
  it("a complete, listed, product-format template has no findings", () => {
    const r = reviewTemplates({ templates: [reg()] }, { templates: { real_template: good } });
    expect(r.findings).toEqual([]);
    expect(r.listed).toEqual(["real_template"]);
  });
  it("a registry-only template is reported as not listed (the app cannot show it)", () => {
    const r = reviewTemplates({ templates: [reg()] }, { templates: {} });
    expect(by(r, "real_template")).toEqual(["blocker:catalog"]);
    expect(r.registryOnly).toEqual(["real_template"]);
  });
  it("reports missing display data and an unlisted flag", () => {
    expect(by(reviewTemplates({ templates: [reg()] }, { templates: { real_template: { title: "T" } } }), "real_template")).toEqual(["missing:description", "missing:preview_url"]);
    expect(by(reviewTemplates({ templates: [reg()] }, { templates: { real_template: { ...good, listed: false } } }), "real_template")).toEqual(["blocker:catalog"]);
    expect(by(reviewTemplates({ templates: [reg()] }, { templates: { real_template: { ...good, title: "  " } } }), "real_template")).toEqual(["blocker:title"]);
    expect(by(reviewTemplates({ templates: [reg()] }, { templates: { real_template: { ...good, preview_url: "http://insecure.invalid/p.jpg" } } }), "real_template")).toEqual(["blocker:preview_url"]);
  });
  it("a two-person template needs two different slot labels; a one-person template must not have them", () => {
    const duo = (sl: unknown) => by(reviewTemplates({ templates: [reg({ faces: 2 })] }, { templates: { real_template: { ...good, slot_labels: sl } } }), "real_template");
    expect(duo(undefined)).toEqual(["blocker:slot_labels"]);
    expect(duo(["Left", "Left"])).toEqual(["blocker:slot_labels"]);
    expect(duo(["Left", ""])).toEqual(["blocker:slot_labels"]);
    expect(duo(["Left person", "Right person"])).toEqual([]);
    expect(by(reviewTemplates({ templates: [reg()] }, { templates: { real_template: { ...good, slot_labels: ["a", "b"] } } }), "real_template")).toEqual(["blocker:slot_labels"]);
  });
  it("flags restricted (third-party / technical-testing-only) footage so it is not listed for users", () => {
    const r = reviewTemplates({ _note: "THIRD-PARTY footage: private technical testing only, never public or commercial use.", templates: [reg()] }, { templates: { real_template: good } });
    expect(by(r, "real_template")).toEqual(["blocker:rights"]);
    expect(by(reviewTemplates({ templates: [reg({ note: "technical testing only" })] }, { templates: { real_template: good } }), "real_template")).toEqual(["blocker:rights"]);
  });
  it("flags example/mock ids and placeholder hashes", () => {
    expect(by(reviewTemplates({ templates: [reg({ id: "example_x", sha256: "0".repeat(64) })] }, { templates: { example_x: good } }), "example_x").sort()).toEqual(["blocker:id", "blocker:sha256"]);
    expect(by(reviewTemplates({ templates: [reg({ id: "mock_x" })] }, { templates: { mock_x: good } }), "mock_x")).toEqual(["blocker:id"]);
  });
  it("compares the output format with the v1 product format as notes (9:16, 720p or 1080p, 30 fps) and refuses clips over 15 s", () => {
    const n = (o: object) => by(reviewTemplates({ templates: [reg(o)] }, { templates: { real_template: good } }), "real_template");
    expect(n({ width: 496, height: 496 })).toEqual(["note:format"]);
    expect(n({ fps: 25, frames: 125 })).toEqual(["note:format"]);
    expect(n({ width: 540, height: 960 })).toEqual(["note:format"]);
    expect(n({ width: 720, height: 1280 })).toEqual([]);
    expect(n({ frames: 451 })).toEqual(["blocker:duration"]);
    expect(n({ label_region: undefined })).toEqual(["note:ai_label"]);
  });
  it("catalog entries without a registry entry can never be shown", () => {
    expect(by(reviewTemplates({ templates: [] }, { templates: { ghost: good } }), "ghost")).toEqual(["blocker:registry"]);
  });
});

describe("the shipped example files", () => {
  it("data/example is structurally valid and loads, but is flagged as example data (never listable as is)", () => {
    const registry = read("data/example/registry.example.json"), catalog = read("data/example/catalog.example.json");
    const m = build(registry, catalog);
    expect([...m.keys()]).toEqual(["example_solo_dance", "example_duo_scene"]);
    expect(m.get("example_duo_scene")!.slot_labels).toEqual(["Person on the left", "Person on the right"]);
    const r = reviewTemplates(registry, catalog);
    for (const id of ["example_solo_dance", "example_duo_scene"]) expect(by(r, id)).toEqual(expect.arrayContaining(["blocker:id", "blocker:sha256"]));
  });
  it("data/dev (the development sample) is valid, and the review calls it sample data", () => {
    const registry = read("data/dev/registry.json"), catalog = read("data/dev/catalog.json");
    expect([...build(registry, catalog).keys()]).toEqual(["mock_solo_1", "mock_solo_2", "mock_duo_1", "mock_fail_no_face", "mock_fail_duo", "mock_fail_service"]);
    expect(reviewTemplates(registry, catalog).findings.every((f) => f.level !== "blocker" || ["id", "sha256", "rights"].includes(f.field))).toBe(true);
  });
});

describe("catalog:check (set CATALOG_CHECK_REGISTRY / CATALOG_CHECK_CATALOG to check your real files)", () => {
  const registryPath = process.env.CATALOG_CHECK_REGISTRY ?? "data/dev/registry.json";
  const catalogPath = process.env.CATALOG_CHECK_CATALOG ?? "data/dev/catalog.json";
  it(`the files ${registryPath} + ${catalogPath} are valid, and the readiness report is printed`, () => {
    const registry = read(registryPath), catalog = read(catalogPath);
    build(registry, catalog);                                                    // throws on any structural error (the API would refuse to start with it)
    const report = reviewTemplates(registry, catalog);
    console.log("\n" + renderReport(report) + "\n");
    if (process.env.CATALOG_CHECK_STRICT === "1") {
      const blockedListed = report.findings.filter((f) => f.level === "blocker" && report.listed.includes(f.id));
      expect(blockedListed, "listed templates with blockers: " + JSON.stringify(blockedListed)).toEqual([]);
    }
  });
});
