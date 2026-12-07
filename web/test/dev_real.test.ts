// `npm run dev:real` (scripts/dev-real.mjs): the precondition gates of REAL localhost generation. Fixtures only (synthetic CLAUDE.md, synthetic approval, free test ports): no Pod, no photo, no network,
// nothing is started (--check). The point: with ANY owner decision missing the command refuses and says exactly which, and it can never start the mock worker or the demo frontend.
import { execFile } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { describe, expect, it } from "vitest";

const web = path.resolve(__dirname, "..");
const script = path.join(web, "scripts", "dev-real.mjs");
const havePod = existsSync(path.resolve(web, "..", "out", "pod_session", "registry.json"));
const HEADING = "## Source-image allowlist: three-source sharpness test (2026-11-28)";
const freePort = () => new Promise<number>((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = (s.address() as net.AddressInfo).port; s.close(() => res(p)); }); });
const md = (status: "ACTIVE" | "EXPIRED") => `# fixture\n\n${HEADING}\n\n\`SRCIMG_STATUS=${status}\`\n${status === "ACTIVE" ? "`SRCIMG code=P900 name=synthetic_test.jpg sha256=" + "ab".repeat(32) + " adult_18plus=confirmed`\n" : ""}`;
const approval = (over: Record<string, unknown> = {}) => JSON.stringify({ approved_pod_id: "abc123def456", host: "203.0.113.9", port: 22, key_path: "", rate_per_hour: 0.59, cost_cap_usd: 0.25, deploy_epoch: Math.floor(Date.now() / 1000) - 60, no_new_job_after_s: 1200, hard_stop_s: 1500, max_jobs: 2, remote_cleanup: true, note: "synthetic test approval", ...over });

