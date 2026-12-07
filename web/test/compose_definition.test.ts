// Static checks of the Docker Compose stack (infra/compose): no Docker needed. The RUNNING stack is checked by `node infra/compose/mytrend.mjs smoke` (web/scripts/compose-smoke.mjs).
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { parse } from "yaml";
import { describe, expect, it } from "vitest";

const root = path.resolve(__dirname, "..", "..");
const dir = path.join(root, "infra", "compose");
const compose: any = parse(readFileSync(path.join(dir, "docker-compose.yml"), "utf8"));
const svc = compose.services as Record<string, any>;
const text = readFileSync(path.join(dir, "docker-compose.yml"), "utf8");

describe("infra/compose/docker-compose.yml", () => {
  it("defines exactly the five services: db, s3, api, worker, frontend", () => {
    expect(Object.keys(svc).sort()).toEqual(["api", "db", "frontend", "s3", "worker"]);
    expect(Object.keys(compose.volumes).sort()).toEqual(["devauth", "pgdata", "s3data"]);       // the database, the stored videos and the local test accounts persist
  });
  it("holds no secret: every credential comes from the generated .env and the required ones fail loudly when it is missing", () => {
    expect(text).not.toMatch(/(AKIA[A-Z0-9]{12,}|eyJ[A-Za-z0-9_-]{20,}\.)/);
    expect(text).not.toMatch(/^\s*[A-Z_]*(PASSWORD|SECRET)[A-Z_]*:\s*(?!\$)\S/m);                // a value after a password or secret key must be a ${VARIABLE}
    for (const v of ["DB_ADMIN_PASSWORD", "MYTREND_API_PASSWORD", "MYTREND_WORKER_PASSWORD", "AUTH_JWT_SECRET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"]) expect(text, v).toMatch(new RegExp(`\\$\\{${v}:\\?`));
    expect(readFileSync(path.join(dir, ".gitignore"), "utf8")).toMatch(/^\.env$/m);
  });
  it("publishes ports on 127.0.0.1 only and never publishes the database", () => {
    const published = [...(svc.s3.ports as string[]), ...(svc.frontend.ports as string[])];
    expect(published.length).toBe(3);
    for (const p of published) expect(p, p).toMatch(/^127\.0\.0\.1:/);
    expect(svc.db.ports).toBeUndefined(); expect(svc.api.ports).toBeUndefined(); expect(svc.worker.ports).toBeUndefined();
  });
  it("every service has a health check (the API's comes from its image) and start-up is ordered by health", () => {
    for (const s of ["db"]) expect(svc[s].healthcheck, s).toBeTruthy();
    expect(svc.api.build.context).toBe("../../web");                                          // the production image of web/Dockerfile (its HEALTHCHECK is checked by container:smoke)
    for (const [s, deps] of [["api", ["db", "s3"]], ["worker", ["db", "s3"]], ["frontend", ["api"]]] as const) for (const d of deps) expect(svc[s].depends_on[d].condition, `${s} -> ${d}`).toBe("service_healthy");
    for (const s of ["s3", "worker", "frontend"]) expect(readFileSync(path.join(dir, `Dockerfile.${s === "worker" ? "mock-worker" : s}`), "utf8"), s).toMatch(/^HEALTHCHECK /m);
  });
  it("the API runs the production image hardened (read-only, no capabilities, no-new-privileges) in the storage stand-in's network namespace, with production rules and no local storage", () => {
    const a = svc.api;
    expect(a.read_only).toBe(true); expect(a.cap_drop).toEqual(["ALL"]); expect(a.security_opt).toContain("no-new-privileges:true");
    expect(a.network_mode).toBe("service:s3");
    expect(a.environment.STORAGE_DRIVER).toBe("s3"); expect(a.environment.DATABASE_URL_API).toContain("mytrend_api:");
    expect(a.environment.NODE_ENV).toBeUndefined();                                            // the image sets production; nothing here weakens it
    expect(a.environment.API_STORE).toBeUndefined(); expect(a.environment.LOCAL_STORAGE_DIR).toBeUndefined();
    expect(a.environment.API_CORS_ORIGINS).not.toContain("*");
    expect(a.environment.S3_ENDPOINT).toMatch(/^http:\/\/localhost:\$\{S3_PORT/);               // the address the BROWSER can reach: pre-signed links carry it
  });
  it("the database gets the project's migrations in order (the same set scripts/run_web_tests.py applies) and the role passwords from the environment", () => {
    const mounts = (svc.db.volumes as string[]).filter((v) => v.includes("docker-entrypoint-initdb.d"));
    const sql = mounts.filter((m) => m.includes(".sql")).map((m) => /\.\.\/sql\/(\d{3}_\w+\.sql)/.exec(m)![1]);
    expect(sql).toEqual(["001_jobs.sql", "003_dispatch.sql", "006_duo.sql", "007_api.sql", "008_reports.sql", "009_delete.sql"]);
    const runner = readFileSync(path.join(root, "scripts", "run_web_tests.py"), "utf8");
    for (const m of sql) expect(runner, m).toContain(m);
    for (const m of sql) expect(existsSync(path.join(root, "infra", "sql", m)), m).toBe(true);
    expect(readFileSync(path.join(dir, "pg_init", "99_roles.sh"), "utf8")).toMatch(/ALTER ROLE mytrend_api PASSWORD[\s\S]*ALTER ROLE mytrend_worker PASSWORD/);
  });
  it("the worker is the mock worker on PostgreSQL + S3 (no GPU, no FaceFusion, no models) and the API's template files are the SAME seed", () => {
    expect(svc.worker.environment.STORE_BACKEND).toBe("postgres"); expect(svc.worker.environment.STORAGE_BACKEND).toBe("s3");
    const all = JSON.stringify(compose) + readFileSync(path.join(dir, "Dockerfile.mock-worker"), "utf8") + readFileSync(path.join(dir, "mock_worker.py"), "utf8");
    expect(all).not.toMatch(/runpod|--real|--pod|facefusion\.py|FF_DIR|cuda/i);
    expect(svc.worker.volumes).toContain("./data:/seed:ro"); expect(svc.api.volumes).toContain("./data:/app/data:ro");
  });
  it("the demo registry and catalog agree and pass the API's production review (no mock/example ids, no placeholder hashes, two slot labels for two-person templates)", () => {
    const reg = JSON.parse(readFileSync(path.join(dir, "data", "registry.json"), "utf8")), cat = JSON.parse(readFileSync(path.join(dir, "data", "catalog.json"), "utf8"));
    expect(reg.templates.map((t: any) => t.id).sort()).toEqual(Object.keys(cat.templates).sort());
    for (const t of reg.templates) {
      expect(t.id, t.id).not.toMatch(/^(example|mock)_/);
      expect(new Set(t.sha256).size, t.id).toBeGreaterThan(2);
      if (t.faces === 2) expect(cat.templates[t.id].slot_labels.length).toBe(2); else expect(cat.templates[t.id].slot_labels).toBeUndefined();
    }
    expect(new Set(reg.templates.map((t: any) => t.file)).size).toBe(reg.templates.length);
    expect(reg.templates.filter((t: any) => /^mock_fail_/.test(t.file)).length).toBe(3);        // the stand-in reproduces these failures by FILE name
  });
  it("every build context is protected: allowlist .dockerignore for the two repo-root builds, and the frontend keeps its local accounts and dependencies out", () => {
    for (const f of ["Dockerfile.s3.dockerignore", "Dockerfile.mock-worker.dockerignore"]) expect(readFileSync(path.join(dir, f), "utf8").split(/\r?\n/)[0], f).toBe("*");
    const fe = readFileSync(path.join(root, "frontend", ".dockerignore"), "utf8");
    for (const must of ["node_modules", ".devauth", ".env"]) expect(fe, must).toContain(must);
    expect(readFileSync(path.join(dir, "Dockerfile.mock-worker.dockerignore"), "utf8")).not.toMatch(/selfies|out\/|infra_models/);
  });
  it("the one-command helper exists with up/down/reset/status/logs/smoke, checks host ports properly, never overwrites .env and asks for --yes before deleting data", () => {
    const h = readFileSync(path.join(dir, "mytrend.mjs"), "utf8");
    for (const c of ['case "up"', 'case "down"', 'case "reset"', 'case "status"', 'case "logs"', 'case "smoke"']) expect(h, c).toContain(c);
    expect(h).toMatch(/if \(existsSync\(envFile\)\) return false/); expect(h).toContain("--yes"); expect(h).toContain('"::1"');
  });
});
