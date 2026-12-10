// Behaviour of the REAL route handlers (app/v1/**) with injected fakes: in-memory job store, folder storage, real JWT verification.
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as catchAll from "../app/v1/[...path]/route";
import * as health from "../app/v1/health/route";
import * as jobRoute from "../app/v1/jobs/[id]/route";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import * as media from "../app/v1/media/[token]/route";
import * as templateRoute from "../app/v1/templates/[id]/route";
import * as templates from "../app/v1/templates/route";
import { setRuntimeForTests } from "../lib/runtime";
import { LIMITS } from "../lib/validation";
import { call, form, jpeg, makeEnv, mint, png, type TestEnv } from "./helpers";

const U1 = "11111111-1111-4111-8111-111111111111";
const U2 = "22222222-2222-4222-8222-222222222222";
let env: TestEnv;
let t1: string, t2: string;
beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); t2 = await mint(U2); });
afterEach(() => { env.cleanup(); vi.restoreAllMocks(); });

const submit = (token: string | null, fields: Record<string, string>, files: { photo?: Buffer; photo_2?: Buffer } = {}, extra: [string, string | Buffer][] = [], headers: Record<string, string> = {}) =>
  call(jobs.POST, "POST", "/v1/jobs", { token, body: form(fields, files, extra), headers });
const solo = (seed = 1) => submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo: png(seed) });
const duo = (a = png(1), b = png(2), token = t1) => submit(token, { template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: a, photo_2: b });
const get = (id: string, token = t1) => call(jobRoute.GET, "GET", `/v1/jobs/${id}`, { token, params: { id } });
const uploads = () => { try { return readdirSync(path.join(env.dir, "storage", "uploads")).filter((f) => !f.startsWith(".")); } catch { return []; } };
const code = (r: { body: any }) => r.body?.error?.code;

describe("authentication on every protected route", () => {
  it("answers 401 with the JSON envelope and a fixed message, whatever the reason", async () => {
    const bad = [null, "garbage", await mint(U1, {}, { secret: "another-secret-another-secret-another-secret!!" }), await mint(U1, {}, { exp: Math.floor(Date.now() / 1000) - 60 })];
    const id = "a".repeat(24);
    for (const tok of bad) {
      for (const r of [await call(templates.GET, "GET", "/v1/templates", { token: tok }), await call(templateRoute.GET, "GET", "/v1/templates/solo_a", { token: tok, params: { id: "solo_a" } }),
                       await call(jobs.GET, "GET", "/v1/jobs", { token: tok }), await submit(tok, { template_id: "solo_a", age_confirmed: "true" }, { photo: png() }),
                       await get(id, tok as string), await call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token: tok, params: { id } })]) {
        expect(r.status).toBe(401);
        expect(r.body).toEqual({ error: { code: "UNAUTHENTICATED", message: "Please sign in again.", category: "service" } });
      }
    }
  });
  it("does not read an upload body for an unauthenticated request", async () => {
    let pulled = 0;
    const stream = new ReadableStream({ pull(c) { pulled++; c.enqueue(new Uint8Array(1024)); if (pulled > 50) c.close(); } });
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: null, body: stream, headers: { "content-type": "multipart/form-data; boundary=x" } });
    expect(r.status).toBe(401);
    expect(pulled).toBeLessThan(5);
  });
  it("health needs no token, and reports 503 without details when the database is down", async () => {
    expect((await call(health.GET, "GET", "/v1/health")).body).toEqual({ status: "ok" });
    env.store.ping = async () => false;
    const r = await call(health.GET, "GET", "/v1/health");
    expect([r.status, r.body]).toEqual([503, { status: "unavailable" }]);
  });
  it("an unknown route is a JSON 404 for every method", async () => {
    for (const [h, m] of [[catchAll.GET, "GET"], [catchAll.POST, "POST"], [catchAll.PUT, "PUT"], [catchAll.DELETE, "DELETE"]] as const) {
      const r = await call(h, m, "/v1/nothing/here");
      expect([r.status, code(r)]).toEqual([404, "NOT_FOUND"]);
    }
  });
  it("without any runtime configuration every route answers 503 SERVICE_UNAVAILABLE (fail closed, no details)", async () => {
    setRuntimeForTests(null);
    const saved = { ...process.env };
    for (const k of Object.keys(process.env)) if (/^(AUTH_|DATABASE_URL|STORAGE_|S3_|LOCAL_|TEMPLATE_|CATALOG_|API_|PUBLIC_|MEDIA_)/.test(k)) delete process.env[k];
    try {
      const r = await call(templates.GET, "GET", "/v1/templates", { token: t1 });
      expect([r.status, code(r)]).toEqual([503, "SERVICE_UNAVAILABLE"]);
      expect(r.text).not.toMatch(/AUTH_|configuration|ISSUER/);
    } finally { Object.assign(process.env, saved); }
  });
});

