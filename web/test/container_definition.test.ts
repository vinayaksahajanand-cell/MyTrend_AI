// Static checks of the container definition (web/Dockerfile, web/.dockerignore, next.config.mjs): no Docker needed. The running image is checked by `npm run container:smoke`.
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const web = path.resolve(__dirname, "..");
const dockerfile = readFileSync(path.join(web, "Dockerfile"), "utf8");
const ignore = readFileSync(path.join(web, ".dockerignore"), "utf8").split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
const lines = dockerfile.split(/\r?\n/).filter((l) => !l.trim().startsWith("#"));

describe("web/Dockerfile", () => {
  it("is a multi-stage build on a Node 22 LTS image and ends in a runner that is NOT the build stage", () => {
    expect(dockerfile).toMatch(/^ARG NODE_IMAGE=node:22[\w.-]*$/m);
    expect(lines.filter((l) => /^FROM /.test(l)).length).toBe(3);
    const runner = dockerfile.slice(dockerfile.indexOf("AS runner"));
    expect(runner).not.toMatch(/npm (ci|install)/);                                      // no package manager and no dev dependencies in the final stage
    expect(dockerfile).toMatch(/RUN npm ci /);
  });
  it("runs as a non-root user in production mode with a health check, SIGTERM and the standalone server", () => {
    const runner = dockerfile.slice(dockerfile.indexOf("AS runner"));
    expect(runner).toMatch(/^USER node$/m);
    expect(runner).toMatch(/NODE_ENV=production/);
    expect(runner).toMatch(/HEALTHCHECK [\s\S]*\/v1\/health/);
    expect(runner).toMatch(/^STOPSIGNAL SIGTERM$/m);
    expect(runner).toMatch(/^CMD \["node", "server\.js"\]$/m);
    expect(runner).toMatch(/EXPOSE 8787/);
    expect(dockerfile).toMatch(/NEXT_STANDALONE=1/);
  });
  it("holds no secret and never copies an environment file: configuration is runtime-only", () => {
    expect(lines.filter((l) => /^\s*(COPY|ADD)\b/.test(l)).join("\n")).not.toMatch(/\.env/);          // (process.env.PORT in the health check is not a file)
    for (const l of lines.filter((x) => /^\s*(ENV|ARG)\b/.test(x))) expect(l, l).not.toMatch(/(SECRET|PASSWORD|TOKEN|ACCESS_KEY|DATABASE_URL|JWT)/i);
    expect(lines.filter((l) => /^COPY /.test(l)).every((l) => !/\.env|storage_local|test/.test(l.replace("COPY --from=deps /app/node_modules", "")))).toBe(true);
  });
  it(".dockerignore keeps secrets, local data, tests and build output out of the build context", () => {
    for (const must of ["node_modules", ".next", ".env", ".env.*", "storage_local", "test", "data/dev"]) expect(ignore, must).toContain(must);
  });
});

describe("next.config.mjs", () => {
  it("only switches to the standalone output when NEXT_STANDALONE=1 (dev, build and start are unchanged)", async () => {
    const prev = process.env.NEXT_STANDALONE;
    try {
      delete process.env.NEXT_STANDALONE;
      const off = (await import(/* @vite-ignore */ "../next.config.mjs" + "?off")).default as Record<string, unknown>;
      expect(off.output).toBeUndefined();
      process.env.NEXT_STANDALONE = "1";
      const on = (await import(/* @vite-ignore */ "../next.config.mjs" + "?on")).default as Record<string, unknown>;
      expect(on.output).toBe("standalone");
      expect(on.skipTrailingSlashRedirect).toBe(true);                                // the other settings are untouched
    } finally { if (prev === undefined) delete process.env.NEXT_STANDALONE; else process.env.NEXT_STANDALONE = prev; }
  });
  it("package.json has the container smoke script and still starts the API on 8787", () => {
    const pkg = JSON.parse(readFileSync(path.join(web, "package.json"), "utf8"));
    expect(pkg.scripts["container:smoke"]).toContain("container-smoke.mjs");
    expect(pkg.scripts.start).toContain("8787");
  });
});
