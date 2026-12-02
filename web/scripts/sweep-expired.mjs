// Operator command: delete generated videos older than the retention period.   usage: node scripts/sweep-expired.mjs [--apply] [--days N] [--max-delete N]
// Default is a DRY RUN (lists what would be deleted, deletes nothing). Reads the same storage settings as the API (STORAGE_DRIVER, S3_* or LOCAL_STORAGE_DIR) and VIDEO_RETENTION_DAYS (default 30).
// Prints counts only: never a key, a credential or a user id.
import { localStore, s3Store, sweepExpiredOutputs } from "./lib/sweep.mjs";

const args = process.argv.slice(2);
const flag = (n) => args.includes(n);
const val = (n) => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : undefined; };
const env = process.env;
const days = Number(val("--days") ?? env.VIDEO_RETENTION_DAYS ?? "30");
const need = (n) => { if (!env[n]) { console.error(`configuration missing: ${n}`); process.exit(2); } return env[n]; };

if (!Number.isFinite(days) || days < 1) { console.error("retention days must be a number of at least 1"); process.exit(2); }
const driver = env.STORAGE_DRIVER || (env.NODE_ENV === "production" ? "s3" : "local");
const store = driver === "s3"
  ? await s3Store({ endpoint: need("S3_ENDPOINT"), bucket: need("S3_BUCKET"), accessKeyId: need("S3_ACCESS_KEY_ID"), secretAccessKey: need("S3_SECRET_ACCESS_KEY"), region: env.S3_REGION || "auto" })
  : driver === "local" ? localStore(need("LOCAL_STORAGE_DIR")) : (console.error("STORAGE_DRIVER must be s3 or local"), process.exit(2));
const maxDelete = Number(val("--max-delete") ?? "500");
const r = await sweepExpiredOutputs(store, { retentionSeconds: days * 86400, apply: flag("--apply"), maxDelete });
console.log(JSON.stringify({ retention_days: days, driver, ...r }));
if (r.dry_run && r.expired > 0) console.log("dry run: nothing deleted. Run again with --apply to delete the expired videos.");
if (r.capped) console.log("stopped at --max-delete; run again to continue.");
