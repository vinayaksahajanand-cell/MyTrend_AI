// A LOOPBACK fake S3 / R2 server for tests (127.0.0.1 only; no network, no account, no bucket, no credentials of any real service). It is an INDEPENDENT implementation of the parts of the
// S3 protocol the project uses, so that both clients (the API's AWS SDK client and the worker's own standard-library client) are checked against a third implementation:
//   * AWS Signature V4 verification written from the AWS specification: header authentication AND presigned (query) authentication, signed headers, payload hash, expiry, clock skew
//   * PUT / GET / HEAD / DELETE on path-style URLs (/bucket/key), Range (206, 416), response-content-type / response-content-disposition overrides (signed requests only)
//   * ListObjectsV2 with prefix, max-keys and continuation tokens (paging), LastModified
//   * XML error bodies (NoSuchKey 404, SignatureDoesNotMatch 403, AccessDenied 403 for anonymous requests, BadDigest 400, RequestTimeTooSkewed 403)
//   * it REFUSES streaming / aws-chunked uploads (501): R2 compatibility is checked by proving the clients do not use them
//   * bucket settings for the owner-run check (web/scripts/r2-check.mjs): GET ?cors and GET ?lifecycle (setCors / setLifecycle, 404 NoSuchCORSConfiguration / NoSuchLifecycleConfiguration when unset,
//     configAccess = denied | unsupported to simulate a token that cannot read bucket settings), unauthenticated CORS preflight (OPTIONS) and CORS headers on GET/HEAD, publicRead = a deliberately MISCONFIGURED public bucket
//   * fault injection (failNext, denyAll) and a record of every request (method, path, query, headers, auth kind, status) for assertions.
import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import http from "node:http";
import type { AddressInfo } from "node:net";

const enc = (s: string) => encodeURIComponent(s).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase());
const sha256hex = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const hmac = (k: Buffer | string, d: string) => createHmac("sha256", k).update(d).digest();
const xmlEscape = (s: string) => s.replace(/[<>&'"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", "'": "&apos;", '"': "&quot;" }[c]!));
const parseAmzDate = (d: string) => Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8), +d.slice(9, 11), +d.slice(11, 13), +d.slice(13, 15)) / 1000;

export interface FakeS3Options { bucket?: string; accessKeyId?: string; secretAccessKey?: string; region?: string; pageSize?: number; maxSkewSeconds?: number;
  /** Docker Compose stand-in only (infra/compose/fake_s3_server.mjs): the listen address and port (tests keep the loopback default and a random port) and `record: false` to stop remembering every request in a long-running server. */
  host?: string; port?: number; record?: boolean }
export interface Recorded { method: string; path: string; query: Record<string, string>; headers: Record<string, string>; auth: "header" | "query" | "none"; status: number }
export interface CorsRule { origins: string[]; methods: string[]; headers: string[]; expose: string[]; maxAge?: number }
export interface LifecycleRule { id: string; prefix: string; days: number; enabled?: boolean }
export interface StoredObject { body: Buffer; modified: number; headers: Record<string, string> }

export class FakeS3 {
  readonly bucket: string; readonly accessKeyId: string; readonly secretAccessKey: string; readonly region: string;
  pageSize: number; maxSkewSeconds: number;
  private readonly listenHost: string; private readonly listenPort: number; private readonly record: boolean;
  readonly objects = new Map<string, StoredObject>();
  readonly requests: Recorded[] = [];
  private failures = new Map<string, { status: number; left: number }>();
  private denied = false;
  cors: CorsRule[] | null = null;
  lifecycle: LifecycleRule[] | null = null;
  configAccess: "ok" | "denied" | "unsupported" = "ok";
  publicRead = false;                       // test-only: anonymous GET/HEAD/LIST allowed (a misconfigured public bucket)
  private server: http.Server | null = null;
  url = "";

  constructor(o: FakeS3Options = {}) {
    this.bucket = o.bucket ?? "mytrend-test"; this.accessKeyId = o.accessKeyId ?? "AKIAFAKEFAKEFAKE0001"; this.secretAccessKey = o.secretAccessKey ?? "fake-secret-" + "x".repeat(28);
    this.region = o.region ?? "auto"; this.pageSize = o.pageSize ?? 1000; this.maxSkewSeconds = o.maxSkewSeconds ?? 900;
    this.listenHost = o.host ?? "127.0.0.1"; this.listenPort = o.port ?? 0; this.record = o.record !== false;
  }

  async start(): Promise<string> {
    this.server = http.createServer((req, res) => { this.handle(req, res).catch(() => { try { res.statusCode = 500; res.end(); } catch { /* closed */ } }); });
    await new Promise<void>((r) => this.server!.listen(this.listenPort, this.listenHost, r));
    this.url = `http://${this.listenHost === "0.0.0.0" ? "127.0.0.1" : this.listenHost}:${(this.server!.address() as AddressInfo).port}`;
    return this.url;
  }
  async stop(): Promise<void> { await new Promise<void>((r) => (this.server ? this.server.close(() => r()) : r())); this.server?.closeAllConnections?.(); }

