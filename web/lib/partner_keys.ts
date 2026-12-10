// Partner API keys for server-to-server use by other apps (public API). Authentication only: every job rule, cap, consent/18+ rule, template review and rate limit of the
// existing API applies unchanged. A partner never sees a user's JWT; it sends `Authorization: Bearer mtk_<id>_<secret>` and `X-Mytrend-End-User: <its own user id>`.
//
// Storage: a JSON file (PARTNER_KEYS_PATH) holding ONLY the SHA-256 of each secret (never the secret), status and metadata. The secret is shown once, by scripts/partner-key.mjs create.
// Isolation: each (key, end user) pair maps to its own internal user id, `p<keyid>_<hash of the end-user id>`, so one partner's users can never read another partner's or a normal
// user's jobs (all job queries are filtered by that id) and the existing per-user active-job cap applies per end user. Revoking a key (status "revoked") takes effect on the next request.
import { createHash, timingSafeEqual } from "node:crypto";
import { readFileSync, statSync } from "node:fs";
import { ApiError } from "./errors";
import { USER_RE } from "./jobs";

export const PARTNER_KEY_RE = /^mtk_([a-f0-9]{8})_([a-f0-9]{48})$/;
export const END_USER_RE = /^[A-Za-z0-9_.@:-]{1,128}$/;          // the partner's own id for its user (an opaque string); hashed, never stored or logged raw

export interface PartnerKeyRecord { id: string; name: string; hash: string; status: "active" | "revoked"; created: string; expires?: string | null; categories?: string[] | null }
export type PartnerVerifier = ((token: string, endUser: string | null) => { userId: string; keyId: string }) & { scope?: (keyId: string) => string[] | null };

const sha256 = (s: string) => createHash("sha256").update(s).digest("hex");

export function partnerUserId(keyId: string, endUser: string): string {
  const id = `p${keyId}_${sha256(`${keyId}:${endUser}`).slice(0, 32)}`;           // 1 + 8 + 1 + 32 = 42 characters, inside USER_RE
  if (!USER_RE.test(id)) throw new Error("internal: bad partner user id");
  return id;
}

/** Reads the key file on every request when it changed (mtime), so a revoked key stops working at once without a restart. A missing or unreadable file means NO key is valid. */
export function createPartnerVerifier(path: string, now: () => number = Date.now): PartnerVerifier {
  let cache: { mtime: string; keys: Map<string, PartnerKeyRecord> } | null = null;
  const load = (): Map<string, PartnerKeyRecord> => {
    try {
      const st = statSync(path), m = `${st.mtimeMs}:${st.size}`;      // size too: two writes inside one timestamp tick (a key created then revoked at once) must not look unchanged
      if (!cache || cache.mtime !== m) {
        const doc = JSON.parse(readFileSync(path, "utf8"));
        const keys = new Map<string, PartnerKeyRecord>();
        for (const k of Array.isArray(doc?.keys) ? doc.keys : []) if (k && typeof k.id === "string" && typeof k.hash === "string" && /^[a-f0-9]{64}$/.test(k.hash) && /^[a-f0-9]{8}$/.test(k.id)) keys.set(k.id, k);
        cache = { mtime: m, keys };
      }
      return cache.keys;
    } catch { cache = null; return new Map(); }
  };
  const verify = (token: string, endUser: string | null) => {
    const m = PARTNER_KEY_RE.exec(token);
    const rec = m ? load().get(m[1]) : undefined;
    const expected = Buffer.from(rec?.hash ?? "0".repeat(64), "hex");
    const given = Buffer.from(sha256(m ? m[2] : token), "hex");
    const same = given.length === expected.length && timingSafeEqual(given, expected);      // constant-time compare; the same work for unknown and known ids
    const live = !!rec && rec.status === "active" && !(rec.expires && Date.parse(rec.expires) <= now());
    if (!m || !rec || !same || !live) throw new ApiError("UNAUTHENTICATED", "partner key rejected");     // one answer for every cause
    if (!endUser || !END_USER_RE.test(endUser)) throw new ApiError("INVALID_REQUEST", "X-Mytrend-End-User header missing or invalid");
    return { userId: partnerUserId(rec.id, endUser), keyId: rec.id };
  };
  const scope = (keyId: string): string[] | null => { const c = load().get(keyId)?.categories; return Array.isArray(c) && c.length ? c.filter((x) => typeof x === "string") : null; };
  return Object.assign(verify, { scope });
}
