import { describe, expect, it } from "vitest";
import { dbSettingsFromEnv, describeDb, poolSettingsFromEnv } from "../lib/db_config";

const PW = "pw-secret-8675309";
const PGURL = `postgresql://mytrend_api:${PW}@db.example.invalid:5432/mytrend`;

describe("database settings", () => {
  it("keeps the older names working: DATABASE_URL_API alone is postgres, API_STORE alone is a development store", () => {
    expect(dbSettingsFromEnv({ DATABASE_URL_API: PGURL }, true).provider).toBe("postgres");
    expect(dbSettingsFromEnv({ API_STORE: "memory" }, false).provider).toBe("memory");
    expect(dbSettingsFromEnv({ API_STORE: "sqlite" }, false).provider).toBe("sqlite");
  });
  it("refuses the development stores in production and a missing database", () => {
    expect(() => dbSettingsFromEnv({ API_STORE: "memory" }, true)).toThrow(/DATABASE_URL_API/);
    expect(() => dbSettingsFromEnv({}, false)).toThrow(/DATABASE_URL_API/);
    expect(() => dbSettingsFromEnv({ DB_PROVIDER: "sqlite" }, true)).toThrow(/refused in production/);
  });
  it("DB_PROVIDER selects explicitly and a disagreeing second setting is an error, never a silent winner", () => {
    expect(dbSettingsFromEnv({ DB_PROVIDER: "postgres", DATABASE_URL_API: PGURL }, true)).toMatchObject({ provider: "postgres", explicit: true });
    expect(dbSettingsFromEnv({ DB_PROVIDER: "sqlite", API_STORE: "sqlite" }, false).provider).toBe("sqlite");
    for (const env of [{ DATABASE_URL_API: PGURL, API_STORE: "memory" }, { DB_PROVIDER: "sqlite", DATABASE_URL_API: PGURL }, { DB_PROVIDER: "postgres", DATABASE_URL_API: PGURL, API_STORE: "sqlite" }, { DB_PROVIDER: "memory", API_STORE: "sqlite" }]) {
      expect(() => dbSettingsFromEnv(env, false)).toThrow(/conflicting/);
    }
    expect(() => dbSettingsFromEnv({ DB_PROVIDER: "postgres" }, false)).toThrow(/needs DATABASE_URL_API/);
    expect(() => dbSettingsFromEnv({ DB_PROVIDER: "mysql" }, false)).toThrow(/memory, sqlite or postgres/);
  });
  it("pool and timeout settings have the old defaults, are range-checked and never echo the value", () => {
    expect(poolSettingsFromEnv({})).toEqual({ max: 5, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 });
    expect(poolSettingsFromEnv({ DB_POOL_MAX: "8", DB_CONNECT_TIMEOUT_MS: "2000", DB_IDLE_TIMEOUT_MS: "60000", DB_STATEMENT_TIMEOUT_MS: "9000" })).toEqual({ max: 8, connectionTimeoutMillis: 2000, idleTimeoutMillis: 60000, statementTimeoutMillis: 9000 });
    for (const bad of [{ DB_POOL_MAX: "0" }, { DB_POOL_MAX: "99" }, { DB_POOL_MAX: "x" }, { DB_CONNECT_TIMEOUT_MS: "5" }, { DB_STATEMENT_TIMEOUT_MS: "1.5" }]) expect(() => dbSettingsFromEnv({ DATABASE_URL_API: PGURL, ...bad }, true)).toThrow(/whole number/);
    try { dbSettingsFromEnv({ DATABASE_URL_API: PGURL, DB_POOL_MAX: "7777-sentinel" }, true); } catch (e) { expect(String(e)).not.toContain("7777-sentinel"); }
  });
  it("a non-postgres PGURL is refused and no message or description contains a secret", () => {
    let msg = ""; try { dbSettingsFromEnv({ DATABASE_URL_API: `mysql://u:${PW}@h/db` }, true); } catch (e) { msg = String(e); }
    expect(msg).toMatch(/postgresql/); expect(msg).not.toContain(PW);
    const d = JSON.stringify(describeDb(dbSettingsFromEnv({ DATABASE_URL_API: PGURL }, true)));
    for (const bad of [PW, "db.example", "mytrend_api", "postgresql://"]) expect(d).not.toContain(bad);
    expect(JSON.parse(d)).toMatchObject({ provider: "postgres", url_configured: true, selected_by: "legacy_names" });
  });
  it("never connects: building the settings for an unreachable database succeeds and there is no fallback code", async () => {
    expect(dbSettingsFromEnv({ DATABASE_URL_API: "postgresql://u:p@127.0.0.1:1/x" }, true).provider).toBe("postgres");
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../lib/db_config.ts", import.meta.url), "utf-8");
    expect(src).not.toMatch(/catch|connect\(|new Pool/);
  });
});
