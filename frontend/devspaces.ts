// DigitalOcean Spaces (S3-compatible) client for the dev Template Admin. Node standard library only (AWS Signature V4 over https), so the frontend needs no new dependency.
// Settings use the SAME names as the API and the worker (S3_*), read from the process environment, then from <repo>/.env and frontend/.env.local (the first one that has the name wins):
//   S3_ENDPOINT=https://nyc3.digitaloceanspaces.com   S3_REGION=nyc3   S3_BUCKET=<space name>   S3_ACCESS_KEY_ID=...   S3_SECRET_ACCESS_KEY=...
//   S3_PUBLIC_BASE_URL (optional): where public template previews are served (a Spaces CDN or custom domain). Default: https://<bucket>.<endpoint host>
// Template library layout (kept OUTSIDE the worker's `templates/` prefix, so it cannot disturb the worker's registry sync):
//   template-library/<id>/<sha256>.mp4   the source video (private)
//   template-library/<id>/<sha12>.jpg    the poster image (public-read: it is the gallery preview)
// Credentials never leave this process and are never logged or put into an error message.
import { createHash, createHmac } from "node:crypto";
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import https from "node:https";
import http from "node:http";
import path from "node:path";

export interface SpacesConfig { endpoint: string; region: string; bucket: string; accessKeyId: string; secretAccessKey: string; publicBaseUrl: string }

const KEY_RE = /^template-library\/[a-z0-9_]{1,40}\/[0-9a-f]{12,64}\.(mp4|jpg)$/;
export const libraryKey = (id: string, sha: string, kind: "video" | "poster") => (kind === "video" ? `template-library/${id}/${sha}.mp4` : `template-library/${id}/${sha.slice(0, 12)}.jpg`);

function readDotenv(file: string): Record<string, string> {
  const out: Record<string, string> = {};
  if (!existsSync(file)) return out;
  for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
    const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/.exec(line);
    if (m && !line.trim().startsWith("#")) out[m[1]] = m[2].replace(/^(['"])(.*)\1$/, "$2");
  }
  return out;
}

/** null = Spaces is not configured (the admin then keeps files on this PC only). Throws only on a configured-but-invalid setting, with the setting NAME, never its value. */
export function spacesConfigFromEnv(env: Record<string, string | undefined> = process.env, extraFiles: string[] = []): SpacesConfig | null {
  const merged: Record<string, string | undefined> = {};
  for (const f of extraFiles) Object.assign(merged, readDotenv(f));
  Object.assign(merged, Object.fromEntries(Object.entries(env).filter(([, v]) => v)));
  const endpoint = merged.S3_ENDPOINT, bucket = merged.S3_BUCKET, accessKeyId = merged.S3_ACCESS_KEY_ID, secretAccessKey = merged.S3_SECRET_ACCESS_KEY;
  if (!endpoint || !bucket || !accessKeyId || !secretAccessKey) return null;
  let u: URL; try { u = new URL(endpoint); } catch { throw new Error("S3_ENDPOINT is not a valid URL (expected https://<region>.digitaloceanspaces.com)"); }
  if (!/^https?:$/.test(u.protocol) || (u.pathname !== "/" && u.pathname !== "")) throw new Error("S3_ENDPOINT must look like https://host[:port]");
  if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(bucket)) throw new Error("S3_BUCKET is not a valid Space name");
  const region = merged.S3_REGION || (/^([a-z0-9]+)\.digitaloceanspaces\.com$/.exec(u.hostname)?.[1] ?? "us-east-1");
  const publicBaseUrl = (merged.S3_PUBLIC_BASE_URL || `${u.protocol}//${bucket}.${u.host}`).replace(/\/$/, "");
  return { endpoint: `${u.protocol}//${u.host}`, region, bucket, accessKeyId, secretAccessKey, publicBaseUrl };
}

const hmac = (key: Buffer | string, data: string) => createHmac("sha256", key).update(data, "utf8").digest();
const hex = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const enc = (s: string) => encodeURIComponent(s).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase());

