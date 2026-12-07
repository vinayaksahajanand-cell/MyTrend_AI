// The two PRIVATE real templates prepared for the first real GPU test (scripts/pod_templates_prepare.py -> out/pod_session/): what the API shows for them, that the production-strict review withholds
// them (third-party footage must never reach users), solo/duo rules at the routes, and that the development catalog with the mock templates is untouched. Skipped when the prepared files are absent.
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import { Catalog } from "../lib/catalog";
import { setRuntimeForTests } from "../lib/runtime";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const REPO = path.resolve(__dirname, "..", "..");
const POD = path.join(REPO, "out", "pod_session");
const REG = path.join(POD, "api_registry.json"), CAT = path.join(POD, "api_catalog.json");
const DEV_REG = path.join(REPO, "web", "data", "dev", "registry.json"), DEV_CAT = path.join(REPO, "web", "data", "dev", "catalog.json");
const d = existsSync(REG) && existsSync(CAT) ? describe : describe.skip;
const U = "11111111-1111-4111-8111-111111111111";

d("private real templates (first GPU test)", () => {
  it("the API lists exactly the two real private templates, with the right faces, slot labels and sizes", () => {
    const list = new Catalog(REG, CAT).list();
    expect(list.map((t) => t.id)).toEqual(["duo_couch_talk_1", "drishyam_solo_01", "kling_solo_01"]);
    const duo = list[0], solo = list[1];
    expect(duo).toMatchObject({ faces: 2, width: 1080, height: 1920, duration_s: 5.8, slot_labels: ["Person on the left", "Person on the right"] });
    expect(solo).toMatchObject({ faces: 1, width: 1080, height: 1920, duration_s: 7.28 });
    expect(solo.slot_labels).toBeUndefined();
    expect(list.every((t) => /^Private test:/.test(t.title))).toBe(true);
  });

  it("the registry facts equal the real files' hashes and the repository drafts (nothing invented)", () => {
    const reg = JSON.parse(readFileSync(REG, "utf8")).templates as { id: string; file: string; sha256: string; frames: number; fps: number; faces?: number; label_region: number[]; active: boolean }[];
    expect(reg.map((t) => t.id).sort()).toEqual(["drishyam_solo_01", "duo_couch_talk_1", "kling_solo_01"]);
    for (const t of reg) {
      const real = createHash("sha256").update(readFileSync(path.join(POD, "templates", t.file))).digest("hex");
      expect(real, t.id).toBe(t.sha256);
      expect(t.label_region, t.id).toEqual([670, 1768, 378, 120]);
      expect(t.active).toBe(true);                                                      // active only in this private copy
    }
    const duoDraft = JSON.parse(readFileSync(path.join(REPO, "templates", "private_test", "duo", "templates_private_duo.json"), "utf8")).templates[0];
    expect(duoDraft.active).toBe(false);                                                 // the repository draft stays inactive
    expect(reg.find((t) => t.id === "duo_couch_talk_1")!.sha256).toBe(duoDraft.sha256);
  });

  it("the production-strict review withholds both (restricted footage can never reach users)", () => {
    const strict = new Catalog(REG, CAT, { strict: true });
    expect(strict.list()).toEqual([]);
    expect(strict.excluded.map((x) => x.id).sort()).toEqual(["drishyam_solo_01", "duo_couch_talk_1", "kling_solo_01"]);
    expect(strict.excluded.every((x) => x.reasons.some((r) => r.startsWith("rights")))).toBe(true);
  });

  it("the development catalog still lists the mock templates and none of the private ones", () => {
    const ids = new Catalog(DEV_REG, DEV_CAT).list().map((t) => t.id);
    expect(ids).toEqual(expect.arrayContaining(["mock_solo_1", "mock_solo_2", "mock_duo_1"]));
    expect(ids).not.toContain("duo_couch_talk_1"); expect(ids).not.toContain("drishyam_solo_01");
  });

  describe("solo / duo rules at the job route with the real templates", () => {
    let env: TestEnv; let tok: string;
    beforeEach(async () => { env = makeEnv(); env.rt.catalog = new Catalog(REG, CAT); setRuntimeForTests(env.rt); tok = await mint(U); });
    afterEach(() => env.cleanup());
    const post = (tpl: string, files: { photo?: Buffer; photo_2?: Buffer }, f: Record<string, string> = {}) =>
      call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: tpl, age_confirmed: "true", ...f }, files) });

    it("a solo job takes one photo; a second photo is refused", async () => {
      expect((await post("drishyam_solo_01", { photo: png(1) })).status).toBe(202);
      expect((await post("drishyam_solo_01", { photo: png(2), photo_2: png(3) }, { age_confirmed_2: "true" })).status).toBe(400);
    });
    it("a duo job needs two different photos and two 18+ confirmations", async () => {
      expect((await post("duo_couch_talk_1", { photo: png(4) })).status).toBe(400);
      expect((await post("duo_couch_talk_1", { photo: png(5), photo_2: png(6) })).status).toBe(422);                         // second 18+ confirmation missing
      expect((await post("duo_couch_talk_1", { photo: png(7), photo_2: png(7) }, { age_confirmed_2: "true" })).status).toBe(422);   // the same photo twice (SAME_PHOTO)
      expect((await post("duo_couch_talk_1", { photo: png(8), photo_2: png(9) }, { age_confirmed_2: "true" })).status).toBe(202);
    });
    it("a mock template is not available in this private catalog", async () => {
      expect((await post("mock_solo_1", { photo: png(10) })).status).toBe(404);
    });
  });
});
