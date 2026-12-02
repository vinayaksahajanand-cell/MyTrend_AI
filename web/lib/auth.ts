// Authentication: verifies a Supabase Auth access token (JWT). Authorization is the user id (`sub`): every job query is filtered by it, and the database role adds a second wall (row-level security).
// FAILS CLOSED: with no verification key configured nothing is accepted. There is NO "accept any token" mode in this code (the mock server had one; this does not).
// Supported key setups (exactly one): AUTH_JWT_SECRET (HS256, Supabase "JWT secret") or AUTH_JWKS_URL (asymmetric keys, RS256/ES256/EdDSA, fetched at run time).
import { createHash } from "node:crypto";
import { createRemoteJWKSet, jwtVerify, type JWTPayload } from "jose";
import { ApiError } from "./errors";
import { USER_RE } from "./jobs";

export interface AuthConfig {
  issuer: string;                 // e.g. https://<project-ref>.supabase.co/auth/v1
  audience: string;               // Supabase uses "authenticated"
  secret?: string;                // HS256 shared secret (min 32 characters)
  jwksUrl?: string;
  allowAnonymous?: boolean;       // Supabase anonymous sign-ins carry is_anonymous=true; refused unless explicitly allowed
}

export type Verifier = (token: string) => Promise<{ userId: string }>;

/** A short, irreversible fingerprint of a secret (first 10 hex characters of its SHA-256) so two configurations can be compared without ever printing the secret. */
export function fingerprint(secret: string | undefined): string {
  return secret ? createHash("sha256").update(secret).digest("hex").slice(0, 10) : "(unset)";
}

/** Why jose refused a token, as a fixed label for the SERVER LOG only (the client always gets the same 401). Never contains the token or any secret. */
export function rejectReason(e: unknown): string {
  const code = (e as { code?: string })?.code;
  const claim = (e as { claim?: string })?.claim;
  switch (code) {
    case "ERR_JWS_SIGNATURE_VERIFICATION_FAILED": return "signature (the token was signed with a different key than this server verifies with)";
    case "ERR_JWT_EXPIRED": return "expired";
    case "ERR_JWT_CLAIM_VALIDATION_FAILED": return "claim:" + (typeof claim === "string" && /^[a-z_]{1,20}$/.test(claim) ? claim : "?") + " (issuer, audience or time does not match this server's settings)";
    case "ERR_JOSE_ALG_NOT_ALLOWED": return "algorithm";
    case "ERR_JWS_INVALID": case "ERR_JWT_INVALID": return "malformed";
    case "ERR_JWKS_NO_MATCHING_KEY": return "no matching key in the JWKS";
    default: return "other";
  }
}

export function createVerifier(cfg: AuthConfig): Verifier {
  if (!cfg.issuer || !cfg.audience) throw new Error("auth configuration incomplete: issuer and audience are required");
  if (!!cfg.secret === !!cfg.jwksUrl) throw new Error("auth configuration: set exactly one of AUTH_JWT_SECRET or AUTH_JWKS_URL");
  if (cfg.secret !== undefined && cfg.secret.length < 32) throw new Error("auth configuration: AUTH_JWT_SECRET is too short (at least 32 characters)");
  const key = cfg.secret ? new TextEncoder().encode(cfg.secret) : undefined;
  const jwks = cfg.jwksUrl ? createRemoteJWKSet(new URL(cfg.jwksUrl)) : undefined;
  const algorithms = cfg.secret ? ["HS256"] : ["RS256", "ES256", "EdDSA"];       // never "none", never mixed

  return async (token: string) => {
    let payload: JWTPayload;
    try {
      const opts = { issuer: cfg.issuer, audience: cfg.audience, algorithms, clockTolerance: 5 };
      const res = key ? await jwtVerify(token, key, opts) : await jwtVerify(token, jwks!, opts);
      payload = res.payload;
    } catch (e) {
      console.warn(`auth_rejected reason=${rejectReason(e)}`);                  // operators only: the log says why, the CLIENT never learns it (always the same 401 below)
      throw new ApiError("UNAUTHENTICATED", "token rejected");
    }
    const sub = payload.sub;
    if (typeof sub !== "string" || !USER_RE.test(sub)) throw new ApiError("UNAUTHENTICATED", "bad subject");
    if (payload.role !== undefined && payload.role !== "authenticated") throw new ApiError("UNAUTHENTICATED", "not a signed-in user");
    if ((payload as Record<string, unknown>).is_anonymous === true && !cfg.allowAnonymous) throw new ApiError("UNAUTHENTICATED", "anonymous user");
    return { userId: sub };
  };
}

/** The bearer token of a request, or UNAUTHENTICATED. */
export function bearerToken(req: Request): string {
  const h = req.headers.get("authorization") ?? "";
  const m = /^Bearer ([A-Za-z0-9\-._~+/]+=*)$/i.exec(h);           // RFC 7235: the scheme name is case-insensitive (many HTTP libraries send lowercase "bearer")
  if (!m) throw new ApiError("UNAUTHENTICATED", "missing or malformed Authorization header");
  return m[1];
}