  /** The next `count` requests with this method are answered with `status` (before authentication), e.g. failNext("HEAD", 503, 3). */
  failNext(method: string, status: number, count = 1) { this.failures.set(method.toUpperCase(), { status, left: count }); }
  /** Every request is answered 403 AccessDenied until reset (a token without permission). */
  denyAll(on = true) { this.denied = on; }
  put(key: string, body: Buffer, modified = Date.now() / 1000) { this.objects.set(key, { body, modified, headers: {} }); }
  setCors(rules: CorsRule[] | null) { this.cors = rules; }
  setLifecycle(rules: LifecycleRule[] | null) { this.lifecycle = rules; }
  reset() { this.objects.clear(); this.requests.length = 0; this.failures.clear(); this.denied = false; this.cors = null; this.lifecycle = null; this.configAccess = "ok"; this.publicRead = false; }

  private matchCors(origin: string, method: string, reqHeaders: string[]) {
    return this.cors?.find((r) => (r.origins.includes("*") || r.origins.includes(origin)) && r.methods.includes(method) && reqHeaders.every((h) => r.headers.some((x) => x === "*" || x.toLowerCase() === h)));
  }
  last(method?: string) { const r = method ? this.requests.filter((x) => x.method === method) : this.requests; return r[r.length - 1]; }