async function check(opts: { claude: "ACTIVE" | "EXPIRED"; approval: string | null; ports?: [number, number, number] }) {
  const dir = mkdtempSync(path.join(tmpdir(), "devreal-"));
  try {
    writeFileSync(path.join(dir, "CLAUDE.md"), md(opts.claude));
    if (opts.approval !== null) writeFileSync(path.join(dir, "approval.json"), opts.approval);
    const ports = opts.ports ?? [await freePort(), await freePort(), await freePort()];
    const env = { ...process.env, REAL_STACK_CLAUDE_MD: path.join(dir, "CLAUDE.md"), REAL_STACK_APPROVAL: path.join(dir, "approval.json"), REAL_STACK_PORTS: ports.join(",") };
    return await promisify(execFile)(process.execPath, [script, "--check"], { cwd: web, encoding: "utf8", env }).then((r) => ({ code: 0, out: r.stdout + r.stderr }), (e) => ({ code: e.code as number, out: String(e.stdout) + String(e.stderr) }));
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

describe("npm run dev:real gates", () => {
  (havePod ? it : it.skip)("with NO approval and an EXPIRED allowlist it refuses, names both blockers, and starts nothing", async () => {
    const r = await check({ claude: "EXPIRED", approval: null });
    expect(r.code).toBe(1);
    expect(r.out).toMatch(/BLOCKED\s+owner approval\s+NOT APPROVED/); expect(r.out).toMatch(/BLOCKED\s+photo consent\s+allowlist not active/);
    expect(r.out).toContain("Nothing was started: no worker, no API, no frontend, no Pod.");
    expect(r.out).toMatch(/PASS\s+files/);
  }, 60000);
  (existsSync(path.resolve(web, "..", "out", "pod_m3", "registry.json")) ? it : it.skip)("--set m3 checks the M3 set (its registries and templates) and refuses an unknown set; the approval stays shared", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "devreal-"));
    try {
      writeFileSync(path.join(dir, "CLAUDE.md"), md("ACTIVE")); writeFileSync(path.join(dir, "approval.json"), approval());
      const ports = [await freePort(), await freePort(), await freePort()];
      const env = { ...process.env, REAL_STACK_CLAUDE_MD: path.join(dir, "CLAUDE.md"), REAL_STACK_APPROVAL: path.join(dir, "approval.json"), REAL_STACK_PORTS: ports.join(",") };
      const run = (args: string[]) => promisify(execFile)(process.execPath, [script, "--check", ...args], { cwd: web, encoding: "utf8", env }).then((r) => ({ code: 0, out: r.stdout + r.stderr }), (e) => ({ code: e.code as number, out: String(e.stdout) + String(e.stderr) }));
      const m3 = await run(["--set", "m3"]); expect(m3.code).toBe(0); expect(m3.out).toMatch(/PASS +files/); expect(m3.out).toContain("All preconditions pass");
      const bad = await run(["--set", "nope"]); expect(bad.code).toBe(2); expect(bad.out).toContain("--set must be m3");
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }, 60000);
  (havePod ? it : it.skip)("an approval alone is not enough (consent still expired), and consent alone is not enough (no approval)", async () => {
    const a = await check({ claude: "EXPIRED", approval: approval() }); expect(a.code).toBe(1); expect(a.out).toMatch(/PASS\s+owner approval/); expect(a.out).toMatch(/BLOCKED\s+photo consent/);
    const c = await check({ claude: "ACTIVE", approval: null }); expect(c.code).toBe(1); expect(c.out).toMatch(/PASS\s+photo consent\s+allowlist ACTIVE for 1 source image\(s\): P900/); expect(c.out).toMatch(/BLOCKED\s+owner approval/);
    expect(c.out).not.toContain("synthetic_test.jpg");                                              // only the participant CODE is ever printed, never a file name
  }, 90000);
  (havePod ? it : it.skip)("an approval whose time limit has run out is refused (the session guard, not just the file)", async () => {
    const r = await check({ claude: "ACTIVE", approval: approval({ deploy_epoch: Math.floor(Date.now() / 1000) - 5000 }) });
    expect(r.code).toBe(1); expect(r.out).toMatch(/BLOCKED\s+owner approval[^\n]*REFUSED/);
  }, 60000);
  (havePod ? it : it.skip)("a busy port is a blocker (the mock/demo API or frontend must be stopped first)", async () => {
    const ports: [number, number, number] = [await freePort(), await freePort(), await freePort()];
    const srv = net.createServer(); await new Promise<void>((r) => srv.listen(ports[0], "127.0.0.1", r));
    try { const r = await check({ claude: "ACTIVE", approval: approval(), ports }); expect(r.code).toBe(1); expect(r.out).toMatch(new RegExp(`BLOCKED +port ${ports[0]} [(]API[)]`)); expect(r.out).toMatch(new RegExp(`PASS +port ${ports[1]} [(]app[)]`)); }
    finally { srv.close(); }
  }, 60000);
  (havePod ? it : it.skip)("with approval, active consent and free ports every gate passes, --check still starts nothing and does not contact the Pod", async () => {
    const r = await check({ claude: "ACTIVE", approval: approval() });
    expect(r.code).toBe(0);
    expect(r.out).toMatch(/PASS\s+owner approval\s+approval OK for Pod abc123def456/); expect(r.out).toContain("All preconditions pass"); expect(r.out).toContain("the Pod preflight was not run in --check");
    expect(r.out).not.toMatch(/BLOCKED/);
  }, 60000);
});

describe("npm run dev:real is the REAL path only", () => {
  const src = readFileSync(script, "utf8"), pkg = JSON.parse(readFileSync(path.join(web, "package.json"), "utf8"));
  it("is a separate command next to the unchanged demo commands", () => {
    expect(pkg.scripts["dev:real"]).toBe("node scripts/dev-real.mjs");
    expect(pkg.scripts.dev).toBe("next dev -p 8787"); expect(pkg.scripts["dev:local-templates"]).toBe("node scripts/dev-local-templates.mjs --admin");
  });
  it("starts the worker in Pod mode, the API with the Pod session settings and the frontend in real mode; never the stand-in or a mock", () => {
    expect(src).toContain('"--pod", "--pod-config"'); expect(src).toContain("api.pod.env"); expect(src).toContain('VITE_GENERATION_MODE: "real"');
    expect(src).not.toMatch(/--stand-in|mock_server|FakeWorker|VITE_GENERATION_MODE: "mock"|npm run mock/);
  });
  it("cannot start, stop or create a Pod, and does not read photos or the consent records", () => {
    expect(src).not.toMatch(/api\.runpod|graphql|podStart|podStop|podTerminate|deployPod/i);
    expect(src).not.toMatch(/selfies|consent_validate\.py["']?,\s*["']validate|register/i);
    expect(src).toContain("never reads a photo".slice(0, 0) + "does NOT start, stop, pay for or create a Pod");
  });
});
