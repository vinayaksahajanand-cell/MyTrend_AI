// The development-only candidate catalogue preview (devcatalogue.ts + screens/CandidateCatalogue.tsx): read-only, whitelisted, exactly the catalogue's entries, no way into the create flow.
// Real catalogue file (Session 3) when present, synthetic fixtures otherwise. No network, no browser, no Pod.
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { DEFAULT_CATALOGUE_FILE, deletedIds, devCatalogue, hideDeleted, mergeViews, projectCatalogue, resolvePreview } from "../devcatalogue.ts";

// hermetic: the dev admin's real state (hidden/uploaded candidates on this PC) must not change what these tests see
process.env.MYTREND_ADMIN_DIR = mkdtempSync(path.join(tmpdir(), "devcat-admin-"));
const frontend = path.resolve(import.meta.dirname, "..");
const real = existsSync(DEFAULT_CATALOGUE_FILE);
const entry = (o: Record<string, unknown> = {}) => ({ id: "x_one", title: "One", description: "d", category: "dance", faces: 1, tier: "production_candidate", sort: 100, target: { width: 1080, height: 1920, fps: 30, max_duration_s: 8 },
  sourcing_brief: { summary: "SECRET BRIEF" }, rights: { status: "needs_source", source: "SECRET SOURCE", licence: "SECRET LICENCE", evidence: "SECRET EVIDENCE", checked_on: null }, file: null,
  validation: { technical: "not_run", faces: "not_run", gpu: "planned" }, release: { status: "candidate", active: false, approved_by: "SECRET PERSON" }, ...o });

// A fake dev server: the plugin registers one middleware; call it with fake request and response objects.
async function request(plugin: any, method: string, url: string) {
  let mw: any; plugin.configureServer({ middlewares: { use: (f: any) => { mw = f; } } });
  const res: any = { statusCode: 0, headers: {} as Record<string, string>, body: "", setHeader(k: string, v: string) { this.headers[k] = v; }, end(b?: string) { this.body += b ?? ""; this.done?.(); }, write(b: any) { this.body += b; }, on() {}, once() {}, emit() {}, removeListener() {} };
  let passed = false;
  await new Promise<void>((resolve) => { res.done = resolve; mw({ method, url }, res, () => { passed = true; resolve(); }); });
  return { passed, status: res.statusCode, headers: res.headers, json: res.body ? JSON.parse(res.body) : null };
}

test("the plugin exists only while serving (never in the production build)", () => { assert.equal(devCatalogue().apply, "serve"); });

test("the real catalogue + the proposed romance file: 24 from Session 3 (5/5/5/5/4, 21 solo, 3 duo) plus 18 proposed romance_kissing (5 solo, 13 duo; three two-person clips re-typed after validation) = 42; all needs-source, not validated, inactive, preview pending", { skip: !real }, async () => {
  const saved = process.env.MYTREND_CATALOGUE_FILE, savedX = process.env.MYTREND_CATALOGUE_EXTRA_DIR; delete process.env.MYTREND_CATALOGUE_FILE; delete process.env.MYTREND_CATALOGUE_EXTRA_DIR;
  try {
    const r = await request(devCatalogue(), "GET", "/__dev/catalogue");
    assert.equal(r.status, 200); const v = r.json;
    assert.equal(v.count, 42); assert.equal(v.templates.length, 42); assert.equal(v.invalid, 0); assert.equal(v.proposed, 18); assert.equal(v.skipped, 0);
    const own = v.templates.filter((t: any) => t.origin === "catalogue"), prop = v.templates.filter((t: any) => t.origin === "proposed");
    assert.equal(own.length, 24); assert.equal(prop.length, 18);
    assert.deepEqual(own.map((t: any) => t.id).sort(), JSON.parse(readFileSync(DEFAULT_CATALOGUE_FILE, "utf8")).templates.map((t: any) => t.id).sort());   // every Session 3 entry, none lost
    assert.ok(prop.every((t: any) => t.category === "romance_kissing" && /^rk_/.test(t.id)));
    const by = (list: any[], k: (t: any) => string) => Object.fromEntries(Object.entries(list.reduce((a: any, t: any) => ((a[k(t)] = (a[k(t)] ?? 0) + 1), a), {})).sort());
    assert.deepEqual(by(own, (t) => t.category), { action_hero_entry: 5, bollywood_movie_scene: 5, dance: 5, dialogue_reaction: 4, trending_reels: 5 });
    assert.deepEqual(by(own, (t) => String(t.faces)), { "1": 21, "2": 3 });
    assert.deepEqual(by(prop, (t) => String(t.faces)), { "1": 5, "2": 13 });
    for (const t of v.templates.filter((t: any) => t.faces === 2)) assert.deepEqual(t.slot_labels, ["Person on the left", "Person on the right"]);
    assert.equal(new Set(v.templates.map((t: any) => t.id)).size, 42);
    for (const t of v.templates) {
      assert.equal(t.rights_status, "needs_source", t.id); assert.equal(t.release.active, false, t.id); assert.equal(t.preview_url, null, t.id);
      assert.notEqual(t.validation.technical, "pass", t.id); assert.equal(t.tier, "production_candidate", t.id);
      assert.doesNotMatch(t.id, /^(mock_|example_|m1_|m2_|m3_)/, t.id);                                           // no private or mock template is in this view
      assert.ok(!["drishyam_solo_01", "duo_couch_talk_1", "m3_ironman_labelled", "solo_closeup_talk_1"].includes(t.id), t.id);
    }
  } finally { if (saved !== undefined) process.env.MYTREND_CATALOGUE_FILE = saved; if (savedX !== undefined) process.env.MYTREND_CATALOGUE_EXTRA_DIR = savedX; }
});