  // ------------------------------------------------------------------ protocol
  private async handle(req: http.IncomingMessage, res: http.ServerResponse) {
    const chunks: Buffer[] = []; for await (const c of req) chunks.push(c as Buffer);
    const body = Buffer.concat(chunks);
    const u = new URL(req.url ?? "/", "http://fake");
    const method = (req.method ?? "GET").toUpperCase();
    const query: Record<string, string> = {}; u.searchParams.forEach((v, k) => { query[k] = v; });
    const headers: Record<string, string> = {}; for (const [k, v] of Object.entries(req.headers)) headers[k] = Array.isArray(v) ? v.join(", ") : String(v ?? "");
    const rec: Recorded = { method, path: u.pathname, query, headers, auth: "none", status: 0 };
    if (this.record) this.requests.push(rec);
    const reply = (status: number, data: Buffer | string = "", extra: Record<string, string> = {}) => {
      rec.status = status;
      const buf = Buffer.isBuffer(data) ? data : Buffer.from(data);
      res.statusCode = status;
      for (const [k, v] of Object.entries(extra)) res.setHeader(k, v);
      if (!res.hasHeader("content-length")) res.setHeader("content-length", String(buf.length));
      res.end(method === "HEAD" ? undefined : buf);
    };
    const error = (status: number, code: string, msg = "") => reply(status, `<?xml version="1.0" encoding="UTF-8"?><Error><Code>${code}</Code><Message>${xmlEscape(msg)}</Message></Error>`, { "content-type": "application/xml" });

    const inj = this.failures.get(method);
    if (inj && inj.left > 0) { inj.left--; return error(inj.status, inj.status >= 500 ? "InternalError" : "Injected"); }
    if (method === "OPTIONS") {                                                   // CORS preflight: never authenticated (browsers send no credentials)
      const origin = headers["origin"] ?? "", want = (headers["access-control-request-method"] ?? "").toUpperCase();
      const asked = (headers["access-control-request-headers"] ?? "").split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
      const rule = origin && want ? this.matchCors(origin, want, asked) : undefined;
      if (!rule) return error(403, "CORSForbidden", "CORSResponse: this CORS request is not allowed");
      return reply(200, "", { "access-control-allow-origin": rule.origins.includes("*") ? "*" : origin, "access-control-allow-methods": rule.methods.join(", "), "access-control-allow-headers": asked.join(", "), "access-control-max-age": String(rule.maxAge ?? 0), vary: "Origin" });
    }
    const auth = this.verify(method, u.pathname, query, headers, body);
    rec.auth = auth.kind;
    const anonymousOk = !auth.ok && this.publicRead && (method === "GET" || method === "HEAD") && !headers["authorization"] && !query["X-Amz-Signature"];
    if (!auth.ok && !anonymousOk) return error(403, auth.code, auth.msg);
    if (this.denied) return error(403, "AccessDenied", "token has no permission");
    const parts = decodeURIComponent(u.pathname).split("/").filter((x) => x !== "");
    if (parts[0] !== this.bucket) return error(404, "NoSuchBucket");
    const key = parts.slice(1).join("/");

    if (method === "PUT" && key) {
      const declared = headers["x-amz-content-sha256"] ?? "";
      if (declared.startsWith("STREAMING-") || /aws-chunked/i.test(headers["content-encoding"] ?? "") || headers["x-amz-trailer"]) return error(501, "NotImplemented", "streaming / aws-chunked uploads are not supported");
      if (/^[0-9a-f]{64}$/.test(declared) && declared !== sha256hex(body)) return error(400, "BadDigest", "payload hash mismatch");
      const kept: Record<string, string> = {};
      for (const h of ["content-type", "content-length", "cache-control", "content-disposition"]) if (headers[h] !== undefined) kept[h] = headers[h];
      this.objects.set(key, { body, modified: Date.now() / 1000, headers: kept });
      return reply(200, "", { etag: `"${createHash("md5").update(body).digest("hex")}"` });
    }
    if (method === "GET" && !key && ("cors" in query || "lifecycle" in query)) {
      if (this.configAccess === "denied") return error(403, "AccessDenied", "token cannot read bucket settings");
      if (this.configAccess === "unsupported") return error(501, "NotImplemented", "bucket settings are not supported");
      if ("cors" in query) {
        if (!this.cors) return error(404, "NoSuchCORSConfiguration");
        const li = (t: string, xs: string[]) => xs.map((x) => `<${t}>${xmlEscape(x)}</${t}>`).join("");
        return reply(200, `<?xml version="1.0" encoding="UTF-8"?><CORSConfiguration>${this.cors.map((r) => `<CORSRule>${li("AllowedOrigin", r.origins)}${li("AllowedMethod", r.methods)}${li("AllowedHeader", r.headers)}${li("ExposeHeader", r.expose)}${r.maxAge !== undefined ? `<MaxAgeSeconds>${r.maxAge}</MaxAgeSeconds>` : ""}</CORSRule>`).join("")}</CORSConfiguration>`, { "content-type": "application/xml" });
      }
      if (!this.lifecycle) return error(404, "NoSuchLifecycleConfiguration");
      return reply(200, `<?xml version="1.0" encoding="UTF-8"?><LifecycleConfiguration>${this.lifecycle.map((r) => `<Rule><ID>${xmlEscape(r.id)}</ID><Filter><Prefix>${xmlEscape(r.prefix)}</Prefix></Filter><Status>${r.enabled === false ? "Disabled" : "Enabled"}</Status><Expiration><Days>${r.days}</Days></Expiration></Rule>`).join("")}</LifecycleConfiguration>`, { "content-type": "application/xml" });
    }
    if ((method === "GET" || method === "HEAD") && key) {
      const o = this.objects.get(key);
      if (!o) return error(404, "NoSuchKey");
      const extra: Record<string, string> = { "content-type": query["response-content-type"] ?? o.headers["content-type"] ?? "binary/octet-stream", etag: `"${createHash("md5").update(o.body).digest("hex")}"`, "accept-ranges": "bytes", "last-modified": new Date(o.modified * 1000).toUTCString() };
      if (query["response-content-disposition"]) extra["content-disposition"] = query["response-content-disposition"];
      const corsRule = headers["origin"] ? this.matchCors(headers["origin"], method, []) : undefined;
      if (corsRule) { extra["access-control-allow-origin"] = corsRule.origins.includes("*") ? "*" : headers["origin"]; extra["access-control-expose-headers"] = corsRule.expose.join(", "); extra["vary"] = "Origin"; }
      const range = /^bytes=(\d*)-(\d*)$/.exec(headers["range"] ?? "");
      if (range && (range[1] !== "" || range[2] !== "")) {
        const size = o.body.length;
        let a = range[1] === "" ? Math.max(0, size - Number(range[2])) : Number(range[1]);
        let b = range[1] === "" || range[2] === "" ? size - 1 : Math.min(Number(range[2]), size - 1);
        if (a >= size || a > b) return reply(416, "", { "content-range": `bytes */${size}` });
        return reply(206, o.body.subarray(a, b + 1), { ...extra, "content-range": `bytes ${a}-${b}/${size}` });
      }
      return reply(200, o.body, extra);
    }
    if (method === "DELETE" && key) { this.objects.delete(key); return reply(204); }
    if (method === "GET" && !key && query["list-type"] === "2") {
      const prefix = query["prefix"] ?? "";
      const max = Math.min(Number(query["max-keys"] ?? this.pageSize) || this.pageSize, this.pageSize);
      const all = [...this.objects.keys()].filter((k) => k.startsWith(prefix)).sort();
      const start = query["continuation-token"] ? Number(Buffer.from(query["continuation-token"], "base64").toString()) : 0;
      const page = all.slice(start, start + max), more = start + max < all.length;
      const items = page.map((k) => `<Contents><Key>${xmlEscape(k)}</Key><LastModified>${new Date(this.objects.get(k)!.modified * 1000).toISOString()}</LastModified><Size>${this.objects.get(k)!.body.length}</Size></Contents>`).join("");
      const next = more ? `<NextContinuationToken>${Buffer.from(String(start + max)).toString("base64")}</NextContinuationToken>` : "";
      return reply(200, `<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>${this.bucket}</Name><Prefix>${xmlEscape(prefix)}</Prefix><KeyCount>${page.length}</KeyCount><MaxKeys>${max}</MaxKeys><IsTruncated>${more}</IsTruncated>${items}${next}</ListBucketResult>`, { "content-type": "application/xml" });
    }
    return error(400, "InvalidRequest");
  }

