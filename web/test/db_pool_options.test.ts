// Stage B closure: the pool settings really reach the `pg` Pool, and runtimeFromEnv hands them to PostgresJobStore. `pg` is replaced by a recorder: no connection is ever opened.
import path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

const made = vi.hoisted(() => [] as Record<string, unknown>[]);
vi.mock("pg", () => ({
  Pool: class { constructor(o: Record<string, unknown>) { made.push(o); } on() { return this; } async connect() { throw new Error("no database in this test"); } async end() {} },
}));

import { PostgresJobStore } from "../lib/db_pg";
import { runtimeFromEnv } from "../lib/runtime";
import { FIXTURES, ISSUER, TEST_SECRET } from "./helpers";

const URLX = "postgresql://mytrend_api:pw-sentinel-31337@127.0.0.1:1/mytrend";
const prod = (over: Record<string, string | undefined> = {}) => ({
  NODE_ENV: "production", CONSENT_WORDING_VERSION: "test-wording-v0", AUTH_ISSUER: ISSUER, AUTH_JWT_SECRET: TEST_SECRET, STORAGE_DRIVER: "s3", S3_ENDPOINT: "https://acct.r2.example.invalid", S3_BUCKET: "mytrend-videos", S3_ACCESS_KEY_ID: "AKIDEXAMPLE",
  S3_SECRET_ACCESS_KEY: "SECRETEXAMPLEKEY0123456789", DATABASE_URL_API: URLX, API_CORS_ORIGINS: "https://app.example.invalid",
  TEMPLATE_REGISTRY_PATH: path.join(FIXTURES, "registry.json"), CATALOG_PATH: path.join(FIXTURES, "catalog.json"), ...over,
} as Record<string, string | undefined>);

beforeEach(() => { made.length = 0; });

describe("PostgresJobStore pool options", () => {
  it("uses the previous defaults when no settings are given and sets no statement timeout", () => {
    new PostgresJobStore(URLX);
    expect(made[0]).toEqual({ connectionString: URLX, max: 5, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 });
    expect(made[0]).not.toHaveProperty("statement_timeout");
  });
  it("passes the configured pool size, timeouts and statement_timeout to the pool", () => {
    new PostgresJobStore(URLX, { max: 9, connectionTimeoutMillis: 1500, idleTimeoutMillis: 45000, statementTimeoutMillis: 8000 });
    expect(made[0]).toMatchObject({ connectionString: URLX, max: 9, connectionTimeoutMillis: 1500, idleTimeoutMillis: 45000, statement_timeout: 8000 });
  });
});

describe("runtimeFromEnv hands the database settings to the store", () => {
  it("defaults", () => {
    runtimeFromEnv(prod());
    expect(made).toHaveLength(1);
    expect(made[0]).toMatchObject({ connectionString: URLX, max: 5, connectionTimeoutMillis: 5000, idleTimeoutMillis: 30000 });
    expect(made[0]).not.toHaveProperty("statement_timeout");
  });
  it("environment values reach the pool", () => {
    runtimeFromEnv(prod({ DB_PROVIDER: "postgres", DB_POOL_MAX: "7", DB_CONNECT_TIMEOUT_MS: "2500", DB_IDLE_TIMEOUT_MS: "70000", DB_STATEMENT_TIMEOUT_MS: "12000" }));
    expect(made[0]).toMatchObject({ max: 7, connectionTimeoutMillis: 2500, idleTimeoutMillis: 70000, statement_timeout: 12000 });
  });
  it("a bad setting stops start-up before any pool is created and does not echo the URL or the value", () => {
    let msg = ""; try { runtimeFromEnv(prod({ DB_POOL_MAX: "zzz-sentinel" })); } catch (e) { msg = String(e); }
    expect(msg).toMatch(/DB_POOL_MAX/); expect(msg).not.toContain("zzz-sentinel"); expect(msg).not.toContain("pw-sentinel-31337");
    expect(made).toHaveLength(0);
  });
  it("the changed legacy rules at runtime level: URL plus API_STORE, an unknown API_STORE, and a non-postgres URL all stop start-up without creating a pool", () => {
    for (const over of [{ API_STORE: "memory" }, { API_STORE: "bogus" }, { DATABASE_URL_API: "mysql://u:pw-sentinel-31337@h/d" }]) {
      let msg = ""; try { runtimeFromEnv(prod(over)); } catch (e) { msg = String(e); }
      expect(msg).not.toBe(""); expect(msg).not.toContain("pw-sentinel-31337");
    }
    expect(made).toHaveLength(0);
  });
});
