// HTTP plumbing shared by every route: authentication, CORS, security headers, one error envelope, and a bounded multipart reader.
// Error envelope (docs/API_HANDOFF/openapi.yaml): {"error": {"code", "message", "category"}}. The message is a fixed user-safe sentence; internal detail is never sent.
import { randomUUID } from "node:crypto";
import { bearerToken } from "./auth";
import { ApiError, errorBody } from "./errors";
import { clientIp } from "./ratelimit";
import { getRuntime, type Runtime } from "./runtime";
import { LIMITS } from "./validation";

export interface Ctx { req: Request; rt: Runtime; userId: string; params: Record<string, string>; requestId: string; partnerKey: string | null }
type Handler = (c: Ctx) => Promise<Response>;
type RouteParams = Record<string, string | string[]>;
type RouteCtx = { params?: Promise<RouteParams> | RouteParams };

const BASE_HEADERS: Record<string, string> = {
  "Cache-Control": "no-store",                 // job state and links must never be cached by a proxy or the browser
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cross-Origin-Resource-Policy": "cross-origin",
};

function corsHeaders(req: Request, rt: Runtime | null): Record<string, string> {
  const origin = req.headers.get("origin");
  if (!origin || !rt) return {};
  const ok = rt.corsOrigins.includes("*") || rt.corsOrigins.includes(origin);
  if (!ok) return {};
  return { "Access-Control-Allow-Origin": rt.corsOrigins.includes("*") ? "*" : origin, "Vary": "Origin", "Access-Control-Expose-Headers": "X-Request-Id, Retry-After" };      // a browser can read a header cross-origin only if it is exposed (the app needs Retry-After on 429)
}

export function json(body: unknown, status = 200, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json; charset=utf-8", ...BASE_HEADERS, ...extra } });
}

function fail(e: unknown, requestId: string): Response {
  if (e instanceof ApiError) {
    const extra: Record<string, string> = { "X-Request-Id": requestId };
    if (e.retryAfterSeconds) extra["Retry-After"] = String(e.retryAfterSeconds);
    return json(errorBody(e.code, e.publicMessage), e.status, extra);
  }
  console.error("api_error", requestId, (e as Error)?.name ?? "unknown");          // class name only: messages can contain data
  return json(errorBody("INTERNAL"), 500, { "X-Request-Id": requestId });
}

/** Wraps a handler. auth=false for public routes (health). partnerOnly=true: only a partner key (mtk_) is accepted, and the X-Mytrend-End-User header is optional
 * (the routes are about the KEY's own templates, not an end user's jobs). defaultEndUser: a partner key without the X-Mytrend-End-User header is treated as that one end user (used by the
 * simple routes, so a partner needs only the key; a key that DOES send the header still gets its own isolated user). A partner key may be sent as `X-API-Key: mtk_...` instead of a Bearer token. Never throws. */
export function route(handler: Handler, opts: { auth?: boolean; partnerOnly?: boolean; defaultEndUser?: string } = {}) {
  const auth = opts.auth !== false;
  return async (req: Request, rc: RouteCtx = {}): Promise<Response> => {
    const requestId = randomUUID();
    let rt: Runtime | null = null;
    let res: Response;
    try {
      try { rt = getRuntime(); } catch { throw new ApiError("SERVICE_UNAVAILABLE", "runtime not configured"); }      // fail closed, no details
      let userId = "";
      const limited = (v: { ok: boolean; retryAfterSeconds?: number }) => {
        if (v.ok) return;
        const err = new ApiError("RATE_LIMITED", "rate limit");
        err.retryAfterSeconds = v.retryAfterSeconds;
        throw err;
      };
      if (rt.limiter) limited(rt.limiter.checkIp(clientIp(req, rt.trustProxy === true)));       // before authentication: bounds guessing and token-verification load
      let partnerKey: string | null = null;
      if (auth) {
        const apiKey = req.headers.get("x-api-key");
        const tok = apiKey !== null ? apiKey.trim() : bearerToken(req);                 // X-API-Key is for partner keys only; without it the Bearer token is read exactly as before
        if (apiKey !== null && !tok.startsWith("mtk_")) throw new ApiError("UNAUTHENTICATED", "a partner key is required");
        if (opts.partnerOnly && !tok.startsWith("mtk_")) throw new ApiError("UNAUTHENTICATED", "a partner key is required");
        if (tok.startsWith("mtk_")) {                                    // a partner API key (server-to-server); a normal user token never starts with mtk_
          if (!rt.partners) throw new ApiError("UNAUTHENTICATED", "partner keys are not enabled");
          const p = rt.partners(tok, req.headers.get("x-mytrend-end-user") ?? (opts.defaultEndUser ?? (opts.partnerOnly ? "_templates" : null)));
          userId = p.userId; partnerKey = p.keyId;
          if (rt.partners.scope) rt.catalog.scopeOf = rt.partners.scope;          // a key limited to some categories sees and uses only those
          if (rt.limiter) limited(rt.limiter.checkUser("key" + partnerKey, req.method === "POST"));       // one bucket for the whole key, on top of the per-end-user bucket below
        } else userId = (await rt.verify(tok)).userId;
      }
      if (auth && rt.limiter) limited(rt.limiter.checkUser(userId, req.method === "POST"));
      const params = Object.fromEntries(Object.entries((await rc.params) ?? {}).map(([k, v]) => [k, Array.isArray(v) ? v.join("/") : v]));
      res = await handler({ req, rt, userId, params, requestId, partnerKey });
    } catch (e) {
      res = fail(e, requestId);
    }
    const h = new Headers(res.headers);
    for (const [k, v] of Object.entries({ ...BASE_HEADERS, ...corsHeaders(req, rt), "X-Request-Id": requestId })) if (!h.has(k)) h.set(k, v);
    return new Response(res.body, { status: res.status, headers: h });
  };
}