describe("templates", () => {
  it("lists the catalog and one template; hidden, inactive and unknown ids are the same 404", async () => {
    const l = await call(templates.GET, "GET", "/v1/templates", { token: t1 });
    expect(l.status).toBe(200);
    expect(l.body.templates.map((t: any) => [t.id, t.faces])).toEqual([["solo_a", 1], ["solo_b", 1], ["duo_a", 2]]);
    expect((await call(templateRoute.GET, "GET", "/x", { token: t1, params: { id: "duo_a" } })).body.slot_labels).toEqual(["Person on the left", "Person on the right"]);
    for (const id of ["hidden_x", "off_y", "nope", "../etc"]) {
      const r = await call(templateRoute.GET, "GET", "/x", { token: t1, params: { id } });
      expect([r.status, code(r)], id).toEqual([404, "UNKNOWN_TEMPLATE"]);
    }
  });
});

describe("submitting a one-person job", () => {
  it("returns 202 with exactly the contract's fields, stores the photo privately under the worker's key, and leaks nothing internal", async () => {
    const photo = png(7);
    const r = await submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo });
    expect(r.status).toBe(202);
    expect(r.body.created).toBe(true);
    const j = r.body.job;
    expect(Object.keys(j).sort()).toEqual(["created_at", "finished_at", "job_id", "message", "progress", "state", "template_id"]);
    expect([j.state, j.progress, j.message, j.template_id, j.finished_at]).toEqual(["queued", 0, "Your video is waiting in line.", "solo_a", null]);
    expect(j.job_id).toMatch(/^[0-9a-f]{24}$/);
    expect(uploads()).toEqual([`${j.job_id}.png`]);
    expect(readFileSync(path.join(env.dir, "storage", "uploads", `${j.job_id}.png`)).equals(photo)).toBe(true);
    expect(r.text).not.toMatch(/uploads\/|input_key|user_id|idem|output_key|storage/);
    expect(r.headers.get("cache-control")).toBe("no-store");
  });
  it("stores a JPEG as .jpg", async () => {
    const r = await submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo: jpeg(640, 480) });
    expect(r.status).toBe(202);
    expect(uploads()).toEqual([`${r.body.job.job_id}.jpg`]);
  });
  it("the same request again returns the SAME job with 200 and created:false, and keeps only one stored photo", async () => {
    const a = await solo(5), b = await solo(5);
    expect([a.status, b.status, b.body.created]).toEqual([202, 200, false]);
    expect(b.body.job.job_id).toBe(a.body.job.job_id);
    expect(uploads()).toEqual([`${a.body.job.job_id}.png`]);
  });
  it("the 18+ confirmation must be exactly the text true, and is checked before the template", async () => {
    for (const v of ["false", "True", "TRUE", "1", "yes", "", " "]) {
      const r = await submit(t1, { template_id: "solo_a", age_confirmed: v }, { photo: png() });
      expect([r.status, code(r)], v).toEqual([422, "AGE_NOT_CONFIRMED"]);
    }
    expect(code(await submit(t1, { template_id: "solo_a" }, { photo: png() }))).toBe("AGE_NOT_CONFIRMED");
    expect(code(await submit(t1, { template_id: "nope", age_confirmed: "false" }, { photo: png() }))).toBe("AGE_NOT_CONFIRMED");     // same precedence as worker/service.py
    expect(uploads()).toEqual([]);
  });
  it("refuses unknown, hidden, inactive and missing templates (404) and stores nothing", async () => {
    for (const id of ["nope", "hidden_x", "off_y", ""]) {
      const r = await submit(t1, { template_id: id, age_confirmed: "true" }, { photo: png() });
      expect([r.status, code(r)], id).toEqual([404, "UNKNOWN_TEMPLATE"]);
    }
    expect(code(await submit(t1, { age_confirmed: "true" }, { photo: png() }))).toBe("UNKNOWN_TEMPLATE");
    expect(uploads()).toEqual([]);
  });
  it("refuses a missing photo, and a second photo or second confirmation on a one-person template (400)", async () => {
    expect([(await submit(t1, { template_id: "solo_a", age_confirmed: "true" })).status]).toEqual([400]);
    for (const r of [await submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo: png(1), photo_2: png(2) }), await submit(t1, { template_id: "solo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(1) })]) {
      expect([r.status, code(r)]).toEqual([400, "INVALID_REQUEST"]);
    }
    expect(uploads()).toEqual([]);
  });
  it("applies the worker's image rules: type, damaged file, pixel size, file size", async () => {
    const cases: [string, Buffer, number, string][] = [
      ["gif", Buffer.from("GIF89a" + "\0".repeat(100), "latin1"), 422, "UNSUPPORTED_TYPE"], ["text", Buffer.from("not an image at all".repeat(5)), 422, "UNSUPPORTED_TYPE"],
      ["truncated jpeg", Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0, 16, ...Buffer.from("JFIF\0\x01\x01\0\0\x01\0\x01\0\0", "latin1")]), 422, "BAD_IMAGE"],
      ["100px png", png(0, 100, 100), 422, "IMAGE_DIMENSIONS"], ["5000px jpeg", jpeg(5000, 300), 422, "IMAGE_DIMENSIONS"],
      ["11 MB jpeg", jpeg(400, 400, 11 * 1024 * 1024), 413, "IMAGE_TOO_LARGE"],
    ];
    for (const [name, buf, status, c] of cases) {
      const r = await submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo: buf });
      expect([r.status, code(r)], name).toEqual([status, c]);
    }
    expect(uploads()).toEqual([]);
  });
  it("answers errors with the fixed user-safe message and a category", async () => {
    const r = await submit(t1, { template_id: "solo_a", age_confirmed: "no" }, { photo: png() });
    expect(r.body).toEqual({ error: { code: "AGE_NOT_CONFIRMED", message: "Please confirm that you are 18 or older and that the photo shows you.", category: "photo" } });
  });
});

