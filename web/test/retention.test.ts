// Video retention: (1) the API refuses a download link after the retention period, (2) the operator sweep deletes only expired OUTPUT videos, dry-run by default, never anything else.
import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as videoRoute from "../app/v1/jobs/[id]/video/route";
import * as jobs from "../app/v1/jobs/route";
import { retentionSecondsFromEnv } from "../lib/runtime";
import { OUTPUT_KEY_RE } from "../lib/storage";
import { OUTPUT_KEY_RE as SWEEP_RE, localStore, s3Store, sweepExpiredOutputs } from "../scripts/lib/sweep.mjs";
import { call, form, makeEnv, mint, png, type TestEnv } from "./helpers";

const DAY = 86400;
const U1 = "11111111-1111-4111-8111-111111111111";

describe("retention in the API (download link)", () => {
  let env: TestEnv; let t1: string;
  beforeEach(async () => { env = makeEnv(); t1 = await mint(U1); });
  afterEach(() => env.cleanup());
  const completed = async (finishedAgoDays: number) => {
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(Math.floor(Math.random() * 200)) }) });
    const id = r.body.job.job_id as string;
    await env.storage.putBytes(`outputs/${id}.mp4`, Buffer.from("video"));
    env.store.setState(id, { state: "completed", progress: 100, output_key: `outputs/${id}.mp4`, finished_at: Date.now() / 1000 - finishedAgoDays * DAY });
    return id;
  };
  const link = (id: string) => call(videoRoute.GET, "GET", `/v1/jobs/${id}/video`, { token: t1, params: { id } });

  it("gives a link inside the retention period and refuses (410 VIDEO_UNAVAILABLE) after it, even though the file still exists", async () => {
    env.rt.videoRetentionSeconds = 30 * DAY;
    const fresh = await completed(29), old = await completed(31);
    expect((await link(fresh)).status).toBe(200);
    const r = await link(old);
    expect([r.status, r.body.error.code, r.body.error.message]).toEqual([410, "VIDEO_UNAVAILABLE", "This video is no longer available."]);
    expect(await env.storage.exists(`outputs/${old}.mp4`)).toBe(true);
  });
  it("without a configured retention the behaviour is unchanged", async () => {
    expect((await link(await completed(400))).status).toBe(200);
  });
  it("a failed or unfinished job is still 409, never 410", async () => {
    env.rt.videoRetentionSeconds = DAY;
    const r = await call(jobs.POST, "POST", "/v1/jobs", { token: t1, body: form({ template_id: "solo_a", age_confirmed: "true" }, { photo: png(77) }) });
    const id = r.body.job.job_id;
    expect((await link(id)).status).toBe(409);
    env.store.setState(id, { state: "failed", error_code: "NO_FACE", finished_at: Date.now() / 1000 - 90 * DAY });
    const f = await link(id);
    expect([f.status, f.body.error.code, f.body.error.message]).toEqual([409, "JOB_NOT_COMPLETED", "This job failed; there is no video."]);
  });
  it("VIDEO_RETENTION_DAYS: default 30 days, range 1 to 3650, anything else refuses to start", () => {
    expect(retentionSecondsFromEnv(undefined)).toBe(30 * DAY);
    expect(retentionSecondsFromEnv("")).toBe(30 * DAY);
    expect(retentionSecondsFromEnv("7")).toBe(7 * DAY);
    expect(retentionSecondsFromEnv("1")).toBe(DAY);
    for (const bad of ["0", "-5", "abc", "3651", "NaN", "0.5"]) expect(() => retentionSecondsFromEnv(bad), bad).toThrow(/VIDEO_RETENTION_DAYS/);
  });
});

