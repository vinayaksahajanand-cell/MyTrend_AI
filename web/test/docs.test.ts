// GET /v1/openapi.yaml and GET /v1/docs: public, the served spec is the shipped contract, the page is locked down by SRI + CSP, and API_DOCS=0 switches both off.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as docs from "../app/v1/docs/route";
import * as spec from "../app/v1/openapi.yaml/route";
import { docsHtml, DOCS_CSP } from "../lib/docs";
import { call, makeEnv, type TestEnv } from "./helpers";

let env: TestEnv;
beforeEach(() => { env = makeEnv(); });
afterEach(() => env.cleanup());
const CONTRACT = path.resolve(__dirname, "..", "..", "docs", "API_HANDOFF", "openapi.yaml");

describe("API documentation routes", () => {
  it("the web/openapi copy is identical to the contract in docs/API_HANDOFF (run `npm run sync:openapi` if this fails)", () => {
    expect(readFileSync(path.resolve(__dirname, "..", "openapi", "openapi.yaml")).equals(readFileSync(CONTRACT))).toBe(true);
  });
  it("serves the contract without authentication, as YAML", async () => {
    const r = await call(spec.GET, "GET", "/v1/openapi.yaml");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^application\/yaml/);
    expect(r.text).toBe(readFileSync(CONTRACT, "utf8"));
    expect(r.text).toMatch(/^openapi: 3\.1/m);
  });
  it("serves Swagger UI: pinned version, subresource-integrity on both CDN files, and a CSP that allows only that CDN plus the one inline script by its hash", async () => {
    const r = await call(docs.GET, "GET", "/v1/docs");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^text\/html/);
    const html = r.text;
    expect(html).toContain("swagger-ui-dist@5.17.14/swagger-ui-bundle.js");
    const tags = [...html.matchAll(/<(?:script|link)\b[^>]*(?:src|href)="https:[^"]+"[^>]*>/g)].map((m) => m[0]);
    expect(tags).toHaveLength(2);
    for (const t of tags) {
      expect(t).toMatch(/integrity="sha384-[A-Za-z0-9+/=]{64}"/);
      expect(t).toMatch(/crossorigin="anonymous"/);
      expect(t).toMatch(/https:\/\/cdn\.jsdelivr\.net\/npm\/swagger-ui-dist@5\.17\.14\//);
    }
    const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
    expect(inline).toHaveLength(1);
    const csp = r.headers.get("content-security-policy")!;
    expect(csp).toBe(DOCS_CSP);
    expect(csp).toContain("'sha256-" + createHash("sha256").update(inline[0]).digest("base64") + "'");
    expect(csp).toMatch(/default-src 'none'/);
    expect(csp).toMatch(/connect-src 'self'/);
    expect(csp).toMatch(/frame-ancestors 'none'/);
    expect(csp).not.toMatch(/unsafe-eval|script-src[^;]*unsafe-inline/);
    expect(html).toBe(docsHtml());
  });
  it("the page loads the spec from the same origin and redirects the localhost placeholder server to the page's own origin", () => {
    const html = docsHtml();
    expect(html).toContain('url: "/v1/openapi.yaml"');
    expect(html).toContain("location.origin");
  });
  it("API_DOCS=0 (docsEnabled=false) switches both routes off with the normal 404 envelope", async () => {
    env.rt.docsEnabled = false;
    for (const [h, p] of [[docs.GET, "/v1/docs"], [spec.GET, "/v1/openapi.yaml"]] as const) {
      const r = await call(h, "GET", p);
      expect([r.status, r.body.error.code]).toEqual([404, "NOT_FOUND"]);
    }
  });
  it("answers 404 (not a crash) when the spec file is not shipped", async () => {
    const prev = process.env.OPENAPI_PATH;
    process.env.OPENAPI_PATH = path.join(env.dir, "missing.yaml");
    try {
      const r = await call(spec.GET, "GET", "/v1/openapi.yaml");
      expect([r.status, r.body.error.code]).toEqual([404, "NOT_FOUND"]);
    } finally { if (prev === undefined) delete process.env.OPENAPI_PATH; else process.env.OPENAPI_PATH = prev; }
  });
});