test("the proposed romance file itself: non-explicit by brief, adult performers with releases, every avoid-list excludes explicit content, no rights or file invented", { skip: !existsSync(path.join(frontend, "dev_catalogue", "romance_kissing.json")) }, () => {
  const doc = JSON.parse(readFileSync(path.join(frontend, "dev_catalogue", "romance_kissing.json"), "utf8"));
  assert.equal(doc.templates.length, 18);
  for (const t of doc.templates) {
    assert.equal(t.tier, "production_candidate", t.id); assert.equal(t.release.active, false, t.id); assert.equal(t.release.status, "candidate", t.id); assert.equal(t.file, null, t.id);
    assert.deepEqual(t.rights, { status: "needs_source", source: null, licence: null, evidence: null, checked_on: null }, t.id);
    assert.match(t.id, /^[a-z0-9_]{1,40}$/); assert.ok(t.title.length <= 80 && t.description.length <= 300, t.id);
    assert.match(t.sourcing_brief.avoid, /explicit or sexualised content/, t.id); assert.match(t.sourcing_brief.avoid, /under 18/, t.id); assert.match(t.sourcing_brief.summary, /adult/i, t.id); assert.match(t.sourcing_brief.summary, /signed release/i, t.id);
    assert.match(t.sourcing_brief.summary, /PLACEHOLDER/, t.id);
    if (t.faces === 2) { assert.deepEqual(t.slot_labels, ["Person on the left", "Person on the right"], t.id); assert.match(t.sourcing_brief.avoid, /overlapping/, t.id); } else assert.equal(t.slot_labels, undefined, t.id);
  }
});

test("merging: an extra entry with an id that already exists is skipped (the main catalogue wins), a malformed or unreadable extra file is counted and never breaks the main view", () => {
  const dir = mkdtempSync(path.join(tmpdir(), "devcat-x-")); const file = path.join(dir, "main.json"), extra = path.join(dir, "extra");
  mkdirSync(extra); writeFileSync(file, JSON.stringify({ templates: [entry()] }));
  writeFileSync(path.join(extra, "a.json"), JSON.stringify({ templates: [entry({ id: "x_one", title: "DUPLICATE" }), entry({ id: "x_new", category: "romance_kissing", sort: 5 }), { id: "bad" }] }));
  writeFileSync(path.join(extra, "b.json"), "{ not json"); writeFileSync(path.join(extra, "notes.txt"), "ignored");
  const saved = [process.env.MYTREND_CATALOGUE_FILE, process.env.MYTREND_CATALOGUE_EXTRA_DIR];
  process.env.MYTREND_CATALOGUE_FILE = file; process.env.MYTREND_CATALOGUE_EXTRA_DIR = extra;
  return request(devCatalogue(), "GET", "/__dev/catalogue").then((r) => {
    assert.equal(r.status, 200); const v = r.json;
    assert.deepEqual(v.templates.map((t: any) => [t.id, t.origin, t.title]), [["x_new", "proposed", "One"], ["x_one", "catalogue", "One"]]);   // sorted by `sort`; the duplicate did not replace the original
    assert.deepEqual([v.count, v.proposed, v.skipped], [2, 1, 3]);                                                                             // duplicate + malformed entry + unreadable file
    const m = mergeViews(projectCatalogue({ templates: [entry()] }, "m"), [], 0); assert.deepEqual([m.count, m.proposed, m.skipped], [1, 0, 0]);
  }).finally(() => { for (const [k, v] of [["MYTREND_CATALOGUE_FILE", saved[0]], ["MYTREND_CATALOGUE_EXTRA_DIR", saved[1]]] as const) { if (v === undefined) delete process.env[k]; else process.env[k] = v; } });
});