/** CORS preflight for a route (the browser sends it before an upload with an Authorization header). */
export const preflight = async (req: Request): Promise<Response> => {
  let rt: Runtime | null = null;
  try { rt = getRuntime(); } catch { /* no CORS without a runtime */ }
  const cors = corsHeaders(req, rt);
  if (!cors["Access-Control-Allow-Origin"]) return new Response(null, { status: 204, headers: BASE_HEADERS });
  return new Response(null, { status: 204, headers: { ...BASE_HEADERS, ...cors, "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS", "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Mytrend-Device, X-Mytrend-Device-Name", "Access-Control-Max-Age": "600" } });
};

/** Reads the body with a hard byte limit, even when Content-Length is missing or lies (chunked uploads). */
export async function readBodyLimited(req: Request, max = LIMITS.maxBodyBytes): Promise<Buffer> {
  const declared = Number(req.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > max) throw new ApiError("IMAGE_TOO_LARGE", `declared body ${declared} bytes`);
  if (!req.body) return Buffer.alloc(0);
  const chunks: Buffer[] = [];
  let total = 0;
  const reader = req.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > max) { await reader.cancel().catch(() => undefined); throw new ApiError("IMAGE_TOO_LARGE", "body exceeds the limit"); }
    chunks.push(Buffer.from(value));
  }
  return Buffer.concat(chunks);
}

export interface JobForm { templateId: string | null; ageConfirmed: boolean; ageConfirmed2: boolean | null; rightsConfirmed?: boolean; rightsConfirmed2?: boolean | null; photo: Buffer | null; photo2: Buffer | null; extra?: Record<string, string> }

const TEXT_FIELDS = new Set(["template_id", "age_confirmed", "age_confirmed_2", "rights_confirmed", "rights_confirmed_2"]);
const FILE_FIELDS = new Set(["photo", "photo_2"]);

/** Parses the multipart upload strictly: only the documented fields, each once, text where text is expected and a file where a file is expected. */
export async function parseJobForm(req: Request, o: { aliases?: Record<string, string>; extraText?: readonly string[] } = {}): Promise<JobForm> {
  const ct = req.headers.get("content-type") ?? "";
  if (!/^multipart\/form-data;\s*boundary=/i.test(ct)) throw new ApiError("INVALID_REQUEST", "not multipart/form-data", 415);
  const body = await readBodyLimited(req);
  let fd: FormData;
  try { fd = await new Response(new Uint8Array(body), { headers: { "content-type": ct } }).formData(); } catch { throw new ApiError("INVALID_REQUEST", "unparseable multipart body"); }
  const seen = new Set<string>();
  const text: Record<string, string> = {};
  const files: Record<string, Buffer> = {};
  const extraNames = new Set(o.extraText ?? []), extra: Record<string, string> = {};
  for (const [rawName, value] of fd.entries()) {
    const name = o.aliases?.[rawName] ?? rawName;                       // the simple API names the photos image / image_2; they are the same fields, and sending both spellings is a repeat
    if (typeof value === "string" && extraNames.has(name)) {            // extra text fields (the simple API's `category`): at most once, short, kept apart from the job fields
      if (seen.has(name) || value.length > 64) throw new ApiError("INVALID_REQUEST", "bad text field");
      seen.add(name); extra[name] = value.trim(); continue;
    }
    if (seen.has(name) || !(TEXT_FIELDS.has(name) || FILE_FIELDS.has(name))) throw new ApiError("INVALID_REQUEST", `unexpected or repeated field ${name.slice(0, 20)}`);
    seen.add(name);
    if (typeof value === "string") {
      if (!TEXT_FIELDS.has(name) || value.length > 64) throw new ApiError("INVALID_REQUEST", "bad text field");
      text[name] = value.trim();
    } else {
      if (!FILE_FIELDS.has(name)) throw new ApiError("INVALID_REQUEST", "a file where text was expected");
      files[name] = Buffer.from(await value.arrayBuffer());
    }
  }
  return {
    templateId: text.template_id ?? null,
    ageConfirmed: text.age_confirmed === "true",                         // strict: only the exact text "true" counts (worker/service.py requires a literal True)
    ageConfirmed2: "age_confirmed_2" in text ? text.age_confirmed_2 === "true" : null,
    rightsConfirmed: text.rights_confirmed === "true",                   // same strictness as the 18+ field
    rightsConfirmed2: "rights_confirmed_2" in text ? text.rights_confirmed_2 === "true" : null,
    photo: files.photo ?? null,
    photo2: files.photo_2 ?? null,
    ...(o.extraText ? { extra } : {}),
  };
}

/** Parses a small JSON object body (the report). Strict: JSON content type, at most `max` bytes, one object. Every failure is the same 400 INVALID_REQUEST the spec lists for this route. */
export async function parseJsonObject(req: Request, max = 4096): Promise<Record<string, unknown>> {
  if (!/^application\/json(\s*;|$)/i.test(req.headers.get("content-type") ?? "")) throw new ApiError("INVALID_REQUEST", "not application/json");
  let body: Buffer;
  try { body = await readBodyLimited(req, max); } catch { throw new ApiError("INVALID_REQUEST", "body too large"); }
  let v: unknown;
  try { v = JSON.parse(body.toString("utf8")); } catch { throw new ApiError("INVALID_REQUEST", "unparseable JSON"); }
  if (v === null || typeof v !== "object" || Array.isArray(v)) throw new ApiError("INVALID_REQUEST", "JSON body must be an object");
  return v as Record<string, unknown>;
}
