// Interactive API documentation served by the API itself: GET /v1/openapi.yaml (the contract) and GET /v1/docs (Swagger UI against it, "Try it out" calls the SAME server).
// The spec file served here is a COPY of docs/API_HANDOFF/openapi.yaml kept in web/openapi/ so a container that ships only web/ still has it; `npm run sync:openapi` refreshes the copy
// and test/docs.test.ts fails if the two differ. Swagger UI is loaded from a pinned CDN version with subresource-integrity hashes (the page refuses a changed file), under a strict
// Content-Security-Policy: scripts only from that CDN plus the one inline start-up script (allowed by its hash); the page can call only its own origin. Set API_DOCS=0 to switch both routes off.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

const SWAGGER_VERSION = "5.17.14";
const CDN = `https://cdn.jsdelivr.net/npm/swagger-ui-dist@${SWAGGER_VERSION}`;
const SRI_CSS = "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn";
const SRI_JS = "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep";

// The spec lists http://localhost:8787 as its first server; when the docs are served from another origin, "Try it out" must call THAT origin, not localhost.
const INIT_SCRIPT = `window.ui = SwaggerUIBundle({
  url: "/v1/openapi.yaml", dom_id: "#swagger-ui", deepLinking: true, persistAuthorization: false, tryItOutEnabled: false,
  requestInterceptor: function (r) { var local = "http://localhost:8787"; if (r.url.indexOf(local) === 0 && location.origin !== local) r.url = location.origin + r.url.slice(local.length); return r; }
});`;
const INIT_HASH = "sha256-" + createHash("sha256").update(INIT_SCRIPT).digest("base64");

export const DOCS_CSP = [
  "default-src 'none'",
  `script-src https://cdn.jsdelivr.net '${INIT_HASH}'`,
  "style-src https://cdn.jsdelivr.net 'unsafe-inline'",          // Swagger UI writes inline styles
  "img-src 'self' data: https:",
  "font-src https://cdn.jsdelivr.net data:",
  "connect-src 'self'",
  "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
].join("; ");

export function docsHtml(): string {
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mytrend_AI API</title>
<link rel="stylesheet" href="${CDN}/swagger-ui.css" integrity="${SRI_CSS}" crossorigin="anonymous">
</head><body><div id="swagger-ui"></div>
<script src="${CDN}/swagger-ui-bundle.js" integrity="${SRI_JS}" crossorigin="anonymous"></script>
<script>${INIT_SCRIPT}</script>
</body></html>`;
}

export const docsEnabled = (rt: { docsEnabled?: boolean }) => rt.docsEnabled !== false;

/** The spec text, or null when the file is not shipped (the route then answers the normal 404 envelope). */
export function readSpec(file: string | undefined = process.env.OPENAPI_PATH): string | null {
  try { return readFileSync(file ?? path.resolve(/* turbopackIgnore: true */ process.cwd(), "openapi", "openapi.yaml"), "utf8"); } catch { return null; }
}
