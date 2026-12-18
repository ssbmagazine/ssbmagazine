import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// Tests run inside workerd (Miniflare) with the bindings from wrangler.jsonc.
// Overrides: a tiny fixture site instead of the built SPA, low rate limits
// (tests use a distinct CF-Connecting-IP per case), no search cache, and
// D1 rows-read figures in responses.
export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      miniflare: {
        assets: { directory: "./test/fixtures/site", binding: "ASSETS" },
        bindings: {
          ALLOWED_ORIGINS: "https://portal.example.gov.in",
          SUGGEST_MODE: "off",
          SEARCH_CACHE_SECONDS: "0",
          DEBUG_METRICS: "true",
          DATA_VERSION: "test",
        },
        ratelimits: {
          RL_PDF: { namespace_id: "1001", simple: { limit: 4, period: 60 } },
          RL_SEARCH: { namespace_id: "1002", simple: { limit: 3, period: 60 } },
          RL_SUGGEST: { namespace_id: "1003", simple: { limit: 3, period: 60 } },
        },
      },
    }),
  ],
  test: {
    include: ["test/**/*.test.ts"],
  },
});