describe("the per-user job cap", () => {
  it("allows 2 active jobs, refuses the 3rd with 429, frees a slot when one completes, and never affects another user", async () => {
    const a = await solo(11), b = await solo(12);
    expect([a.status, b.status]).toEqual([202, 202]);
    const c = await solo(13);
    expect([c.status, code(c)]).toEqual([429, "TOO_MANY_JOBS"]);
    expect(uploads().length).toBe(2);                                                  // the refused request left no photo behind
    expect((await submit(t2, { template_id: "solo_a", age_confirmed: "true" }, { photo: png(13) })).status).toBe(202);
    env.store.setState(a.body.job.job_id, { state: "completed", progress: 100, output_key: `outputs/${a.body.job.job_id}.mp4`, finished_at: 1 });
    expect((await solo(13)).status).toBe(202);
  });
  it("holds under concurrent submissions of the same user", async () => {
    const rs = await Promise.all([21, 22, 23, 24, 25].map((s) => solo(s)));
    expect(rs.filter((r) => r.status === 202).length).toBeLessThanOrEqual(LIMITS.maxActivePerUser + 0);
  });
});

describe("submitting a two-person job", () => {
  it("needs two different photos and two confirmations; stores both under the worker's keys", async () => {
    const r = await duo();
    expect([r.status, r.body.job.template_id]).toEqual([202, "duo_a"]);
    const id = r.body.job.job_id;
    expect(uploads().sort()).toEqual([`${id}.png`, `${id}_2.png`]);
    expect(code(await submit(t1, { template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "true" }, { photo: png(31) }))).toBe("INVALID_REQUEST");                  // no second photo
    expect(code(await submit(t1, { template_id: "duo_a", age_confirmed: "true" }, { photo: png(32), photo_2: png(33) }))).toBe("AGE_NOT_CONFIRMED");                     // no second confirmation
    expect(code(await submit(t1, { template_id: "duo_a", age_confirmed: "true", age_confirmed_2: "false" }, { photo: png(34), photo_2: png(35) }))).toBe("AGE_NOT_CONFIRMED");
  });
  it("refuses identical photos (SAME_PHOTO), validates the second photo too, and treats swapped photos as a different job", async () => {
    const p = png(41);
    const same = await duo(p, p);
    expect([same.status, code(same)]).toEqual([422, "SAME_PHOTO"]);
    expect(code(await duo(png(42), Buffer.from("GIF89a" + "\0".repeat(50), "latin1")))).toBe("UNSUPPORTED_TYPE");
    expect(code(await duo(png(43), png(0, 100, 100)))).toBe("IMAGE_DIMENSIONS");
    const a = png(44), b = png(45);
    const j1 = (await duo(a, b)).body.job.job_id;
    const swapped = await duo(b, a, t1);
    expect([swapped.status, swapped.body.job.job_id === j1]).toEqual([202, false]);
    const dup = await duo(a, b, t1);
    expect([dup.status, dup.body.created, dup.body.job.job_id]).toEqual([200, false, j1]);                       // idempotent even at the job cap: the existing job is returned
  });
});

