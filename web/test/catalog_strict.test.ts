// Template availability in strict (production) mode. All data here is a SYNTHETIC test registry/catalog written to a temp folder: no real template, footage or title is involved.
import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import * as templates from "../app/v1/templates/route";
import { Catalog } from "../lib/catalog";
import { runtimeFromEnv } from "../lib/runtime";
import { FIXTURES, TEST_SECRET, call, form, makeEnv, mint, png, ISSUER, type TestEnv } from "./helpers";

const GOOD_SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";
const entry = (id: string, o: Record<string, unknown> = {}) => ({ id, file: `files/${id}.mp4`, sha256: GOOD_SHA, frames: 300, fps: 30, width: 720, height: 1280, mask: "box", ...o });
const cat = (title: string, o: Record<string, unknown> = {}) => ({ title, ...o });

let dir: string;
beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mytrend-strict-")); });
afterEach(() => rmSync(dir, { recursive: true, force: true }));
function write(registry: unknown, catalog: unknown, mtimeOffset = 0) {
  const r = path.join(dir, "registry.json"), c = path.join(dir, "catalog.json");
  writeFileSync(r, JSON.stringify(registry)); writeFileSync(c, JSON.stringify(catalog));
  const t = Date.now() / 1000 + mtimeOffset; utimesSync(r, t, t); utimesSync(c, t, t);
  return { r, c };
}
const touch = (rel: string, bytes = 10) => { const p = path.join(dir, "files", rel); mkdirSync(path.dirname(p), { recursive: true }); writeFileSync(p, Buffer.alloc(bytes, 1)); };
const ids = (c: Catalog) => c.list().map((t) => t.id);

describe("strict catalog (production rule)", () => {
  it("default (non-strict) behaviour is unchanged: a listed template with a placeholder hash is still listed", () => {
    const { r, c } = write({ templates: [entry("t_one", { sha256: "1".repeat(64) })] }, { templates: { t_one: cat("One") } });
    expect(ids(new Catalog(r, c))).toEqual(["t_one"]);
  });
  it("excludes a listed template whose hash is a placeholder, and the others keep working", () => {
    const { r, c } = write({ templates: [entry("t_good"), entry("t_fake", { sha256: "2".repeat(64) })] }, { templates: { t_good: cat("Good"), t_fake: cat("Fake") } });
    const cg = new Catalog(r, c, { strict: true });
    expect(ids(cg)).toEqual(["t_good"]);
    expect(cg.get("t_fake")).toBeNull();
    expect(cg.excluded.map((x) => x.id)).toEqual(["t_fake"]);
    expect(cg.excluded[0].reasons.join(" ")).toMatch(/sha256/);
  });
  it("excludes restricted (third-party / technical-testing-only) footage, whether the note is on the entry or on the whole file", () => {
    const one = write({ templates: [entry("t_good"), entry("t_rest", { note: "third-party footage, private technical test only" })] }, { templates: { t_good: cat("Good"), t_rest: cat("Rest") } });
    expect(ids(new Catalog(one.r, one.c, { strict: true }))).toEqual(["t_good"]);
    const all = write({ _note: "TEST registry: third-party, technical testing only", templates: [entry("t_a"), entry("t_b")] }, { templates: { t_a: cat("A"), t_b: cat("B") } }, 5);
    const ca = new Catalog(all.r, all.c, { strict: true });
    expect(ids(ca)).toEqual([]);
    expect(ca.excluded.map((x) => x.id).sort()).toEqual(["t_a", "t_b"]);
  });
  it("excludes example/mock ids, clips longer than 10 s, and unsafe file paths", () => {
    const { r, c } = write({ templates: [entry("t_good"), entry("mock_x"), entry("example_y"), entry("t_long", { frames: 400 }), entry("t_abs", { file: "/etc/x.mp4" }), entry("t_up", { file: "../x.mp4" }), entry("t_win", { file: "C:\\x.mp4" })] },
      { templates: Object.fromEntries(["t_good", "mock_x", "example_y", "t_long", "t_abs", "t_up", "t_win"].map((i) => [i, cat(i)])) });
    const cg = new Catalog(r, c, { strict: true });
    expect(ids(cg)).toEqual(["t_good"]);
    expect(cg.excluded.map((x) => x.id).sort()).toEqual(["example_y", "mock_x", "t_abs", "t_long", "t_up", "t_win"]);
  });
  it("registry-only (unlisted) templates never affect listed ones, even when they are restricted", () => {
    const { r, c } = write({ templates: [entry("t_good"), entry("t_hidden", { note: "third-party, technical testing only", sha256: "3".repeat(64) })] }, { templates: { t_good: cat("Good") } });
    const cg = new Catalog(r, c, { strict: true });
    expect(ids(cg)).toEqual(["t_good"]);
    expect(cg.excluded).toEqual([]);
  });
  it("with a files root, a template whose video file is missing or empty is unavailable; it appears as soon as the file is there (no restart)", () => {
    const { r, c } = write({ templates: [entry("t_ok"), entry("t_missing"), entry("t_empty")] }, { templates: { t_ok: cat("Ok"), t_missing: cat("Missing"), t_empty: cat("Empty") } });
    touch("t_ok.mp4"); touch("t_empty.mp4", 0);
    const cg = new Catalog(r, c, { strict: true, filesRoot: dir });
    expect(ids(cg)).toEqual(["t_ok"]);
    expect(cg.excluded.map((x) => x.id).sort()).toEqual(["t_empty", "t_missing"]);
    touch("t_missing.mp4", 50);
    write({ templates: [entry("t_ok"), entry("t_missing"), entry("t_empty")] }, { templates: { t_ok: cat("Ok"), t_missing: cat("Missing"), t_empty: cat("Empty") } }, 10);      // new mtime triggers the reload
    expect(ids(cg).sort()).toEqual(["t_missing", "t_ok"]);
  });
  it("without a files root the file existence is NOT checked (the API container may not hold the videos), only the path shape", () => {
    const { r, c } = write({ templates: [entry("t_noroot")] }, { templates: { t_noroot: cat("NoRoot") } });
    expect(ids(new Catalog(r, c, { strict: true }))).toEqual(["t_noroot"]);
  });
  it("logs only ids and field names when it excludes something (no paths, hashes or notes)", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { r, c } = write({ templates: [entry("t_fake", { sha256: "4".repeat(64), note: "third-party SECRET-NOTE" })] }, { templates: { t_fake: cat("Fake") } });
    new Catalog(r, c, { strict: true });
    const out = warn.mock.calls.flat().join(" ");
    warn.mockRestore();
    expect(out).toContain("catalog_excluded id=t_fake");
    expect(out).not.toMatch(/SECRET-NOTE|4444|files\//);
  });
});

