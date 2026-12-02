// S3-compatible storage (Cloudflare R2 in production). Presigned links are produced by the AWS SDK signer (SigV4) and expire quickly; credentials never leave this process.
// NOT RUN against a real bucket yet (no bucket exists; no account was created). Unit-tested for the shape of the link and the key rules only.
import { DeleteObjectCommand, GetObjectCommand, HeadObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { OUTPUT_KEY_RE, validateKey, type Storage } from "./storage";
import { ApiError } from "./errors";

export interface S3Config { endpoint: string; bucket: string; accessKeyId: string; secretAccessKey: string; region?: string }

export class S3Storage implements Storage {
  private readonly client: S3Client;
  private readonly bucket: string;
  constructor(cfg: S3Config, private readonly now: () => Date = () => new Date()) {
    const u = new URL(cfg.endpoint);
    if (!/^https?:$/.test(u.protocol) || (u.pathname !== "/" && u.pathname !== "")) throw new Error("endpoint must look like https://host[:port]");
    if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(cfg.bucket)) throw new Error("invalid bucket name");
    if (!cfg.accessKeyId || !cfg.secretAccessKey) throw new Error("storage credentials missing");
    this.bucket = cfg.bucket;
    this.client = new S3Client({ region: cfg.region ?? "auto", endpoint: cfg.endpoint, forcePathStyle: true, credentials: { accessKeyId: cfg.accessKeyId, secretAccessKey: cfg.secretAccessKey } });
  }
  toString() { return `S3Storage(bucket=${this.bucket})`; }             // never expose credentials

  async putBytes(key: string, data: Buffer): Promise<void> {
    await this.client.send(new PutObjectCommand({ Bucket: this.bucket, Key: validateKey(key), Body: data }));
  }
  async delete(key: string): Promise<void> {
    await this.client.send(new DeleteObjectCommand({ Bucket: this.bucket, Key: validateKey(key) }));
  }
  async exists(key: string): Promise<boolean> {
    try { await this.client.send(new HeadObjectCommand({ Bucket: this.bucket, Key: validateKey(key) })); return true; }
    catch (e) { const s = (e as { $metadata?: { httpStatusCode?: number } }).$metadata?.httpStatusCode; if (s === 404 || s === 403) return false; throw e; }
  }
  async signedGetUrl(key: string, ttlSeconds: number, filename: string) {
    validateKey(key);
    if (!OUTPUT_KEY_RE.test(key)) throw new ApiError("INTERNAL", "refusing to sign a non-output key");
    const url = await getSignedUrl(this.client, new GetObjectCommand({ Bucket: this.bucket, Key: key, ResponseContentType: "video/mp4", ResponseContentDisposition: `attachment; filename="${filename}"` }),
      { expiresIn: ttlSeconds, signingDate: this.now() });
    return { url, expiresAt: Math.floor(this.now().getTime() / 1000) + ttlSeconds };
  }
}