describe("strict multipart parsing and body limits", () => {
  it("rejects unknown fields, repeated fields, a file in a text field and text in a file field", async () => {
    const base = { template_id: "solo_a", age_confirmed: "true" };
    expect(code(await submit(t1, base, { photo: png() }, [["surprise", "x"]]))).toBe("INVALID_REQUEST");
    expect(code(await submit(t1, base, { photo: png() }, [["template_id", "solo_b"]]))).toBe("INVALID_REQUEST");
    expect(code(await submit(t1, base, { photo: png() }, [["age_confirmed_2", Buffer.from("true")]]))).toBe("INVALID_REQUEST");
    expect(code(await submit(t1, { ...base }, {}, [["photo", "i am text"]]))).toBe("INVALID_REQUEST");
    expect(uploads()).toEqual([]);
  });
  it("answers 415 for a body that is not multipart/form-data", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: JSON.stringify({ template_id: "solo_a" }), headers: { "content-type": "application/json" } });
    expect([r.status, code(r)]).toEqual([415, "INVALID_REQUEST"]);
  });
  it("stops reading a body that exceeds the limit, even when Content-Length is missing or lies", async () => {
    let pulled = 0;
    const stream = new ReadableStream({ pull(c) { pulled++; c.enqueue(new Uint8Array(1024 * 1024)); } });          // never ends
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: stream, headers: { "content-type": "multipart/form-data; boundary=zzz" } });
    expect([r.status, code(r)]).toEqual([413, "IMAGE_TOO_LARGE"]);
    expect(pulled).toBeLessThan(40);                                                                               // about 25 MB, then it stopped
    const big = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: "x", headers: { "content-type": "multipart/form-data; boundary=zzz", "content-length": String(LIMITS.maxBodyBytes + 1) } });
    expect([big.status, code(big)]).toEqual([413, "IMAGE_TOO_LARGE"]);
  });
  it("a corrupt multipart body is a clean 400", async () => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: "--zzz\r\nthis is not a valid part", headers: { "content-type": "multipart/form-data; boundary=zzz" } });
    expect([r.status, code(r)]).toEqual([400, "INVALID_REQUEST"]);
  });
});

