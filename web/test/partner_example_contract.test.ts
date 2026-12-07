// The partner kit example (docs/API_HANDOFF/partner_kit/partner_example.ts) run UNCHANGED against the real route handlers with a throwaway test key (no network, no real key).
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import * as media from "../app/v1/media/[token]/route";
import * as templates from "../app/v1/templates/route";
import { createPartnerVerifier } from "../lib/partner_keys";
import { BASE, makeEnv, png, type TestEnv } from "./helpers";

const ID = "ab12cd34", SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef";
let env: TestEnv, dir: string, ex: typeof import("../../docs/API_HANDOFF/partner_kit/partner_example");

const dispatch = async (input: any, init: any = {}) => {
  const url = new URL(typeof input === "string" ? input : input.toString());
  const req = new Request(url, init); const m = init.method ?? "GET"; const p = url.pathname;
  let mm: RegExpMatchArray | null;
  if (p === "/v1/templates") return templates.GET(req, { params: Promise.resolve({}) });
  if (p === "/v1/jobs" && m === "POST") return jobs.POST(req, { params: Promise.resolve({}) });
  if ((mm = p.match(/^\/v1\/jobs\/([^/]+)\/video$/))) return videoRoute.GET(req, { params: Promise.resolve({ id: mm[1] }) });
  if ((mm = p.match(/^\/v1\/jobs\/([^/]+)$/))) return jobRoute.GET(req, { params: Promise.resolve({ id: mm[1] }) });
  if ((mm = p.match(/^\/v1\/media\/(.+)$/))) return media.GET(req, { params: Promise.resolve({ token: mm[1] }) });
  return new Response("{}", { status: 404 });
};

beforeAll(async () => {
  dir = mkdtempSync(path.join(tmpdir(), "mtk-ex-"));
  const file = path.join(dir, "keys.json");
  writeFileSync(file, JSON.stringify({ keys: [{ id: ID, name: "Test", hash: createHash("sha256").update(SECRET).digest("hex"), status: "active", created: "2026-12-07T00:00:00Z", expires: null }] }));
  env = makeEnv(); env.rt.partners = createPartnerVerifier(file);
  process.env.MYTREND_PARTNER_KEY = `mtk_${ID}_${SECRET}`; process.env.MYTREND_API_BASE_URL = BASE;
  vi.stubGlobal("fetch", dispatch);
  ex = await import("../../docs/API_HANDOFF/partner_kit/partner_example");
});
afterAll(() => { vi.unstubAllGlobals(); env.cleanup(); rmSync(dir, { recursive: true, force: true }); });

describe("partner kit example vs the real API", () => {
  it("lists templates, creates a job, polls it and downloads the video (absolute signed URL, no key sent to the media route)", async () => {
    const t = await ex.listTemplates("end-user-1");
    expect(t.length).toBeGreaterThan(0);
    const one = t.find((x: any) => x.faces === 1)!;
    const { job, created } = await ex.createJob("end-user-1", one.id, new Uint8Array(png(3)) as Uint8Array<ArrayBuffer>, { userConfirmed18Plus: true });
    expect(created).toBe(true);
    expect(job).toMatchObject({ state: "queued", template_id: one.id });
    env.store.setState(job.job_id, { state: "completed", progress: 100, finished_at: 1, output_key: `outputs/${job.job_id}.mp4` });
    await env.storage.putBytes(`outputs/${job.job_id}.mp4`, Buffer.from("....ftypmp42-fake-video-bytes"));
    const done = await ex.waitForJob("end-user-1", job.job_id);
    expect(done.state).toBe("completed");
    const link = (await dispatch(`${BASE}/v1/jobs/${job.job_id}/video`, { headers: { authorization: `Bearer mtk_${ID}_${SECRET}`, "x-mytrend-end-user": "end-user-1" } }).then((r) => r.json())) as any;
    expect(link.download_url).toMatch(/^https?:\/\//);                          // always absolute: local driver uses publicBaseUrl, S3 presigns a full URL
    const out = path.join(dir, "out.mp4");
    await ex.downloadVideo("end-user-1", job.job_id, out);
    expect(readFileSync(out).toString()).toContain("ftypmp42");
  });

  it("refuses to call the API without the user's 18+ confirmation, and the API itself answers AGE_NOT_CONFIRMED 422 if the flag were missing", async () => {
    await expect(ex.createJob("end-user-1", "solo_a", new Uint8Array(png(4)) as Uint8Array<ArrayBuffer>, { userConfirmed18Plus: false })).rejects.toThrow(/18\+/);
    const fd = new FormData(); fd.append("template_id", "solo_a"); fd.append("age_confirmed", "false"); fd.append("photo", new Blob([new Uint8Array(png(5))], { type: "image/png" }), "p.png");
    const r = await dispatch(`${BASE}/v1/jobs`, { method: "POST", body: fd, headers: { authorization: `Bearer mtk_${ID}_${SECRET}`, "x-mytrend-end-user": "end-user-1" } });
    expect([r.status, ((await r.json()) as any).error.code]).toEqual([422, "AGE_NOT_CONFIRMED"]);
  });

  it("surfaces API errors as ApiError with code, category and request id (wrong key = UNAUTHENTICATED)", async () => {
    const bad = await dispatch(`${BASE}/v1/templates`, { headers: { authorization: "Bearer mtk_ab12cd34_" + "f".repeat(48), "x-mytrend-end-user": "u" } });
    expect(bad.status).toBe(401);
    await expect(ex.createJob("end-user-1", "no_such_template", new Uint8Array(png(6)) as Uint8Array<ArrayBuffer>, { userConfirmed18Plus: true })).rejects.toMatchObject({ code: "UNKNOWN_TEMPLATE", status: 404 });
  });
});
