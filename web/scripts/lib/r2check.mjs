// Owner-run verification of a REAL S3-compatible bucket (Cloudflare R2) from the API's side. Tested against the loopback fake in test/helpers_fake_s3.ts (test/r2_check.test.ts); NOT yet run against a real bucket.
// It writes only SYNTHETIC bytes (a text marker followed by a pattern, never an image) under random keys that follow the API's key rules, and deletes everything it created.
// Every check prints PASS, FAIL or SKIP. SKIP = not verified (for example the token may not read bucket settings): a SKIP is NOT a pass. Nothing secret is ever printed: all output goes through a redactor
// that removes the secret, the key id, the endpoint host and the bucket name, error details are reduced to an error name and an HTTP status, and presigned links are never printed.
import { DeleteObjectCommand, GetBucketCorsCommand, GetBucketLifecycleConfigurationCommand, GetObjectCommand, HeadObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { randomBytes } from "node:crypto";

const hex24 = () => randomBytes(12).toString("hex");
const statusOf = (e) => e?.$metadata?.httpStatusCode;
const REFUSED = [401, 403];
const lower = (xs) => (xs ?? []).map((x) => String(x).toLowerCase());

export function makeRedactor(values) {
  const list = values.filter((v) => typeof v === "string" && v.length >= 3).sort((a, b) => b.length - a.length);
  return (text) => list.reduce((t, v) => t.split(v).join("***"), String(text));
}

/** Names of the checks, in order (used by --plan and by the tests; no network). */
export const CHECK_NAMES = [
  "put an uploads/ object (synthetic bytes)", "put an outputs/ object (synthetic bytes)", "head: the object exists", "head: a missing key is exactly HTTP 404",
  "presigned GET: bytes identical, video/mp4, attachment", "presigned GET: Range answers 206 with the right Content-Range", "presigned GET: Range beyond the end answers 416",
  "presigned link with a tampered signature is refused", "presigned link used for another key is refused", "expired presigned link is refused",
  "anonymous GET of an object is refused", "anonymous bucket listing is refused", "wrong secret is refused",
  "CORS: browser preflight from each app origin is allowed", "CORS: GET from an app origin carries the allow and expose headers", "CORS: an unknown origin is not allowed",
  "CORS settings read back: GET+HEAD, Range, exposed headers", "lifecycle read back: uploads/ is deleted after 1 day", "lifecycle read back: outputs/ is deleted after the retention days",
  "lifecycle read back: no rule can touch templates/ or the whole bucket",
  "delete removes the object (head is 404 afterwards)", "delete of a missing key is idempotent", "cleanup: nothing created is left behind",
];

/**
 * cfg: { endpoint, bucket, accessKeyId, secretAccessKey, region?, origins?: string[], retentionDays?: number|null, skipConfig?: boolean }
 * io:  { out?: (line) => void, fetchFn?: typeof fetch }
 * Returns { pass, fail, skip, results: [{ name, status: "PASS"|"FAIL"|"SKIP", note, ms }] }.
 */
export async function runR2Check(cfg, io = {}) {
  const wrongSecret = cfg.secretAccessKey + "x";
  const endpointUrl = new URL(cfg.endpoint);
  const redact = makeRedactor([cfg.secretAccessKey, wrongSecret, cfg.accessKeyId, endpointUrl.host, endpointUrl.hostname, cfg.bucket]);
  const out = (line) => (io.out ?? console.log)(redact(line));
  const doFetch = io.fetchFn ?? fetch;
  const origins = cfg.origins ?? [];
  const mk = (secret) => new S3Client({ region: cfg.region ?? "auto", endpoint: cfg.endpoint, forcePathStyle: true, maxAttempts: 2,
    credentials: { accessKeyId: cfg.accessKeyId, secretAccessKey: secret }, requestChecksumCalculation: "WHEN_REQUIRED", responseChecksumValidation: "WHEN_REQUIRED" });
  const client = mk(cfg.secretAccessKey), wrongClient = mk(wrongSecret);
  const results = [];
  const created = [];

  const note = (e) => {                                                                // an error name and a status only: an SDK message could contain the endpoint
    const code = e?.cause?.code ?? e?.code;
    return `${e?.name ?? "Error"}${statusOf(e) ? ` http ${statusOf(e)}` : ""}${typeof code === "string" ? ` ${code}` : ""}`;
  };
  async function check(name, fn) {
    const t0 = Date.now();
    let r;
    try { r = await fn(); } catch (e) { r = { status: "FAIL", note: note(e) }; }
    const status = r.status ?? (r.ok ? "PASS" : "FAIL");
    results.push({ name, status, note: r.note ?? "", ms: Date.now() - t0 });
    out(`${status}  ${name.padEnd(70)} ${String(Date.now() - t0).padStart(5)} ms${r.note ? `   <- ${r.note}` : ""}`);
    return status === "PASS";
  }
  const ok = (cond, why = "") => (cond ? { status: "PASS" } : { status: "FAIL", note: why });
  const skip = (why) => ({ status: "SKIP", note: why });
  async function statusOfCall(fn) {                                                    // HTTP status of an SDK call whether it succeeds or fails with an HTTP error
    try { const r = await fn(); return r.$metadata?.httpStatusCode ?? 200; } catch (e) { const s = statusOf(e); if (s === undefined) throw e; return s; }
  }
  const http = async (url, init = {}) => {
    const r = await doFetch(url, { redirect: "manual", signal: AbortSignal.timeout(20000), ...init });
    const body = Buffer.from(await r.arrayBuffer());
    return { status: r.status, headers: r.headers, body };
  };

  const upKey = `uploads/${hex24()}.png`, outKey = `outputs/${hex24()}.mp4`, otherKey = `outputs/${hex24()}.mp4`, missingKey = `outputs/${hex24()}.mp4`;
  const marker = Buffer.from("MYTREND-R2-CHECK synthetic test bytes, not an image\n");
  const payload = Buffer.concat([marker, Buffer.from(Array.from({ length: 65536 - marker.length }, (_, i) => (i * 7 + 3) & 255))]);
  const presign = (key, extra = {}) => getSignedUrl(client, new GetObjectCommand({ Bucket: cfg.bucket, Key: key, ResponseContentType: "video/mp4", ResponseContentDisposition: 'attachment; filename="mytrend-check.mp4"' }), { expiresIn: 300, ...extra });
  const objectUrl = (key) => `${cfg.endpoint.replace(/\/$/, "")}/${cfg.bucket}/${key}`;
  const put = async (key) => { await client.send(new PutObjectCommand({ Bucket: cfg.bucket, Key: key, Body: payload })); created.push(key); };

  let putUp = false, putOut = false, link = "";
  try {
    putUp = await check(CHECK_NAMES[0], async () => { await put(upKey); return { status: "PASS" }; });
    putOut = await check(CHECK_NAMES[1], async () => { await put(outKey); await put(otherKey); return { status: "PASS" }; });
    const needsPut = skip("needs the put checks to pass first");

    await check(CHECK_NAMES[2], async () => (putUp ? ok((await statusOfCall(() => client.send(new HeadObjectCommand({ Bucket: cfg.bucket, Key: upKey })))) === 200, "head did not answer 200") : needsPut));
    await check(CHECK_NAMES[3], async () => { const s = await statusOfCall(() => client.send(new HeadObjectCommand({ Bucket: cfg.bucket, Key: missingKey }))); return ok(s === 404, `answered ${s}, the API must see exactly 404`); });

    if (putOut) link = await presign(outKey);
    await check(CHECK_NAMES[4], async () => {
      if (!putOut) return needsPut;
      const r = await http(link);
      const cd = r.headers.get("content-disposition") ?? "";
      if (r.status !== 200) return { status: "FAIL", note: `status ${r.status}` };
      if (!r.body.equals(payload)) return { status: "FAIL", note: "bytes differ" };
      if (r.headers.get("content-type") !== "video/mp4") return { status: "FAIL", note: "content-type is not video/mp4 (response-content-type override not honoured)" };
      return ok(/^attachment/i.test(cd), "content-disposition is not attachment (response-content-disposition override not honoured)");
    });
    await check(CHECK_NAMES[5], async () => {
      if (!putOut) return needsPut;
      const r = await http(link, { headers: { range: "bytes=1000-1999" } });
      if (r.status !== 206) return { status: "FAIL", note: `status ${r.status}` };
      if (!r.body.equals(payload.subarray(1000, 2000))) return { status: "FAIL", note: "range bytes differ" };
      return ok(r.headers.get("content-range") === `bytes 1000-1999/${payload.length}`, "content-range is wrong");
    });
    await check(CHECK_NAMES[6], async () => { if (!putOut) return needsPut; const r = await http(link, { headers: { range: `bytes=${payload.length + 1000}-` } }); return ok(r.status === 416, `status ${r.status}`); });
    await check(CHECK_NAMES[7], async () => {
      if (!putOut) return needsPut;
      const u = new URL(link); const sig = u.searchParams.get("X-Amz-Signature") ?? "";
      u.searchParams.set("X-Amz-Signature", (sig[0] === "0" ? "1" : "0") + sig.slice(1));
      const r = await http(u.toString()); return ok(REFUSED.includes(r.status), `status ${r.status}`);
    });
    await check(CHECK_NAMES[8], async () => {
      if (!putOut) return needsPut;
      const u = new URL(link); u.pathname = u.pathname.replace(outKey, otherKey);
      const r = await http(u.toString()); return ok(REFUSED.includes(r.status), `status ${r.status}`);
    });
    await check(CHECK_NAMES[9], async () => {
      if (!putOut) return needsPut;
      const old = await presign(outKey, { expiresIn: 60, signingDate: new Date(Date.now() - 600_000) });                // signed 10 minutes ago, valid for 1 minute
      const r = await http(old); return ok(REFUSED.includes(r.status), `status ${r.status}`);
    });
    await check(CHECK_NAMES[10], async () => { if (!putOut) return needsPut; const r = await http(objectUrl(outKey)); return ok(REFUSED.includes(r.status), `status ${r.status} (the bucket must not be public)`); });
    await check(CHECK_NAMES[11], async () => { const r = await http(`${cfg.endpoint.replace(/\/$/, "")}/${cfg.bucket}?list-type=2&max-keys=1`); return ok(REFUSED.includes(r.status), `status ${r.status} (the bucket must not be public)`); });
    await check(CHECK_NAMES[12], async () => {
      if (!putUp) return needsPut;
      const s = await statusOfCall(() => wrongClient.send(new HeadObjectCommand({ Bucket: cfg.bucket, Key: upKey })));
      return ok(REFUSED.includes(s), `status ${s}`);
    });

    // ---- CORS (browser playback and download): live preflight, then the settings read back
    const noOrigin = skip("no app origin given (R2_CHECK_ORIGINS)");
    await check(CHECK_NAMES[13], async () => {
      if (!putOut) return needsPut;
      if (!origins.length) return noOrigin;
      for (const origin of origins) {
        const r = await http(link, { method: "OPTIONS", headers: { origin, "access-control-request-method": "GET", "access-control-request-headers": "range" } });
        const acao = r.headers.get("access-control-allow-origin");
        if (r.status < 200 || r.status > 204) return { status: "FAIL", note: `preflight status ${r.status}` };
        if (acao === "*") return { status: "FAIL", note: "allow-origin is * (restrict it to the exact app origins)" };
        if (acao !== origin) return { status: "FAIL", note: "allow-origin does not echo the app origin" };
        if (!lower((r.headers.get("access-control-allow-methods") ?? "").split(/\s*,\s*/)).includes("get")) return { status: "FAIL", note: "GET not allowed" };
        const h = lower((r.headers.get("access-control-allow-headers") ?? "").split(/\s*,\s*/));
        if (!h.includes("range") && !h.includes("*")) return { status: "FAIL", note: "the Range header is not allowed" };
      }
      return { status: "PASS" };
    });
    await check(CHECK_NAMES[14], async () => {
      if (!putOut) return needsPut;
      if (!origins.length) return noOrigin;
      const r = await http(link, { headers: { origin: origins[0], range: "bytes=0-99" } });
      if (r.status !== 206) return { status: "FAIL", note: `status ${r.status}` };
      if (r.headers.get("access-control-allow-origin") !== origins[0]) return { status: "FAIL", note: "no allow-origin on the media response" };
      const exp = lower((r.headers.get("access-control-expose-headers") ?? "").split(/\s*,\s*/));
      const missing = ["content-length", "content-range", "accept-ranges"].filter((h) => !exp.includes(h));
      return ok(missing.length === 0, `not exposed: ${missing.join(", ")}`);
    });
    await check(CHECK_NAMES[15], async () => {
      if (!putOut) return needsPut;
      const evil = "https://not-allowed.invalid";
      const r = await http(link, { method: "OPTIONS", headers: { origin: evil, "access-control-request-method": "GET", "access-control-request-headers": "range" } });
      const acao = r.headers.get("access-control-allow-origin");
      return ok(acao !== evil && acao !== "*", "an unknown origin was allowed");
    });

    // ---- bucket settings read back (needs a token that may read them; R2 object tokens may not -> SKIP, then use the Cloudflare dashboard)
    const configSkip = (e, what) => skip(`${what}: the token cannot read it (http ${statusOf(e) ?? "?"}); check it in the Cloudflare dashboard`);
    const readConfig = async (cmd, missingName) => {
      try { return { data: await client.send(cmd) }; } catch (e) {
        if (cfg.skipConfig) return { result: skip("skipped by --skip-config") };
        if (statusOf(e) === 404) return { result: { status: "FAIL", note: `${missingName}: nothing is configured` } };
        if ([400, 401, 403, 501].includes(statusOf(e))) return { result: configSkip(e, "bucket settings") };
        throw e;
      }
    };
    let corsRead = null, lcRead = null;
    if (!cfg.skipConfig) { corsRead = await readConfig(new GetBucketCorsCommand({ Bucket: cfg.bucket }), "NoSuchCORSConfiguration"); lcRead = await readConfig(new GetBucketLifecycleConfigurationCommand({ Bucket: cfg.bucket }), "NoSuchLifecycleConfiguration"); }
    const skipped = skip("skipped by --skip-config");
    await check(CHECK_NAMES[16], async () => {
      if (!corsRead) return skipped; if (corsRead.result) return corsRead.result;
      if (!origins.length) return noOrigin;
      const rules = corsRead.data.CORSRules ?? [];
      for (const origin of origins) {
        const rule = rules.find((r) => (r.AllowedOrigins ?? []).includes(origin));
        if (!rule) return { status: "FAIL", note: "an app origin has no rule" };
        const m = lower(rule.AllowedMethods), h = lower(rule.AllowedHeaders), x = lower(rule.ExposeHeaders);
        if (!m.includes("get") || !m.includes("head")) return { status: "FAIL", note: "GET and HEAD must both be allowed" };
        if (!h.includes("range") && !h.includes("*")) return { status: "FAIL", note: "AllowedHeaders lacks Range" };
        const miss = ["content-length", "content-range", "accept-ranges"].filter((e) => !x.includes(e));
        if (miss.length) return { status: "FAIL", note: `ExposeHeaders lacks ${miss.join(", ")}` };
      }
      return { status: "PASS" };
    });
    const activeRules = () => (lcRead.data.Rules ?? []).filter((r) => r.Status === "Enabled" && r.Expiration);
    const prefixOf = (r) => r.Filter?.Prefix ?? r.Prefix ?? "";
    await check(CHECK_NAMES[17], async () => {
      if (!lcRead) return skipped; if (lcRead.result) return lcRead.result;
      const r = activeRules().find((x) => prefixOf(x) === "uploads/");
      if (!r) return { status: "FAIL", note: "no enabled rule for uploads/" };
      return ok(r.Expiration.Days === 1, `expires after ${r.Expiration.Days ?? "?"} days, expected 1`);
    });
    await check(CHECK_NAMES[18], async () => {
      if (!lcRead) return skipped; if (lcRead.result) return lcRead.result;
      const r = activeRules().find((x) => prefixOf(x) === "outputs/");
      if (!r) return { status: "FAIL", note: "no enabled rule for outputs/" };
      if (cfg.retentionDays == null) return { status: "PASS", note: `retention days not given (VIDEO_RETENTION_DAYS); rule says ${r.Expiration.Days}` };
      return ok(r.Expiration.Days === cfg.retentionDays, `rule says ${r.Expiration.Days} days, VIDEO_RETENTION_DAYS is ${cfg.retentionDays}`);
    });
    await check(CHECK_NAMES[19], async () => {
      if (!lcRead) return skipped; if (lcRead.result) return lcRead.result;
      const bad = activeRules().filter((r) => { const p = prefixOf(r); return !(p.startsWith("uploads/") || p.startsWith("outputs/")); });
      return ok(bad.length === 0, `${bad.length} enabled expiring rule(s) outside uploads/ and outputs/ (would delete templates/ or everything)`);
    });

    // ---- delete
    await check(CHECK_NAMES[20], async () => {
      if (!putUp) return needsPut;
      await client.send(new DeleteObjectCommand({ Bucket: cfg.bucket, Key: upKey }));
      const s = await statusOfCall(() => client.send(new HeadObjectCommand({ Bucket: cfg.bucket, Key: upKey })));
      if (s === 404) created.splice(created.indexOf(upKey), 1);
      return ok(s === 404, `head answered ${s}`);
    });
    await check(CHECK_NAMES[21], async () => { const s = await statusOfCall(() => client.send(new DeleteObjectCommand({ Bucket: cfg.bucket, Key: missingKey }))); return ok(s >= 200 && s < 300, `status ${s}`); });
  } finally {
    const left = [];
    for (const key of created) { try { await client.send(new DeleteObjectCommand({ Bucket: cfg.bucket, Key: key })); } catch { left.push(key); } }
    await check(CHECK_NAMES[22], async () => ok(left.length === 0, `could not delete: ${left.join(", ")}  (random synthetic keys; delete them in the dashboard)`));
    client.destroy(); wrongClient.destroy();
  }
  const count = (s) => results.filter((r) => r.status === s).length;
  const summary = { pass: count("PASS"), fail: count("FAIL"), skip: count("SKIP"), results };
  out(`RESULT: ${summary.pass} passed, ${summary.fail} failed, ${summary.skip} skipped${summary.skip ? " (a SKIPPED check is NOT verified)" : ""}`);
  return summary;
}