describe("cleanup when something fails (no orphan photos)", () => {
  it("a storage failure is 503 STORAGE_ERROR, leaves no job row, and removes a first photo already stored", async () => {
    const orig = env.storage.putBytes.bind(env.storage); let n = 0;
    env.storage.putBytes = async (k, d) => { if (++n === 2) throw new Error("disk full"); return orig(k, d); };
    const r = await duo();
    expect([r.status, code(r)]).toEqual([503, "STORAGE_ERROR"]);
    expect(uploads()).toEqual([]);
    expect(env.store.rows.size).toBe(0);
  });
  it("a failing job store removes the stored photos and answers 500 without leaking the cause", async () => {
    env.store.create = async () => { throw new Error("connection string postgres://secret-host/db is wrong"); };
    const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const r = await solo(51);
    expect([r.status, code(r)]).toEqual([500, "INTERNAL"]);
    expect(r.text).not.toMatch(/postgres|secret-host|connection/);
    expect(JSON.stringify(spy.mock.calls)).not.toMatch(/postgres|secret-host|connection/);                       // logs carry the error class name only
    expect(uploads()).toEqual([]);
  });
});

describe("retrying after a failure", () => {
  it("a failed job does not block the same request: submitting the same photo again creates a NEW job", async () => {
    const a = await solo(91);
    env.store.setState(a.body.job.job_id, { state: "failed", error_code: "TIMEOUT", finished_at: 1 });
    const b = await solo(91);
    expect([b.status, b.body.created, b.body.job.job_id === a.body.job.job_id]).toEqual([202, true, false]);
  });
});

describe("job status", () => {
  it("shows every state with the worker's messages; failures carry the category and can_retry", async () => {
    const id = (await solo(61)).body.job.job_id;
    expect((await get(id)).body).toMatchObject({ job_id: id, state: "queued", progress: 0, message: "Your video is waiting in line." });
    env.store.setState(id, { state: "processing", progress: 40 });
    expect((await get(id)).body).toMatchObject({ state: "processing", progress: 40, message: "Creating your video." });
    env.store.setState(id, { state: "completed", progress: 100, finished_at: 99.5, output_key: `outputs/${id}.mp4` });
    expect((await get(id)).body).toMatchObject({ state: "completed", progress: 100, message: "Your video is ready.", finished_at: 99.5 });
    env.store.setState(id, { state: "failed", error_code: "NO_FACE_2", finished_at: 100 });
    const f = (await get(id)).body;
    expect(f).toMatchObject({ state: "failed", category: "photo", can_retry: true, message: "We couldn't find a clear face in the second photo. Please try a front-facing photo with good light." });
    expect(JSON.stringify(f)).not.toMatch(/NO_FACE_2|output_key|error_code/);                                       // raw codes never reach the app
  });
  it("another user's job, an unknown id and a malformed id are all the same 404", async () => {
    const id = (await solo(62)).body.job.job_id;
    for (const r of [await get(id, t2), await get("0".repeat(24)), await get("not-an-id"), await get("../../etc")]) expect([r.status, code(r)]).toEqual([404, "NOT_FOUND"]);
  });
});

describe("history", () => {
  const seedJobs = async (n: number, token = t1, user = U1) => {
    const ids: string[] = [];
    for (let i = 0; i < n; i++) {
      const id = (await submit(token, { template_id: "solo_a", age_confirmed: "true" }, { photo: png(100 + i + (user === U2 ? 50 : 0)) })).body.job.job_id as string;
      env.store.setState(id, { state: "completed", progress: 100, finished_at: 1, output_key: `outputs/${id}.mp4`, created_at: 1_000 + i + (user === U2 ? 0.5 : 0) });
      ids.push(id);
    }
    return ids;
  };
  const list = (q = "", token = t1) => call(jobs.GET, "GET", `/v1/jobs${q}`, { token });
  it("lists only my jobs, newest first, with a cursor that walks every page exactly once", async () => {
    const mine = await seedJobs(5); const theirs = await seedJobs(2, t2, U2);
    const seen: string[] = []; let cursor: string | null = null;
    do {
      const r: any = await list(`?limit=2${cursor ? "&cursor=" + encodeURIComponent(cursor) : ""}`);
      expect(r.status).toBe(200);
      seen.push(...r.body.jobs.map((j: any) => j.job_id)); cursor = r.body.next_cursor;
    } while (cursor);
    expect(seen).toEqual([...mine].reverse());
    expect(seen.some((id) => theirs.includes(id))).toBe(false);
    expect((await list("", t2)).body.jobs.map((j: any) => j.job_id)).toEqual([...theirs].reverse());
  });
  it("an empty history is an empty list; limits and cursors are validated", async () => {
    expect((await list()).body).toEqual({ jobs: [], next_cursor: null });
    for (const q of ["?limit=0", "?limit=51", "?limit=abc", "?limit=1.5", "?limit=-1", "?cursor=", "?cursor=" + "a".repeat(201), "?cursor=!!notbase64!!", "?cursor=" + Buffer.from('["x","y"]').toString("base64url")]) {
      const r = await list(q);
      expect([r.status, code(r)], q).toEqual([400, "INVALID_REQUEST"]);
    }
  });
  it("a forged cursor cannot reveal another user's job", async () => {
    const theirs = await seedJobs(3, t2, U2);
    const forged = Buffer.from(JSON.stringify([9999999, theirs[2]])).toString("base64url");
    const r = await list(`?cursor=${forged}`);
    expect(r.status).toBe(200);
    expect(r.body.jobs).toEqual([]);
  });
});

