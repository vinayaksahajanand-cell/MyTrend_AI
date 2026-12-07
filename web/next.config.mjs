/** @type {import('next').NextConfig} */
// NOTE: there is deliberately NO middleware.ts. Next.js buffers (and caps at 10 MB by default) the request body of every route a middleware matches, which would cut a
// two-photo upload (up to ~20 MB). CORS, security headers and auth therefore live in lib/http.ts and run inside each route handler.
const nextConfig = {
  poweredByHeader: false,
  skipTrailingSlashRedirect: true,     // no 308 redirect for /v1/jobs/ (a CORS preflight cannot follow a redirect); see test notes in docs/API_HANDOFF/FRONTEND_GUIDE.md
  reactStrictMode: true,
  typescript: { ignoreBuildErrors: false },
  // The Docker image build (web/Dockerfile) sets NEXT_STANDALONE=1 to get a minimal self-contained server (.next/standalone). Unset (npm run dev / build / start) nothing changes.
  ...(process.env.NEXT_STANDALONE === "1" ? { output: "standalone" } : {}),
};
export default nextConfig;