test("only a whitelist of fields is served: no sourcing brief, rights source, licence, evidence or approver", () => {
  const v = projectCatalogue({ templates: [entry()] }, "x.json");
  const text = JSON.stringify(v);
  assert.doesNotMatch(text, /SECRET|sourcing_brief|evidence|licence|approved_by/);
  assert.deepEqual(Object.keys(v.templates[0]).sort(), ["category", "description", "faces", "id", "origin", "preview_kind", "preview_url", "release", "rights_status", "slot_labels", "sort", "target", "tier", "title", "validation"].sort());
});

test("malformed entries are counted and skipped, a file that is not a catalogue is refused, an entry without a category is still shown", () => {
  const v = projectCatalogue({ templates: [entry(), { id: "bad" }, null, entry({ id: "x_two", faces: 3 }), entry({ id: "x_three", category: undefined })] }, "x.json");
  assert.deepEqual([v.count, v.invalid, v.templates.map((t) => t.id)], [2, 3, ["x_one", "x_three"]]);
  assert.equal(v.templates[1].category, "uncategorised");
  assert.throws(() => projectCatalogue({ nope: true }, "x.json"), /not a catalogue/);
});

test("a missing preview is never invented: preview_url stays null; a real preview file inside the allowed roots is found, anything else is not", () => {
  const dir = mkdtempSync(path.join(tmpdir(), "devcat-")); mkdirSync(path.join(dir, "previews"));
  writeFileSync(path.join(dir, "previews", "a.mp4"), "x"); writeFileSync(path.join(dir, "previews", "a.txt"), "x"); writeFileSync(path.join(dir, "outside.mp4"), "x");
  const inner = path.join(dir, "previews");
  const e = (p: unknown) => ({ file: { preview_file: p } });
  assert.equal(resolvePreview(e("a.mp4"), [inner]), path.join(inner, "a.mp4"));
  assert.equal(resolvePreview(e("a.txt"), [inner]), null);                               // not a preview type
  assert.equal(resolvePreview(e("missing.mp4"), [inner]), null);                         // does not exist
  assert.equal(resolvePreview(e("../outside.mp4"), [inner]), null);                      // traversal out of the root
  assert.equal(resolvePreview(e(path.join(dir, "outside.mp4")), [inner]), null);         // absolute path
  assert.equal(resolvePreview({ file: null }, [inner]), null); assert.equal(resolvePreview({}, [inner]), null);
  assert.equal(projectCatalogue({ templates: [entry()] }, "x").templates[0].preview_url, null);
});

