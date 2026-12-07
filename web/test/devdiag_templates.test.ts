// The start-up line that says which template files the localhost API loaded (lib/devdiag.ts templateDiagnostics), and the one-command local-templates starter (scripts/dev-local-templates.mjs).
import { execFile, execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { describe, expect, it } from "vitest";
import { templateDiagnostics } from "../lib/devdiag";

const reg = JSON.stringify({ templates: [{ id: "a" }, { id: "b", active: false }, { id: "c" }, { id: "d" }] });
const cat = JSON.stringify({ templates: { a: { title: "A" }, b: { title: "B" }, d: { title: "D", listed: false } } });      // c has no catalog entry, d is unlisted, b is inactive

describe("templateDiagnostics", () => {
  it("names the files and counts exactly what the API exposes (active AND listed)", () => {
    const [line] = templateDiagnostics({ TEMPLATE_REGISTRY_PATH: "./data/dev/registry.json", CATALOG_PATH: "./data/dev/catalog.json" }, reg, cat);
    expect(line).toBe("[mytrend-api] templates: default set: 1 exposed (a); registry=./data/dev/registry.json, catalog=./data/dev/catalog.json");
  });
  it("labels the local-templates overlay, reports unreadable files and stays silent in production", () => {
    expect(templateDiagnostics({ TEMPLATE_REGISTRY_PATH: "C:/x/out/local_templates/api_registry.json", CATALOG_PATH: "C:/x/out/local_templates/api_catalog.json" }, reg, cat)[0]).toContain("LOCAL TEMPLATES overlay");
    expect(templateDiagnostics({ TEMPLATE_REGISTRY_PATH: "r", CATALOG_PATH: "c" }, null, null)[0]).toContain("files unreadable");
    expect(templateDiagnostics({ NODE_ENV: "production", TEMPLATE_REGISTRY_PATH: "r", CATALOG_PATH: "c" }, reg, cat)).toEqual([]);
  });
});

const web = path.resolve(__dirname, "..");
describe("npm run dev:local-templates", () => {
  const pkg = JSON.parse(readFileSync(path.join(web, "package.json"), "utf8"));
  it("exists next to the unchanged mock-only `dev`", () => {
    expect(pkg.scripts.dev).toBe("next dev -p 8787");
    expect(pkg.scripts["dev:local-templates"]).toBe("node scripts/dev-local-templates.mjs --admin");
  });
  it("the starter is foreground-only, refuses a busy port and a live pid file, and refuses production", () => {
    const s = readFileSync(path.join(web, "scripts", "dev-local-templates.mjs"), "utf8");
    expect(s).toContain("Only ONE localhost API may run"); expect(s).toContain("api.pid"); expect(s).toMatch(/NODE_ENV === "production"/); expect(s).toContain('stdio: "inherit"');
    expect(s).not.toMatch(/detached|unref\(\)/);                                                                  // nothing is left running in the background
  });
  const priv = path.resolve(web, "..", "out", "pod_session", "api_registry.json");
  // The tests use their OWN output folder (LOCAL_TEMPLATES_OUT), so a real API of the owner (and its pid file in out/local_templates) can never interfere with them or be touched by them.
  const run = (out: string, port: string) => promisify(execFile)(process.execPath, [path.join(web, "scripts", "dev-local-templates.mjs"), "--check", "--port", port], { cwd: web, encoding: "utf8", env: { ...process.env, LOCAL_TEMPLATES_OUT: out } }).then((r) => ({ code: 0, out: r.stdout }), (e) => ({ code: e.code as number, out: String(e.stdout) + String(e.stderr) }));
  (existsSync(priv) ? it : it.skip)("--check builds the overlay and validates it without starting a server (exit 0 on a free port, 1 when the port is taken)", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "lt-"));
    try {
      const free = await run(dir, "18999");
      expect(free.code).toBe(0); expect(free.out).toContain("overlay OK: 10 template(s)"); expect(free.out).toMatch(/TEMPLATE_REGISTRY_PATH=.*api_registry\.json/); expect(free.out).toContain("port 18999: free");
      const net = await import("node:net"); const srv = net.createServer(); await new Promise<void>((r) => srv.listen(18998, "127.0.0.1", r));
      try { const busy = await run(dir, "18998"); expect(busy.code).toBe(1); expect(busy.out).toContain("IN USE"); } finally { srv.close(); }
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }, 60000);
  (existsSync(priv) ? it : it.skip)("a pid file that names a LIVE process stops a second start (one API at a time); a stale pid file is ignored and removed", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "lt-"));
    try {
      await run(dir, "18997");                                                                                   // builds the overlay in this folder
      writeFileSync(path.join(dir, "api.pid"), String(process.pid));                                             // this test process is alive
      const refused = await run(dir, "18997");
      expect(refused.code).toBe(1); expect(refused.out).toContain("pid file names a live process");
      writeFileSync(path.join(dir, "api.pid"), "999999");                                                        // no such process
      const ok = await run(dir, "18997");
      expect(ok.code).toBe(0); expect(existsSync(path.join(dir, "api.pid"))).toBe(false);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }, 60000);
});
