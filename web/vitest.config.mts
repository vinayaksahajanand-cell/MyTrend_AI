import { defineConfig } from "vitest/config";

// fileParallelism is OFF on purpose: the integration test files share ONE real PostgreSQL table and each starts by truncating it, so parallel files would delete each other's rows.
export default defineConfig({
  test: { include: ["test/**/*.test.ts"], environment: "node", testTimeout: 60000, hookTimeout: 60000, pool: "forks", fileParallelism: false, env: { NODE_ENV: "test" } },
});