describe("retention sweep (operator script)", () => {
  let dir: string;
  beforeEach(() => { dir = mkdtempSync(path.join(tmpdir(), "mytrend-sweep-")); });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));
  const hex = (n: number) => n.toString(16).padStart(24, "0");
  const put = (key: string, ageDays: number) => {
    const p = path.join(dir, ...key.split("/")); mkdirSync(path.dirname(p), { recursive: true }); writeFileSync(p, "x");
    const t = Date.now() / 1000 - ageDays * DAY; utimesSync(p, t, t);
    return p;
  };

  it("uses exactly the same output-key rule as the API", () => { expect(SWEEP_RE.source).toBe(OUTPUT_KEY_RE.source); });
  it("dry run (the default) deletes nothing and reports what it would delete", async () => {
    const old = put(`outputs/${hex(1)}.mp4`, 40); put(`outputs/${hex(2)}.mp4`, 5);
    const r = await sweepExpiredOutputs(localStore(dir), { retentionSeconds: 30 * DAY });
    expect(r).toMatchObject({ scanned: 2, expired: 1, kept: 1, deleted: 0, dry_run: true });
    expect(existsSync(old)).toBe(true);
  });
  it("--apply deletes only expired OUTPUT videos; photos, templates, temp files and odd names are never touched", async () => {
    const oldOut = put(`outputs/${hex(1)}.mp4`, 40), newOut = put(`outputs/${hex(2)}.mp4`, 5);
    const oldUpload = put(`uploads/${hex(3)}.png`, 400), oldTemplate = put("templates/registry.json", 400);
    const odd1 = put("outputs/notes.txt", 400), odd2 = put(`outputs/${hex(4)}.mp4.bak`, 400), tmp = put("outputs/.tmp-abc", 400);
    const r = await sweepExpiredOutputs(localStore(dir), { retentionSeconds: 30 * DAY, apply: true });
    expect(r).toMatchObject({ expired: 1, deleted: 1, dry_run: false, capped: false });
    expect(existsSync(oldOut)).toBe(false);
    for (const p of [newOut, oldUpload, oldTemplate, odd1, odd2, tmp]) expect(existsSync(p), p).toBe(true);
    expect(r.foreign_skipped).toBe(2);
  });
  it("respects the per-run cap and keeps counting what is left", async () => {
    for (let i = 1; i <= 5; i++) put(`outputs/${hex(i)}.mp4`, 60);
    const r = await sweepExpiredOutputs(localStore(dir), { retentionSeconds: 30 * DAY, apply: true, maxDelete: 2 });
    expect(r).toMatchObject({ expired: 5, deleted: 2, capped: true });
    expect((await sweepExpiredOutputs(localStore(dir), { retentionSeconds: 30 * DAY, apply: true, maxDelete: 10 })).deleted).toBe(3);
  });
  it("refuses a missing, tiny or invalid retention period (a typo must never delete everything)", async () => {
    put(`outputs/${hex(1)}.mp4`, 0.01);
    for (const bad of [undefined, NaN, 0, -1, 3600, DAY - 1, Infinity]) await expect(sweepExpiredOutputs(localStore(dir), { retentionSeconds: bad as number, apply: true }), String(bad)).rejects.toThrow(/retention/);
    await expect(sweepExpiredOutputs(localStore(dir), { retentionSeconds: DAY, apply: true, maxDelete: -1 })).rejects.toThrow(/maxDelete/);
    expect(existsSync(path.join(dir, "outputs", `${hex(1)}.mp4`))).toBe(true);
  });
  it("an object of unknown age is kept; an empty or missing storage folder is fine", async () => {
    const fake = { async *list() { yield { key: `outputs/${hex(1)}.mp4`, modifiedAt: NaN }; }, async delete() { throw new Error("must not delete"); } };
    expect(await sweepExpiredOutputs(fake, { retentionSeconds: 30 * DAY, apply: true })).toMatchObject({ kept: 1, deleted: 0 });
    expect(await sweepExpiredOutputs(localStore(path.join(dir, "nothing-here")), { retentionSeconds: 30 * DAY, apply: true })).toMatchObject({ scanned: 0, deleted: 0 });
  });
  it("the store itself refuses to delete a key that is not an output video", async () => {
    await expect(localStore(dir).delete("uploads/" + hex(1) + ".png")).rejects.toThrow(/non-output/);
    await expect(localStore(dir).delete("outputs/../x")).rejects.toThrow(/non-output/);
  });
  it("S3 listing pages through every result and deletes only through the output rule (fake client, no bucket)", async () => {
    const sent: { kind: string; input: any }[] = [];
    const pages = [
      { Contents: [{ Key: `outputs/${hex(1)}.mp4`, LastModified: new Date(Date.now() - 60 * DAY * 1000) }, { Key: "outputs/readme", LastModified: new Date(0) }], IsTruncated: true, NextContinuationToken: "t1" },
      { Contents: [{ Key: `outputs/${hex(2)}.mp4`, LastModified: new Date() }], IsTruncated: false },
    ];
    const sdk = { S3Client: class {}, ListObjectsV2Command: class { constructor(public input: any) {} }, DeleteObjectCommand: class { constructor(public input: any) {} } };
    const client = { async send(cmd: any) { sent.push({ kind: cmd.constructor.name, input: cmd.input }); return cmd instanceof sdk.ListObjectsV2Command ? pages[cmd.input.ContinuationToken ? 1 : 0] : {}; } };
    const store = await s3Store({ endpoint: "https://x.invalid", bucket: "b", accessKeyId: "a", secretAccessKey: "s" }, { client, sdk });
    const r = await sweepExpiredOutputs(store, { retentionSeconds: 30 * DAY, apply: true });
    expect(r).toMatchObject({ scanned: 3, expired: 1, deleted: 1, kept: 1, foreign_skipped: 1 });
    expect(sent.filter((s) => s.kind === "ListObjectsV2Command").map((s) => [s.input.Prefix, s.input.ContinuationToken])).toEqual([["outputs/", undefined], ["outputs/", "t1"]]);
    expect(sent.filter((s) => s.kind === "DeleteObjectCommand").map((s) => s.input.Key)).toEqual([`outputs/${hex(1)}.mp4`]);
  });
});
