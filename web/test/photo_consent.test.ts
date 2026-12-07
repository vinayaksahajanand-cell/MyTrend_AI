// Production MVP consent declaration (API half): with a consent wording configured, a job needs the 18+ confirmation AND the "I own this face / have permission" confirmation
// for every person, and the API stores one record per person (photo SHA-256 + wording id) with the job. Without a wording configured (development) nothing changes.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as jobs from "../app/v1/jobs/route";
import { photoSha } from "../lib/jobs";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
let env: TestEnv; let tok: string;
beforeEach(async () => { env = makeEnv(); tok = await mint(U1); });
afterEach(() => env.cleanup());

const submit = (fields: Record<string, string>, files: { photo?: Buffer; photo_2?: Buffer }) => call(jobs.POST, "POST", "/v1/jobs", { token: tok, body: form(fields, files, []) });
const code = (r: { body: any }) => r.body?.error?.code;
const recordsOf = (r: { body: any }) => (env.store as any).consents.get(r.body.job.job_id);

describe("consent declaration with a wording configured", () => {
  beforeEach(() => { env.rt.consentWording = "approved-v1"; });

  it("single person: refuses without the ownership/permission confirmation, stores the record with it", async () => {
    const a = png(1);
    const none = await submit({ template_id: "solo_a", age_confirmed: "true" }, { photo: a });
    expect([none.status, code(none)]).toEqual([422, "CONSENT_NOT_CONFIRMED"]);
    const falsy = await submit({ template_id: "solo_a", age_confirmed: "true", rights_confirmed: "false" }, { photo: a });
    expect(code(falsy)).toBe("CONSENT_NOT_CONFIRMED");
    const ok = await submit({ template_id: "solo_a", age_confirmed: "true", rights_confirmed: "true" }, { photo: a });
    expect(ok.status).toBe(202);
    expect(recordsOf(ok)).toEqual([{ slot: 1, photoSha256: photoSha(a), wordingVersion: "approved-v1" }]);
  });

  it("the 18+ confirmation is still checked first and cannot be replaced by the ownership one", async () => {
    const r = await submit({ template_id: "solo_a", rights_confirmed: "true" }, { photo: png(2) });
    expect(code(r)).toBe("AGE_NOT_CONFIRMED");
  });

  it("two people: both ownership confirmations are required, one record per photo in slot order", async () => {
    const a = png(3), b = png(4);
    const base = { template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" };
    expect(code(await submit({ ...base, rights_confirmed: "true" }, { photo: a, photo_2: b }))).toBe("CONSENT_NOT_CONFIRMED");               // second missing
    expect(code(await submit({ ...base, rights_confirmed_2: "true" }, { photo: a, photo_2: b }))).toBe("CONSENT_NOT_CONFIRMED");             // first missing
    const ok = await submit({ ...base, rights_confirmed: "true", rights_confirmed_2: "true" }, { photo: a, photo_2: b });
    expect(ok.status).toBe(202);
    expect(recordsOf(ok)).toEqual([{ slot: 1, photoSha256: photoSha(a), wordingVersion: "approved-v1" }, { slot: 2, photoSha256: photoSha(b), wordingVersion: "approved-v1" }]);
  });

  it("a refused request stores no job and no upload", async () => {
    await submit({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(5) });
    expect((await call(jobs.GET, "GET", "/v1/jobs", { token: tok })).body.jobs).toEqual([]);
  });
});

describe("development (no wording configured)", () => {
  it("behaves as before: no ownership field needed, no record stored", async () => {
    const r = await submit({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(6) });
    expect(r.status).toBe(202);
    expect(recordsOf(r)).toBeUndefined();
  });
});