export interface SpacesClient {
  readonly bucket: string;
  publicUrl(key: string): string;
  /** Streams a file from disk. `payloadSha256` is the file's SHA-256 (hex), which is signed so the store verifies the bytes. */
  putFile(key: string, file: string, contentType: string, payloadSha256: string, opts?: { publicRead?: boolean }): Promise<void>;
  exists(key: string): Promise<boolean>;
  toString(): string;
}

export function createSpacesClient(cfg: SpacesConfig, now: () => Date = () => new Date()): SpacesClient {
  const base = new URL(cfg.endpoint);
  function request(method: "PUT" | "HEAD", key: string, payloadHash: string, extra: Record<string, string>, bodyFile?: string): Promise<number> {
    if (!KEY_RE.test(key)) return Promise.reject(new Error("refusing an invalid storage key"));
    const d = now(); const amz = d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, ""); const date = amz.slice(0, 8);
    const canonicalUri = `/${enc(cfg.bucket)}/${key.split("/").map(enc).join("/")}`;     // path-style: https://<host>/<bucket>/<key> (Spaces supports it)
    const headers: Record<string, string> = { host: base.host, "x-amz-content-sha256": payloadHash, "x-amz-date": amz, ...extra };
    const names = Object.keys(headers).map((h) => h.toLowerCase()).sort();
    const canonicalHeaders = names.map((h) => `${h}:${String(Object.entries(headers).find(([k]) => k.toLowerCase() === h)![1]).trim()}\n`).join("");
    const signedHeaders = names.join(";");
    const canonical = [method, canonicalUri, "", canonicalHeaders, signedHeaders, payloadHash].join("\n");
    const scope = `${date}/${cfg.region}/s3/aws4_request`;
    const sts = ["AWS4-HMAC-SHA256", amz, scope, hex(canonical)].join("\n");
    const kSigning = hmac(hmac(hmac(hmac("AWS4" + cfg.secretAccessKey, date), cfg.region), "s3"), "aws4_request");
    headers.authorization = `AWS4-HMAC-SHA256 Credential=${cfg.accessKeyId}/${scope}, SignedHeaders=${signedHeaders}, Signature=${createHmac("sha256", kSigning).update(sts).digest("hex")}`;
    delete headers.host;
    if (bodyFile) headers["content-length"] = String(statSync(bodyFile).size);
    return new Promise((resolve, reject) => {
      const lib = base.protocol === "https:" ? https : http;
      const r = lib.request({ host: base.hostname, port: base.port || undefined, method, path: canonicalUri, headers, timeout: 600_000 }, (res) => { res.resume(); res.on("end", () => resolve(res.statusCode ?? 0)); });
      r.on("timeout", () => r.destroy(new Error("timeout")));
      r.on("error", (e) => reject(new Error(`storage request failed (${(e as NodeJS.ErrnoException).code ?? "network error"})`)));      // the code only: an error message could contain the endpoint
      if (bodyFile) createReadStream(bodyFile).on("error", (e) => r.destroy(e)).pipe(r); else r.end();
    });
  }
  return {
    bucket: cfg.bucket,
    toString: () => `SpacesClient(bucket=${cfg.bucket})`,
    publicUrl: (key) => `${cfg.publicBaseUrl}/${key.split("/").map(enc).join("/")}`,
    async putFile(key, file, contentType, payloadSha256, opts = {}) {
      const extra: Record<string, string> = { "content-type": contentType };
      if (opts.publicRead) extra["x-amz-acl"] = "public-read";
      const status = await request("PUT", key, payloadSha256, extra, file);
      if (status < 200 || status >= 300) throw new Error(`storage upload refused (HTTP ${status}${status === 403 ? ": check the access key, its permission and the Space name" : ""})`);
    },
    async exists(key) {
      const status = await request("HEAD", key, hex(""), {});
      if (status === 404) return false;
      if (status >= 200 && status < 300) return true;
      throw new Error(`storage check failed (HTTP ${status})`);
    },
  };
}

export function defaultSpaces(repoRoot: string): SpacesClient | null {
  const cfg = spacesConfigFromEnv(process.env, [path.join(repoRoot, ".env"), path.join(repoRoot, "frontend", ".env.local")]);
  return cfg ? createSpacesClient(cfg) : null;
}
