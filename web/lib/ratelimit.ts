// Per-process fixed-window rate limiter. Two keys per request: the client address (only when TRUST_PROXY=1, because without a trusted proxy header every caller would share one bucket)
// and the authenticated user, with a stricter bucket for writes (job submission). State is in memory: with several API instances each has its own counters, so the edge (CDN / gateway)
// should still enforce a global limit; this is the application-level safety net that also protects the database and the GPU queue from one runaway client.
export interface RateLimits { ipPerMinute: number; userReadPerMinute: number; userWritePerMinute: number }
export const DEFAULT_LIMITS: RateLimits = { ipPerMinute: 600, userReadPerMinute: 240, userWritePerMinute: 10 };

export type Verdict = { ok: true } | { ok: false; retryAfterSeconds: number };

export class RateLimiter {
  private readonly buckets = new Map<string, { windowStart: number; count: number }>();
  constructor(readonly limits: RateLimits = DEFAULT_LIMITS, private readonly now: () => number = Date.now, private readonly windowMs = 60_000, private readonly maxKeys = 20_000) {}

  /** Counts one hit for `key` against `limit` per window. */
  hit(key: string, limit: number): Verdict {
    const t = this.now();
    if (this.buckets.size >= this.maxKeys) this.purge(t);
    let b = this.buckets.get(key);
    if (!b || t - b.windowStart >= this.windowMs) { b = { windowStart: t, count: 0 }; this.buckets.set(key, b); }
    if (b.count >= limit) return { ok: false, retryAfterSeconds: Math.max(1, Math.ceil((b.windowStart + this.windowMs - t) / 1000)) };
    b.count += 1;
    return { ok: true };
  }

  checkIp(ip: string | null): Verdict { return ip ? this.hit(`ip:${ip}`, this.limits.ipPerMinute) : { ok: true }; }
  checkUser(userId: string, write: boolean): Verdict {
    return write ? this.hit(`uw:${userId}`, this.limits.userWritePerMinute) : this.hit(`ur:${userId}`, this.limits.userReadPerMinute);
  }

  private purge(t: number) {
    for (const [k, b] of this.buckets) if (t - b.windowStart >= this.windowMs) this.buckets.delete(k);
    if (this.buckets.size >= this.maxKeys) this.buckets.clear();     // still full of live keys (an attack): start over rather than grow without bound
  }
}

/** Client address from the proxy header, only when the operator declared the proxy trustworthy. Takes the LAST entry the proxy appended, never the client-supplied first one. */
export function clientIp(req: Request, trustProxy: boolean): string | null {
  if (!trustProxy) return null;
  const xff = req.headers.get("x-forwarded-for");
  if (!xff) return null;
  const parts = xff.split(",").map((s) => s.trim()).filter(Boolean);
  const ip = parts[parts.length - 1] ?? "";
  return /^[0-9a-fA-F:.]{3,45}$/.test(ip) ? ip : null;
}

const num = (v: string | undefined, d: number) => { const n = Number(v); return Number.isFinite(n) && n >= 1 ? Math.floor(n) : d; };
export function limitsFromEnv(env: Record<string, string | undefined>): RateLimits {
  return { ipPerMinute: num(env.RATE_LIMIT_IP_PER_MIN, DEFAULT_LIMITS.ipPerMinute), userReadPerMinute: num(env.RATE_LIMIT_USER_READ_PER_MIN, DEFAULT_LIMITS.userReadPerMinute), userWritePerMinute: num(env.RATE_LIMIT_USER_WRITE_PER_MIN, DEFAULT_LIMITS.userWritePerMinute) };
}
