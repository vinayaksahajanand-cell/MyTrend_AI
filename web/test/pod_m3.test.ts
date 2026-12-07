// The M3 solo test template `m3_ironman_labelled` in its own private set (out/pod_m3, prepared by `scripts/pod_templates_prepare.py --m3`): registered, active and listed ONLY in that private copy,
// restricted-footage classification preserved, served by the API, accepted by the job route with its id, withheld by the production-strict review, and out/pod_session left exactly as it was.
// Real files are only HASHED (the template video, never a photo); synthetic images for the job route; no Pod, no network. Skipped when the set has not been prepared.
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import { Catalog } from "../lib/catalog";
import { setRuntimeForTests } from "../lib/runtime";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const REPO = path.resolve(__dirname, "..", "..");
const M3 = path.join(REPO, "out", "pod_m3"), POD = path.join(REPO, "out", "pod_session");
const REG = path.join(M3, "api_registry.json"), CAT = path.join(M3, "api_catalog.json");
const d = existsSync(REG) && existsSync(CAT) ? describe : describe.skip;
const RESTRICTED = /third.?party|private technical test|technical testing only|not for (public|commercial)|never public/i;
const sha = (f: string) => createHash("sha256").update(readFileSync(f)).digest("hex");
const U = "11111111-1111-4111-8111-111111111111";

d("m3_ironman_labelled (private M3 solo test set)", () => {
  const reg = () => JSON.parse(readFileSync(REG, "utf8")), draft = () => JSON.parse(readFileSync(path.join(REPO, "worker", "templates_gate2a.json"), "utf8")).templates.find((t: { id: string }) => t.id === "m3_ironman_labelled");

  it("the API serves exactly this one template, one person, square 496x496, 4.6 s, titled as a private test, no preview, no slot labels", () => {
    const list = new Catalog(REG, CAT).list();
    expect(list.map((t) => t.id)).toEqual(["m3_ironman_labelled"]);
    expect(list[0]).toMatchObject({ faces: 1, width: 496, height: 496, duration_s: 4.6, preview_url: null });
    expect(list[0].title).toMatch(/^Private test:/); expect(list[0].slot_labels).toBeUndefined(); expect(list[0].description).toContain("Private technical test only");
  });

  it("registered active and listed in the private copy; facts equal the real file's hash and the repository draft (nothing invented); the worker registry agrees with the API registry", () => {
    const e = reg().templates[0], file = path.join(M3, "templates", e.file);
    expect(e.active).toBe(true); expect(sha(file)).toBe(e.sha256); expect(e.sha256).toBe(draft().sha256);
    for (const k of ["frames", "fps", "width", "height", "mask", "label_region", "file"]) expect(e[k], k).toEqual(draft()[k]);
    expect(e.label_region).toEqual([307, 425, 174, 56]);
    const w = JSON.parse(readFileSync(path.join(M3, "registry.json"), "utf8")).templates;
    expect(w.map((t: { id: string }) => t.id)).toEqual(["m3_ironman_labelled"]); expect(w[0]).toEqual(e);
  });

  it("the private/technical-test classification is preserved: the file note and the entry note carry the restriction, the production-strict review withholds it, the development catalog does not list it", () => {
    expect(RESTRICTED.test(reg()._note)).toBe(true); expect(RESTRICTED.test(reg().templates[0].note)).toBe(true);
    const strict = new Catalog(REG, CAT, { strict: true });
    expect(strict.list()).toEqual([]); expect(strict.excluded.map((x) => x.id)).toEqual(["m3_ironman_labelled"]); expect(strict.excluded[0].reasons.some((r) => r.startsWith("rights"))).toBe(true);
    const dev = new Catalog(path.join(REPO, "web", "data", "dev", "registry.json"), path.join(REPO, "web", "data", "dev", "catalog.json")).list().map((t) => t.id);
    expect(dev).not.toContain("m3_ironman_labelled");
  });

  it("the Pod-session settings of this set point at ITS folder (job file, storage, registries) with the loopback notifier and no secret; out/pod_session still has exactly the two first-test templates", () => {
    const env = (f: string) => readFileSync(path.join(M3, f), "utf8");
    expect(env("api.pod.env")).toMatch(/TEMPLATE_REGISTRY_PATH=.*out\/pod_m3\/api_registry\.json/); expect(env("api.pod.env")).toContain("WORKER_NOTIFIER=local-http"); expect(env("api.pod.env")).toMatch(/WORKER_NOTIFY_URL=http:\/\/127\.0\.0\.1:/);
    expect(env("worker.pod.env")).toMatch(/TEMPLATES_JSON=.*out\/pod_m3\/registry\.json/); expect(env("worker.pod.env")).toMatch(/TEMPLATES_ROOT=.*out\/pod_m3\/templates/);
    for (const f of ["api.pod.env", "worker.pod.env"]) expect(env(f)).not.toMatch(/^[A-Z_]*(SECRET|PASSWORD|TOKEN|KEY|DATABASE_URL)[A-Z_]*=/m);        // no secret SETTING (the comment line says "no secrets")
    if (existsSync(path.join(POD, "registry.json"))) expect(JSON.parse(readFileSync(path.join(POD, "registry.json"), "utf8")).templates.map((t: { id: string }) => t.id).sort()).toEqual(["drishyam_solo_01", "duo_couch_talk_1", "kling_solo_01"]);
  });

  describe("the job route with this template", () => {
    let env: TestEnv; let tok: string;
    beforeEach(async () => { env = makeEnv(); env.rt.catalog = new Catalog(REG, CAT); setRuntimeForTests(env.rt); tok = await mint(U); });
    afterEach(() => env.cleanup());
    const post = (files: { photo?: Buffer; photo_2?: Buffer }, f: Record<string, string> = {}) => call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "m3_ironman_labelled", age_confirmed: "true", ...f }, files) });
    it("a solo job with this template id is accepted and the job carries the id; a second photo or a missing 18+ confirmation is refused", async () => {
      const ok = await post({ photo: png(1) }); expect(ok.status).toBe(202); expect(ok.body.job.template_id).toBe("m3_ironman_labelled");
      expect((await post({ photo: png(2), photo_2: png(3) }, { age_confirmed_2: "true" })).status).toBe(400);
      expect((await post({ photo: png(4) }, { age_confirmed: "false" })).status).toBe(422);
    });
    it("a template of another set is not available in this private catalog", async () => {
      expect((await call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form({ template_id: "drishyam_solo_01", age_confirmed: "true" }, { photo: png(5) }) })).status).toBe(404);
    });
  });
});
