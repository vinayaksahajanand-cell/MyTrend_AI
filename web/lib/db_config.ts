// Database configuration for the web API: ONE place that decides which job store is used and with which pool/timeout settings, read from environment variables only (no source edit to change it).
// Rules: no silent choice between two settings, no automatic switch to another database when a connection fails (this module never connects), no secret in any message or description.
// Documented in docs/CONFIGURATION.md.
type Env = Record<string, string | undefined>;

export type DbProvider = "memory" | "sqlite" | "postgres";
export interface PoolSettings { max: number; connectionTimeoutMillis: number; idleTimeoutMillis: number; statementTimeoutMillis?: number }
export interface DbSettings { provider: DbProvider; url?: string; pool: PoolSettings; explicit: boolean }

const PROVIDERS: readonly string[] = ["memory", "sqlite", "postgres"];
const unset = (v: string | undefined) => v === undefined || v === "";

function whole(env: Env, name: string, def: number | undefined, lo: number, hi: number): number | undefined {
  const raw = env[name];
  if (unset(raw)) return def;
  const v = Number(raw);
  if (!Number.isInteger(v) || v < lo || v > hi) throw new Error(`${name} must be a whole number from ${lo} to ${hi}`);       // the value itself is never echoed
  return v;
}

export function poolSettingsFromEnv(env: Env): PoolSettings {
  const p: PoolSettings = {
    max: whole(env, "DB_POOL_MAX", 5, 1, 20)!,
    connectionTimeoutMillis: whole(env, "DB_CONNECT_TIMEOUT_MS", 5000, 500, 60000)!,
    idleTimeoutMillis: whole(env, "DB_IDLE_TIMEOUT_MS", 30000, 1000, 600000)!,
  };
  const st = whole(env, "DB_STATEMENT_TIMEOUT_MS", undefined, 500, 120000);          // unset = the server's own default, as before
  if (st !== undefined) p.statementTimeoutMillis = st;
  return p;
}

/** Which store, from DB_PROVIDER (explicit) or, when it is unset, from the older names DATABASE_URL_API / API_STORE (unchanged behaviour). Two settings that disagree are an ERROR, never a silent winner. */
export function dbSettingsFromEnv(env: Env, prod: boolean): DbSettings {
  const pool = poolSettingsFromEnv(env);
  const url = unset(env.DATABASE_URL_API) ? undefined : env.DATABASE_URL_API;
  const legacy = unset(env.API_STORE) ? undefined : env.API_STORE;
  const explicitRaw = unset(env.DB_PROVIDER) ? undefined : env.DB_PROVIDER;
  if (explicitRaw !== undefined && !PROVIDERS.includes(explicitRaw)) throw new Error("DB_PROVIDER must be memory, sqlite or postgres");
  if (legacy !== undefined && legacy !== "memory" && legacy !== "sqlite") throw new Error("API_STORE must be memory or sqlite (development only)");
  if (url !== undefined && legacy !== undefined) throw new Error("conflicting database settings: DATABASE_URL_API and API_STORE are both set; remove one (no automatic choice is made)");
  const explicit = explicitRaw !== undefined;
  const provider = (explicitRaw ?? (url !== undefined ? "postgres" : legacy)) as DbProvider | undefined;
  if (provider === undefined) throw new Error("configuration missing: DATABASE_URL_API (the in-memory and SQLite stores need API_STORE=memory or sqlite and are refused in production)");
  if (provider === "postgres") {
    if (url === undefined) throw new Error("DB_PROVIDER=postgres needs DATABASE_URL_API");
    if (legacy !== undefined) throw new Error("conflicting database settings: DB_PROVIDER=postgres and API_STORE are both set; remove API_STORE");
    if (!/^postgres(ql)?:\/\//.test(url)) throw new Error("DATABASE_URL_API must start with postgresql://");                      // never echoed
    return { provider, url, pool, explicit };
  }
  if (url !== undefined) throw new Error(`conflicting database settings: DB_PROVIDER=${provider} and DATABASE_URL_API are both set; remove one (no automatic choice is made)`);
  if (legacy !== undefined && legacy !== provider) throw new Error("conflicting database settings: DB_PROVIDER and API_STORE name different stores; remove one");
  if (prod) throw new Error("configuration missing: DATABASE_URL_API (the in-memory and SQLite stores need API_STORE=memory or sqlite and are refused in production)");
  return { provider, pool, explicit };
}

/** What may be shown in a log, a status page or an error: the provider, how it was chosen and the pool numbers. Never the URL, host, user or password. */
export function describeDb(s: DbSettings): Record<string, unknown> {
  return { provider: s.provider, selected_by: s.explicit ? "DB_PROVIDER" : "legacy_names", url_configured: s.url !== undefined, ...s.pool };
}