describe("strict catalog through the API", () => {
  let env: TestEnv; let tok: string;
  beforeEach(async () => { env = makeEnv(); tok = await mint("11111111-1111-4111-8111-111111111111"); });
  afterEach(() => env.cleanup());
  it("an excluded template is neither listed nor accepted for a job (UNKNOWN_TEMPLATE, nothing stored)", async () => {
    env.rt.catalog = new Catalog(path.join(FIXTURES, "registry.json"), path.join(FIXTURES, "catalog.json"), { strict: true });       // the fixtures use placeholder hashes
    const list = await call(templates.GET, "GET", "/v1/templates", { token: tok });
    expect(list.body.templates).toEqual([]);
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(1) }) });
    expect([r.status, r.body.error.code]).toEqual([404, "UNKNOWN_TEMPLATE"]);
    expect(env.store.rows.size).toBe(0);
  });
  it("production start-up forces strict mode, and the development sample data cannot be exposed there", () => {
    const rt = runtimeFromEnv({ NODE_ENV: "production", CONSENT_WORDING_VERSION: "test-wording-v0", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: TEST_SECRET, STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://r2.invalid", S3_BUCKET: "bucket-x", S3_ACCESS_KEY_ID: "a", S3_SECRET_ACCESS_KEY: "b",
      DATABASE_URL_API: "postgresql://x:y@127.0.0.1:1/z", API_CORS_ORIGINS: "https://app.example", TEMPLATE_REGISTRY_PATH: path.join(FIXTURES, "registry.json"), CATALOG_PATH: path.join(FIXTURES, "catalog.json") });
    expect(rt.catalog.list()).toEqual([]);
    expect(rt.catalog.excluded.length).toBeGreaterThan(0);
    void rt.store.close();
  });
});
