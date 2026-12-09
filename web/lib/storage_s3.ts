// S3-compatible storage (DigitalOcean Spaces in production; R2, AWS S3 and MinIO also work). Presigned links are produced by the AWS SDK signer (SigV4) and expire quickly; credentials never leave this process.
// NOT RUN against a real bucket yet (no bucket exists; no account was created). Tested against a loopback fake S3 server (test/helpers_fake_s3.ts, an independent SigV4 implementation) and, across
// languages, against the worker's own client (test/integration/s3_contract.test.ts).
// Checksums: recent AWS SDK versions add integrity checksums to every upload by default (and may switch to aws-chunked streaming uploads), which some S3-compatible stores, R2 among them, have
// not always accepted. Both checksum settings are therefore pinned to WHEN_REQUIRED: a plain PUT with a signed payload hash, nothing else (the tests prove no checksum or aws-chunked header is sent).
// Error semantics: only HTTP 404 means "the object is not there". Anything else (403 = wrong credentials or no permission, 5xx, no answer) is a SERVICE problem and is reported as one.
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
    this.client = new S3Client({ region: cfg.region ?? "auto", endpoint: cfg.endpoint, forcePathStyle: true, credentials: { accessKeyId: cfg.accessKeyId, secretAccessKey: cfg.secretAccessKey },
      requestChecksumCalculation: "WHEN_REQUIRED", responseChecksumValidation: "WHEN_REQUIRED" });
  }
  toString() { return `S3Storage(bucket=${this.bucket})`; }             // never expose credentials

  async putBytes(key: string, data: Buffer): Promise<void> {
    await this.client.send(new PutObjectCommand({ Bucket: this.bucket, Key: validateKey(key), Body: data }));
  }
  /** The object's bytes, or null when it does not exist (HTTP 404). Any other failure is a SERVICE problem (503), never "missing". */
  async getBytes(key: string): Promise<Buffer | null> {
    validateKey(key);
    try { const r = await this.client.send(new GetObjectCommand({ Bucket: this.bucket, Key: key })); return Buffer.from(await r.Body!.transformToByteArray()); }
    catch (e) {
      const status = (e as { $metadata?: { httpStatusCode?: number } }).$metadata?.httpStatusCode;
      if (status === 404) return null;
      throw new ApiError("SERVICE_UNAVAILABLE", `storage read failed (${status ?? "no response"})`);
    }
  }
  async delete(key: string): Promise<void> {
    await this.client.send(new DeleteObjectCommand({ Bucket: this.bucket, Key: validateKey(key) }));
  }
  /** true = the object exists, false = HTTP 404. Everything else throws SERVICE_UNAVAILABLE (503): a 403 (bad credentials, token without permission) must NOT look like "the video is gone". */
  async exists(key: string): Promise<boolean> {
    validateKey(key);
    try { await this.client.send(new HeadObjectCommand({ Bucket: this.bucket, Key: key })); return true; }
    catch (e) {
      const status = (e as { $metadata?: { httpStatusCode?: number } }).$metadata?.httpStatusCode;
      if (status === 404) return false;
      throw new ApiError("SERVICE_UNAVAILABLE", `storage check failed (${status ?? "no response"})`);       // the status only: an SDK message could contain the endpoint
    }
  }
  async signedGetUrl(key: string, ttlSeconds: number, filename: string) {
    validateKey(key);
    if (!OUTPUT_KEY_RE.test(key)) throw new ApiError("INTERNAL", "refusing to sign a non-output key");
    const url = await getSignedUrl(this.client, new GetObjectCommand({ Bucket: this.bucket, Key: key, ResponseContentType: "video/mp4", ResponseContentDisposition: `attachment; filename="${filename}"` }),
      { expiresIn: ttlSeconds, signingDate: this.now() });
    return { url, expiresAt: Math.floor(this.now().getTime() / 1000) + ttlSeconds };
  }
}
