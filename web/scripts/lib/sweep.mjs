// Retention sweep for GENERATED VIDEOS. Plain JavaScript on purpose: an operator runs it with `node` (no build step) from cron or a scheduled job.
// What it does: deletes output objects `outputs/<24 hex>.mp4` whose last-modified time is older than the retention period. What it can NEVER do: touch uploads/, templates/ or any other
// key (the key must match the output pattern exactly), delete when the retention period is missing or shorter than one day, or delete anything unless `apply` is set (default: dry run).
// The API already refuses a download link after the retention period (410 VIDEO_UNAVAILABLE) whether or not this ran; the sweep only reclaims storage.
// In production on R2/S3 an object lifecycle rule with the same number of days does the same job without any code; this is for local/staging storage and as a belt and braces.
import { promises as fs } from "node:fs";
import path from "node:path";

export const OUTPUT_KEY_RE = /^outputs\/[0-9a-f]{24}\.mp4$/;        // MUST equal OUTPUT_KEY_RE in lib/storage.ts (test/retention.test.ts compares them)
export const MIN_RETENTION_SECONDS = 86400;

/** @param store {{ list(): AsyncIterable<{key: string, modifiedAt: number}>, delete(key: string): Promise<void> }} */
export async function sweepExpiredOutputs(store, { retentionSeconds, now = Date.now() / 1000, apply = false, maxDelete = 500 } = {}) {
  if (!Number.isFinite(retentionSeconds) || retentionSeconds < MIN_RETENTION_SECONDS) throw new Error("retention must be at least one day");
  if (!Number.isInteger(maxDelete) || maxDelete < 0) throw new Error("maxDelete must be a non-negative integer");
  const cutoff = now - retentionSeconds;
  const r = { scanned: 0, kept: 0, foreign_skipped: 0, expired: 0, deleted: 0, capped: false, dry_run: !apply };
  for await (const o of store.list()) {
    r.scanned++;
    if (typeof o.key !== "string" || !OUTPUT_KEY_RE.test(o.key)) { r.foreign_skipped++; continue; }
    if (!(Number.isFinite(o.modifiedAt) && o.modifiedAt < cutoff)) { r.kept++; continue; }           // unknown age = keep
    r.expired++;
    if (!apply) continue;
    if (r.deleted >= maxDelete) { r.capped = true; continue; }
    await store.delete(o.key);
    r.deleted++;
  }
  return r;
}

/** Folder storage (development / no-GPU staging): only the outputs/ folder is listed. */
export function localStore(root) {
  const dir = path.resolve(root, "outputs");
  return {
    async *list() {
      let names = [];
      try { names = await fs.readdir(dir); } catch { return; }
      for (const n of names) {
        if (n.startsWith(".")) continue;
        try { const st = await fs.stat(path.join(dir, n)); if (st.isFile()) yield { key: `outputs/${n}`, modifiedAt: st.mtimeMs / 1000 }; } catch { /* vanished */ }
      }
    },
    async delete(key) { if (!OUTPUT_KEY_RE.test(key)) throw new Error("refusing to delete a non-output key"); await fs.rm(path.join(dir, key.slice("outputs/".length)), { force: true }); },
  };
}

/** S3-compatible storage (Cloudflare R2). `client` and `sdk` are injectable so the paging logic is tested without a bucket. */
export async function s3Store({ endpoint, bucket, accessKeyId, secretAccessKey, region = "auto" }, { client, sdk } = {}) {
  sdk ??= await import("@aws-sdk/client-s3");
  // same pinned checksum behaviour as lib/storage_s3.ts (see the comment there): only a signed payload hash, no default integrity checksums
  client ??= new sdk.S3Client({ region, endpoint, forcePathStyle: true, credentials: { accessKeyId, secretAccessKey }, requestChecksumCalculation: "WHEN_REQUIRED", responseChecksumValidation: "WHEN_REQUIRED" });
  return {
    async *list() {
      let token;
      do {
        const res = await client.send(new sdk.ListObjectsV2Command({ Bucket: bucket, Prefix: "outputs/", ContinuationToken: token }));
        for (const o of res.Contents ?? []) yield { key: o.Key, modifiedAt: o.LastModified instanceof Date ? o.LastModified.getTime() / 1000 : NaN };
        token = res.IsTruncated ? res.NextContinuationToken : undefined;
      } while (token);
    },
    async delete(key) { if (!OUTPUT_KEY_RE.test(key)) throw new Error("refusing to delete a non-output key"); await client.send(new sdk.DeleteObjectCommand({ Bucket: bucket, Key: key })); },
  };
}
