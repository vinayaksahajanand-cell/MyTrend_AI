// LOCAL S3 stand-in for the Docker Compose stack. It is the project's own test double (web/test/helpers_fake_s3.ts: an independent AWS Signature V4 verifier, PUT/GET/HEAD/DELETE,
// Range, listings, presigned links), run as a small server instead of a real bucket. Private: every anonymous request is refused. NOT Cloudflare R2 and not for production.
// Objects are snapshotted to /data (a volume) about once a second after a change and loaded again at start-up, so videos survive `docker compose down` (without --volumes).
// Environment: FAKE_S3_BUCKET, FAKE_S3_ACCESS_KEY_ID, FAKE_S3_SECRET_ACCESS_KEY, FAKE_S3_PORT (default 9000), FAKE_S3_DATA (default /data).
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { FakeS3 } from "./helpers_fake_s3.ts";

const need = (n) => { const v = process.env[n]; if (!v) { console.error(`configuration missing: ${n}`); process.exit(2); } return v; };
const dir = process.env.FAKE_S3_DATA || "/data";
const port = Number(process.env.FAKE_S3_PORT || 9000);
mkdirSync(path.join(dir, "objects"), { recursive: true });
const fake = new FakeS3({ bucket: need("FAKE_S3_BUCKET"), accessKeyId: need("FAKE_S3_ACCESS_KEY_ID"), secretAccessKey: need("FAKE_S3_SECRET_ACCESS_KEY"), host: "0.0.0.0", port, record: false });

const fileOf = (key) => createHash("sha256").update(key).digest("hex") + ".bin";
const indexPath = path.join(dir, "index.json");
if (existsSync(indexPath)) {
  try {
    const index = JSON.parse(readFileSync(indexPath, "utf8"));
    for (const [key, meta] of Object.entries(index)) {
      const f = path.join(dir, "objects", meta.file);
      if (existsSync(f)) fake.objects.set(key, { body: readFileSync(f), modified: meta.modified, headers: meta.headers ?? {} });
    }
    console.log(`restored ${fake.objects.size} object(s)`);
  } catch { console.error("snapshot unreadable: starting empty"); }
}
let lastSig = "";
const signature = () => [...fake.objects].map(([k, o]) => `${k}:${o.body.length}:${o.modified}`).sort().join("|");
lastSig = signature();
function snapshot() {
  const sig = signature();
  if (sig === lastSig) return;
  const index = {}, keep = new Set();
  for (const [key, o] of fake.objects) {
    const file = fileOf(key); keep.add(file); index[key] = { file, modified: o.modified, headers: o.headers };
    const f = path.join(dir, "objects", file);
    if (!existsSync(f)) writeFileSync(f, o.body);
  }
  for (const f of readdirSync(path.join(dir, "objects"))) if (!keep.has(f)) rmSync(path.join(dir, "objects", f), { force: true });
  writeFileSync(indexPath + ".tmp", JSON.stringify(index)); renameSync(indexPath + ".tmp", indexPath);
  lastSig = sig;
}
const timer = setInterval(() => { try { snapshot(); } catch (e) { console.error("snapshot failed:", e?.code ?? "error"); } }, 1000);
await fake.start();
console.log(`local S3 stand-in listening on :${port} (bucket ${process.env.FAKE_S3_BUCKET}); credentials are never printed`);
const stop = async () => { clearInterval(timer); try { snapshot(); } catch { /* best effort */ } await fake.stop(); process.exit(0); };
process.on("SIGTERM", stop); process.on("SIGINT", stop);
