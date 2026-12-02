// Private object storage. Keys are IDENTICAL to the worker's (worker/storage.py KEY_RE): uploads/<24 hex>[_2].<jpg|png>, outputs/<24 hex>.mp4. A key that does not match is refused,
// so a user-controlled string can never become a path or an object name. Photos live only in private storage and are deleted after the job (by the worker and its janitor).
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { ApiError } from "./errors";

export const KEY_RE = /^(uploads\/[0-9a-f]{24}(_2)?\.(jpg|png|mp4)|outputs\/[0-9a-f]{24}\.(jpg|png|mp4)|templates\/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.(json|mp4))$/;
const MEDIA_LINK_MESSAGE = "This link is not valid or has expired.";
export const OUTPUT_KEY_RE = /^outputs\/[0-9a-f]{24}\.mp4$/;

export function validateKey(key: string): string {
  if (typeof key !== "string" || !KEY_RE.test(key)) throw new Error("invalid storage key");
  return key;
}

export interface Storage {
  putBytes(key: string, data: Buffer): Promise<void>;
  delete(key: string): Promise<void>;                       // idempotent
  exists(key: string): Promise<boolean>;
  /** A time-limited download link for an OUTPUT video. */
  signedGetUrl(key: string, ttlSeconds: number, filename: string): Promise<{ url: string; expiresAt: number }>;
}

/** Folder-based storage for development, tests and the no-GPU staging. Same layout as the worker's LocalStorage, so the Python worker can read what this wrote. */
export class LocalStorage implements Storage {
  readonly root: string;
  constructor(root: string, private readonly publicBaseUrl: string, private readonly signingSecret: string, private readonly now: () => number = () => Date.now() / 1000) {
    if (signingSecret.length < 32) throw new Error("MEDIA_SIGNING_SECRET is too short (at least 32 characters)");
    this.root = path.resolve(root);
  }

  private pathFor(key: string): string {
    validateKey(key);
    const p = path.resolve(this.root, ...key.split("/"));
    if (!p.startsWith(this.root + path.sep)) throw new Error("invalid storage key");
    return p;
  }

  async putBytes(key: string, data: Buffer): Promise<void> {
    const final = this.pathFor(key);
    await fs.mkdir(path.dirname(final), { recursive: true });
    const tmp = path.join(path.dirname(final), ".tmp-" + randomBytes(6).toString("hex"));
    await fs.writeFile(tmp, data, { mode: 0o600 });
    await fs.rename(tmp, final);
  }

  async delete(key: string): Promise<void> {
    await fs.rm(this.pathFor(key), { force: true });
  }

  async exists(key: string): Promise<boolean> {
    try { return (await fs.stat(this.pathFor(key))).isFile(); } catch { return false; }
  }

  async signedGetUrl(key: string, ttlSeconds: number, filename: string) {
    validateKey(key);
    const expiresAt = Math.floor(this.now()) + ttlSeconds;
    const payload = Buffer.from(JSON.stringify({ k: key, e: expiresAt, f: filename })).toString("base64url");
    const sig = createHmac("sha256", this.signingSecret).update(payload).digest("base64url");
    return { url: `${this.publicBaseUrl.replace(/\/$/, "")}/v1/media/${payload}.${sig}`, expiresAt };
  }

  /** Verifies a token from signedGetUrl and returns the file to serve. Constant-time signature check, expiry check, output keys only. */
  async resolveToken(token: string): Promise<{ file: string; filename: string }> {
    const m = /^([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)$/.exec(token);
    if (!m) throw new ApiError("NOT_FOUND", "bad media token", 404, MEDIA_LINK_MESSAGE);
    const want = createHmac("sha256", this.signingSecret).update(m[1]).digest();
    const got = Buffer.from(m[2], "base64url");
    if (got.length !== want.length || !timingSafeEqual(got, want)) throw new ApiError("NOT_FOUND", "bad media signature", 404, MEDIA_LINK_MESSAGE);
    let p: { k: string; e: number; f: string };
    try { p = JSON.parse(Buffer.from(m[1], "base64url").toString("utf8")); } catch { throw new ApiError("NOT_FOUND", "bad media payload", 404, MEDIA_LINK_MESSAGE); }
    if (typeof p.e !== "number" || p.e < this.now()) throw new ApiError("NOT_FOUND", "media link expired", 404, MEDIA_LINK_MESSAGE);
    if (typeof p.k !== "string" || !OUTPUT_KEY_RE.test(p.k)) throw new ApiError("NOT_FOUND", "not an output key", 404, MEDIA_LINK_MESSAGE);
    if (!(await this.exists(p.k))) throw new ApiError("VIDEO_UNAVAILABLE", "file missing");
    return { file: this.pathFor(p.k), filename: /^[A-Za-z0-9_.-]{1,80}$/.test(p.f) ? p.f : "video.mp4" };
  }
}