test("the middleware: GET only, 404 for a missing file, 500 for an unreadable one, preview served only for a found asset, other URLs pass through", async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "devcat-")); mkdirSync(path.join(dir, "catalogue")); writeFileSync(path.join(dir, "previews.mp4"), "video-bytes");
  const file = path.join(dir, "catalogue", "catalogue.json");
  const saved = process.env.MYTREND_CATALOGUE_FILE, savedX = process.env.MYTREND_CATALOGUE_EXTRA_DIR;
  try {
    process.env.MYTREND_CATALOGUE_EXTRA_DIR = path.join(dir, "no-extras");                // keep the real proposed file out of these exact-list assertions
    process.env.MYTREND_CATALOGUE_FILE = path.join(dir, "nope.json");
    assert.equal((await request(devCatalogue(), "GET", "/__dev/catalogue")).status, 404);
    writeFileSync(file, "{ not json"); process.env.MYTREND_CATALOGUE_FILE = file;
    const bad = await request(devCatalogue(), "GET", "/__dev/catalogue"); assert.equal(bad.status, 500); assert.match(bad.json.error, /could not be read/);
    writeFileSync(file, JSON.stringify({ templates: [entry(), entry({ id: "x_pv", file: { preview_file: "previews.mp4" } })] }));
    const ok = await request(devCatalogue(), "GET", "/__dev/catalogue"); assert.equal(ok.status, 200); assert.equal(ok.headers["Cache-Control"], "no-store");
    assert.deepEqual(ok.json.templates.map((t: any) => [t.id, t.preview_url, t.preview_kind]), [["x_one", null, null], ["x_pv", "/__dev/catalogue/preview/x_pv", "video"]]);
    assert.equal((await request(devCatalogue(), "POST", "/__dev/catalogue")).status, 405);
    assert.equal((await request(devCatalogue(), "GET", "/__dev/catalogue/preview/x_one")).status, 404);        // no asset: never a placeholder video
    assert.equal((await request(devCatalogue(), "GET", "/__dev/catalogue/preview/..%2F..%2Fetc")).status, 404);
    assert.equal((await request(devCatalogue(), "GET", "/something/else")).passed, true);
  } finally { if (saved === undefined) delete process.env.MYTREND_CATALOGUE_FILE; else process.env.MYTREND_CATALOGUE_FILE = saved; if (savedX === undefined) delete process.env.MYTREND_CATALOGUE_EXTRA_DIR; else process.env.MYTREND_CATALOGUE_EXTRA_DIR = savedX; }
});

test("source guards: a candidate links into the create flow ONLY when a video was uploaded for it through the dev admin (and is therefore in the local gallery); the gallery shows them only in development; the plugin never writes", () => {
  const ui = readFileSync(path.join(frontend, "src", "screens", "CandidateCatalogue.tsx"), "utf8");
  assert.doesNotMatch(ui, /<button[^>]*onClick=\{\(\) => go|createJob|api\./);
  assert.equal((ui.match(/#\/create/g) ?? []).length, 1, "exactly one link into the create flow");
  assert.match(ui, /const openable = !!m\?\.video;/, "a card is openable only when a video was uploaded");
  assert.match(ui, /\.\.\.\(openable \? \{ role: "link"/, "the click/keyboard handlers exist only when openable");
  assert.match(ui, /Preview pending/); assert.match(ui, /Needs source|needs_source/); assert.match(ui, /Not validated/); assert.match(ui, /Inactive/);
  const gallery = readFileSync(path.join(frontend, "src", "screens", "GalleryScreen.tsx"), "utf8");
  assert.match(gallery, /import\.meta\.env\.DEV && <CandidateCatalogue \/>/);
  const plugin = readFileSync(path.join(frontend, "devcatalogue.ts"), "utf8");
  assert.doesNotMatch(plugin, /writeFile|appendFile|unlink|rmSync|copyFile|rename|mkdirSync|child_process|spawn|execSync|execFile|fetch\(/);
});

test("soft-deleted ids (from the dev admin's state.json) are hidden from the candidate list; nothing else changes", () => {
  const view = projectCatalogue({ templates: [entry({ id: "a_one", sort: 1 }), entry({ id: "b_two", sort: 2 })] }, "t");
  assert.equal(hideDeleted(view, new Set()), view);
  const h = hideDeleted(view, new Set(["a_one"]));
  assert.deepEqual(h.templates.map((t) => t.id), ["b_two"]);
  assert.equal(h.count, 1);
  const dir = mkdtempSync(path.join(tmpdir(), "devcat-del-")), old = process.env.MYTREND_ADMIN_DIR;
  try {
    process.env.MYTREND_ADMIN_DIR = dir;
    assert.equal(deletedIds().size, 0, "no state file: nothing hidden");
    writeFileSync(path.join(dir, "state.json"), JSON.stringify({ entries: {}, deleted: ["a_one", 5, "z_x"] }));
    assert.deepEqual([...deletedIds()].sort(), ["a_one", "z_x"]);
    writeFileSync(path.join(dir, "state.json"), "not json");
    assert.equal(deletedIds().size, 0, "unreadable state: nothing hidden");
  } finally { if (old === undefined) delete process.env.MYTREND_ADMIN_DIR; else process.env.MYTREND_ADMIN_DIR = old; }
});