describe("secure video download", () => {
  const completed = async (withFile = true) => {
    const id = (await solo(Math.floor(Math.random() * 200))).body.job.job_id as string;
    env.store.setState(id, { state: "completed", progress: 100, finished_at: 1, output_key: `outputs/${id}.mp4` });
    if (withFile) await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("....ftypmp42-fake-video-bytes-0123456789"));
    return id;
  };
  const link = (id: string, token = t1) => call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token, params: { id } });
  const download = (url: string, headers: Record<string, string> = {}) => { const token = url.split("/v1/media/")[1]; return call(media.GET, "GET", `/v1/media/${token}`, { headers, params: { token } }); };

  it("is 409 JOB_NOT_COMPLETED while the job runs, and says so when it failed", async () => {
    const id = (await solo(71)).body.job.job_id;
    expect([(await link(id)).status, code(await link(id))]).toEqual([409, "JOB_NOT_COMPLETED"]);
    env.store.setState(id, { state: "failed", error_code: "TIMEOUT", finished_at: 1 });
    const r = await link(id);
    expect([r.status, r.body.error.message]).toEqual([409, "This job failed; there is no video."]);
  });
  it("gives the owner a short-lived link that downloads the video, and range requests work", async () => {
    const id = await completed();
    const r = await link(id);
    expect(r.status).toBe(200);
    expect(r.body.content_type).toBe("video/mp4");
    expect(r.body.expires_at).toBeGreaterThan(Date.now() / 1000);
    expect(r.body.expires_at).toBeLessThanOrEqual(Date.now() / 1000 + 601);
    const d = await download(r.body.download_url);
    expect([d.status, d.headers.get("content-type")]).toEqual([200, "video/mp4"]);
    expect(d.text).toContain("fake-video-bytes");
    expect(d.headers.get("content-disposition")).toContain(`mytrend-${id}.mp4`);
    const part = await download(r.body.download_url, { range: "bytes=4-11" });
    expect([part.status, part.text, part.headers.get("content-range")]).toEqual([206, "ftypmp42", "bytes 4-11/40"]);
    expect((await download(r.body.download_url, { range: "bytes=9999-" })).status).toBe(416);
  });
  it("another user gets 404, never a link", async () => {
    const id = await completed();
    const r = await link(id, t2);
    expect([r.status, code(r), r.text.includes("media")]).toEqual([404, "NOT_FOUND", false]);
  });
  it("a completed job whose file is gone is 410 VIDEO_UNAVAILABLE", async () => {
    const id = await completed(false);
    const r = await link(id);
    expect([r.status, code(r)]).toEqual([410, "VIDEO_UNAVAILABLE"]);
  });
  it("never signs a suspicious output key (traversal, another job's file, a photo key)", async () => {
    const id = await completed();
    const other = "e".repeat(24);
    await env.storage.putBytes(`outputs/${other}.mp4`, Buffer.from("SOMEONE ELSE'S VIDEO"));      // the other job's file EXISTS: only the ownership check can refuse it
    for (const key of ["outputs/../uploads/x.jpg", `outputs/${other}.mp4`, `uploads/${id}.jpg`, "templates/solo_a.mp4", "", null]) {
      env.store.setState(id, { output_key: key as any });
      const r = await link(id);
      expect([r.status, code(r), r.text.includes("/v1/media/")], String(key)).toEqual([410, "VIDEO_UNAVAILABLE", false]);
    }
  });
  it("the media route refuses tampered tokens and is disabled when the S3 driver is in use", async () => {
    const id = await completed();
    const url = (await link(id)).body.download_url as string;
    const token = url.split("/v1/media/")[1];
    for (const bad of [token.slice(0, -3) + "AAA", "x." + token.split(".")[1], "garbage"]) {
      const r = await call(media.GET, "GET", "/x", { params: { token: bad } });
      expect([r.status, code(r)], bad).toEqual([404, "NOT_FOUND"]);
    }
    setRuntimeForTests({ ...env.rt, localStorage: undefined });
    expect((await call(media.GET, "GET", "/x", { params: { token } })).status).toBe(404);
  });
});

