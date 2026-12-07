// scripts/local_templates_overlay.py on the REAL registries of this computer: every eligible registered template appears in the API's catalog (the thing the localhost gallery lists),
// the restricted private ones stay withheld by the production-strict review, and no source file is changed. Skipped when Python or the private registries (out/pod_session) are absent.
import { execFile, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { describe, expect, it } from "vitest";
import { Catalog } from "../lib/catalog";

const repo = path.resolve(__dirname, "..", "..");
const sha = (f: string) => createHash("sha256").update(readFileSync(f)).digest("hex");
function findPython(): string | null {
  const tries: [string, string[]][] = process.env.MYTREND_TEST_PYTHON ? [[process.env.MYTREND_TEST_PYTHON, []]] : [["py", ["-3.12"]], ["python3", []], ["python", []]];
  for (const [cmd, pre] of tries) { try { return execFileSync(cmd, [...pre, "-c", "import sys;assert sys.version_info>=(3,9);print(sys.executable)"], { encoding: "utf8", timeout: 20000 }).trim().split("\n").pop()!; } catch { /* next */ } }
  return null;
}
const PY = findPython();
const priv = path.join(repo, "out", "pod_session", "api_registry.json");
const d = PY && existsSync(priv) ? describe : describe.skip;

d("localhost template overlay (real registries)", () => {
  const sources = [path.join(repo, "web", "data", "dev", "registry.json"), path.join(repo, "web", "data", "dev", "catalog.json"), priv, path.join(repo, "out", "pod_session", "api_catalog.json"), path.join(repo, "out", "pod_m3", "api_registry.json"), path.join(repo, "out", "pod_m3", "api_catalog.json")];
  const run = async (out: string, extra: string[] = []) => (await promisify(execFile)(PY!, ["-I", path.join(repo, "scripts", "local_templates_overlay.py"), "--out", out, ...extra], { encoding: "utf8", timeout: 60000 })).stdout;

  it("the overlay exposes the six mock templates AND the private real templates, first the private ones; the sources are untouched", async () => {
    const before = sources.map(sha); const out = mkdtempSync(path.join(tmpdir(), "overlay-"));
    try {
      const text = await run(out);
      expect(text).toContain("10 template(s) in the overlay");
      const cat = new Catalog(path.join(out, "api_registry.json"), path.join(out, "api_catalog.json"));            // the API's own loader and rules (development: not strict)
      const ids = cat.list().map((t) => t.id);
      expect(ids.slice(0, 4).sort()).toEqual(["drishyam_solo_01", "duo_couch_talk_1", "kling_solo_01", "m3_ironman_labelled"]);                           // private real templates first
      expect(ids.slice(4)).toEqual(["mock_solo_1", "mock_solo_2", "mock_duo_1", "mock_fail_no_face", "mock_fail_duo", "mock_fail_service"]);
      const duo = cat.get("duo_couch_talk_1")!, solo = cat.get("drishyam_solo_01")!;
      expect([duo.faces, duo.slot_labels, solo.faces]).toEqual([2, ["Person on the left", "Person on the right"], 1]);
      expect(solo.description).toContain("simulates");                                                           // the localhost run only simulates the result
      expect(readFileSync(path.join(out, "api.templates.env"), "utf8")).toMatch(/^TEMPLATE_REGISTRY_PATH=.*api_registry\.json\r?\nCATALOG_PATH=.*api_catalog\.json/m);
      expect(sources.map(sha)).toEqual(before);                                                                   // nothing it read was changed
    } finally { rmSync(out, { recursive: true, force: true }); }
  }, 60000);

  it("--variants adds the enhancer variants without duplicating drishyam_solo_01", async () => {
    if (!existsSync(path.join(repo, "out", "pod_variants", "api_registry.json"))) return;
    const out = mkdtempSync(path.join(tmpdir(), "overlay-"));
    try {
      await run(out, ["--variants"]);
      const ids = new Catalog(path.join(out, "api_registry.json"), path.join(out, "api_catalog.json")).list().map((t) => t.id);
      expect(ids.filter((i) => i === "drishyam_solo_01").length).toBe(1);
      expect(ids).toEqual(expect.arrayContaining(["drishyam_solo_01_e50", "drishyam_solo_01_e75", "drishyam_solo_01_e100"]));
      expect(ids.length).toBe(13);
    } finally { rmSync(out, { recursive: true, force: true }); }
  }, 60000);

  it("the production-strict review still withholds the restricted private templates (the overlay is for localhost only)", async () => {
    const out = mkdtempSync(path.join(tmpdir(), "overlay-"));
    try {
      await run(out);
      const strict = new Catalog(path.join(out, "api_registry.json"), path.join(out, "api_catalog.json"), { strict: true });
      const ids = strict.list().map((t) => t.id);
      expect(ids).not.toContain("drishyam_solo_01"); expect(ids).not.toContain("duo_couch_talk_1"); expect(ids).not.toContain("m3_ironman_labelled");
      expect(strict.excluded.map((x) => x.id)).toEqual(expect.arrayContaining(["drishyam_solo_01", "duo_couch_talk_1", "m3_ironman_labelled"]));
    } finally { rmSync(out, { recursive: true, force: true }); }
  }, 60000);
});
