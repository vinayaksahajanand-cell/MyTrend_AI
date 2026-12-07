# Mytrend_AI HTTP API as a plain Node.js container (Next.js standalone output). Build context: THIS folder (web/):   docker build -t mytrend-api web
# Why a plain container: a two-photo upload is about 20 MB, above serverless request-body limits (see web/README.md).
# The image holds NO configuration and NO secret: everything comes from environment variables at `docker run` (names and rules: web/.env.example, docs/CONTAINER.md).
# Production rules apply inside it (NODE_ENV=production): an S3/R2 bucket, a PostgreSQL DATABASE_URL_API, exact CORS origins; the memory/SQLite stores and local storage are refused.
ARG NODE_IMAGE=node:22-bookworm-slim

FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM ${NODE_IMAGE} AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_STANDALONE=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npx next build

FROM ${NODE_IMAGE} AS runner
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=8787
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/openapi ./openapi
USER node
EXPOSE 8787
# 200 only when the process answers AND the runtime configuration is valid AND the job database answers (GET /v1/health is public and returns no detail).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:'+(process.env.PORT||8787)+'/v1/health',{signal:AbortSignal.timeout(4000)}).then(r=>process.exit(r.status===200?0:1),()=>process.exit(1))"]
# docker stop sends SIGTERM: the Next.js server finishes in-flight requests and exits (drain period: give `docker stop -t 30` or the orchestrator's equivalent).
STOPSIGNAL SIGTERM
CMD ["node", "server.js"]