  /** AWS Signature V4, header or query form, written from the specification (not from either client). */
  private verify(method: string, pathname: string, query: Record<string, string>, headers: Record<string, string>, body: Buffer): { ok: true; kind: "header" | "query" } | { ok: false; kind: "none"; code: string; msg: string } {
    const fail = (code: string, msg: string) => ({ ok: false as const, kind: "none" as const, code, msg });
    let credential: string, signedHeaders: string, signature: string, amzDate: string, payloadHash: string, kind: "header" | "query", expires = 0;
    if (query["X-Amz-Algorithm"]) {
      kind = "query";
      if (query["X-Amz-Algorithm"] !== "AWS4-HMAC-SHA256") return fail("AuthorizationQueryParametersError", "algorithm");
      credential = query["X-Amz-Credential"] ?? ""; signedHeaders = query["X-Amz-SignedHeaders"] ?? ""; signature = query["X-Amz-Signature"] ?? ""; amzDate = query["X-Amz-Date"] ?? ""; expires = Number(query["X-Amz-Expires"] ?? 0);
      payloadHash = "UNSIGNED-PAYLOAD";
      if (!/^\d{8}T\d{6}Z$/.test(amzDate) || !(expires > 0 && expires <= 604800)) return fail("AuthorizationQueryParametersError", "date or expires");
      if (Date.now() / 1000 > parseAmzDate(amzDate) + expires) return fail("AccessDenied", "Request has expired");
    } else if (headers["authorization"]) {
      kind = "header";
      const m = /^AWS4-HMAC-SHA256 Credential=([^,]+), SignedHeaders=([^,]+), Signature=([0-9a-f]{64})$/.exec(headers["authorization"]);
      if (!m) return fail("AuthorizationHeaderMalformed", "authorization header");
      [, credential, signedHeaders, signature] = m;
      amzDate = headers["x-amz-date"] ?? ""; payloadHash = headers["x-amz-content-sha256"] ?? "";
      if (!/^\d{8}T\d{6}Z$/.test(amzDate)) return fail("AccessDenied", "x-amz-date missing");
      if (Math.abs(Date.now() / 1000 - parseAmzDate(amzDate)) > this.maxSkewSeconds) return fail("RequestTimeTooSkewed", "clock skew");
      if (!payloadHash) return fail("AccessDenied", "x-amz-content-sha256 missing");
    } else return fail("AccessDenied", "anonymous requests are refused (the bucket is private)");
    const [ak, date, region, service, term] = credential.split("/");
    if (ak !== this.accessKeyId) return fail("InvalidAccessKeyId", "unknown access key");
    if (region !== this.region || service !== "s3" || term !== "aws4_request" || date !== amzDate.slice(0, 8)) return fail("AuthorizationHeaderMalformed", "credential scope");
    const names = signedHeaders.split(";");
    if (!names.includes("host") || names.some((n) => n !== n.toLowerCase())) return fail("AccessDenied", "signed headers");
    const canonicalHeaders = names.map((n) => `${n}:${(headers[n] ?? "").trim().replace(/\s+/g, " ")}\n`).join("");
    const canonicalQuery = Object.entries(query).filter(([k]) => k !== "X-Amz-Signature").map(([k, v]) => [enc(k), enc(v)]).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] < b[1] ? -1 : 1)).map(([k, v]) => `${k}=${v}`).join("&");
    const canonicalUri = pathname.split("/").map((s) => enc(decodeURIComponent(s))).join("/");
    const canonical = [method, canonicalUri, canonicalQuery, canonicalHeaders, signedHeaders, payloadHash].join("\n");
    const scope = `${date}/${region}/s3/aws4_request`;
    const sts = ["AWS4-HMAC-SHA256", amzDate, scope, sha256hex(canonical)].join("\n");
    const key = hmac(hmac(hmac(hmac("AWS4" + this.secretAccessKey, date), region), "s3"), "aws4_request");
    const expected = hmac(key, sts).toString("hex");
    const a = Buffer.from(expected), b = Buffer.from(signature);
    if (a.length !== b.length || !timingSafeEqual(a, b)) return fail("SignatureDoesNotMatch", "the request signature does not match");
    void body;
    return { ok: true, kind };
  }
}