describe("CORS and response headers", () => {
  it("allows only the configured origins and answers preflight", async () => {
    env.cleanup(); env = makeEnv({ cors: ["https://app.example.invalid"] });
    const ok = await call(templates.GET, "GET", "/v1/templates", { token: t1, headers: { origin: "https://app.example.invalid" } });
    expect([ok.headers.get("access-control-allow-origin"), ok.headers.get("vary")]).toEqual(["https://app.example.invalid", "Origin"]);
    const no = await call(templates.GET, "GET", "/v1/templates", { token: t1, headers: { origin: "https://evil.invalid" } });
    expect(no.headers.get("access-control-allow-origin")).toBeNull();
    const pre = await call(jobs.OPTIONS, "OPTIONS", "/v1/jobs", { headers: { origin: "https://app.example.invalid", "access-control-request-method": "POST" } });
    expect([pre.status, pre.headers.get("access-control-allow-headers"), pre.headers.get("access-control-allow-methods")]).toEqual([204, "Authorization, Content-Type, X-Mytrend-Device, X-Mytrend-Device-Name", "GET, POST, DELETE, OPTIONS"]);
    const preBad = await call(jobs.OPTIONS, "OPTIONS", "/v1/jobs", { headers: { origin: "https://evil.invalid" } });
    expect(preBad.headers.get("access-control-allow-origin")).toBeNull();
  });
  it("sets security headers and a request id on every answer, success or error", async () => {
    for (const r of [await call(templates.GET, "GET", "/v1/templates", { token: t1 }), await call(templates.GET, "GET", "/v1/templates", { token: null })]) {
      expect([r.headers.get("cache-control"), r.headers.get("x-content-type-options"), r.headers.get("referrer-policy")]).toEqual(["no-store", "nosniff", "no-referrer"]);
      expect(r.headers.get("x-request-id")).toMatch(/^[0-9a-f-]{36}$/);
    }
  });
});

describe("privacy", () => {
  it("photo bytes never appear in a response or a log line", async () => {
    const marker = Buffer.from("UNIQUE-PHOTO-MARKER-0f3a9c");
    const spies = [vi.spyOn(console, "log"), vi.spyOn(console, "error"), vi.spyOn(console, "warn"), vi.spyOn(console, "info")].map((s) => s.mockImplementation(() => undefined));
    const photo = Buffer.concat([png(81), marker]);
    const r = await submit(t1, { template_id: "solo_a", age_confirmed: "true" }, { photo });
    const bad = await submit(t1, { template_id: "solo_a", age_confirmed: "false" }, { photo });
    for (const x of [r, bad, await get(r.body.job.job_id)]) expect(x.text).not.toContain("UNIQUE-PHOTO-MARKER");
    expect(JSON.stringify(spies.flatMap((s) => s.mock.calls))).not.toContain("UNIQUE-PHOTO-MARKER");
  });
});
