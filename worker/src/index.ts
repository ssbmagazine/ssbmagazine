/**
 * Sathya Sai Balavikas archive Worker.
 *
 *   /pdf/issues/YYYY/<slug>.pdf  edition PDFs from the private R2 bucket
 *   /api/search                  catalogue and full-text search (D1)
 *   /api/article/:id             one article for the in-site article view (D1)
 *   /api/suggest                 phonetic Telugu suggestions (Google Input Tools, local fallback)
 *   /api/health                  liveness; ?deep=1 also checks D1
 *   everything else              the SPA (Workers Static Assets)
 *
 * Only /api/* and /pdf/* run the Worker first (wrangler.jsonc); other paths
 * are served by the asset store, with headers from the generated _headers.
 */
import { ARTICLE_PREFIX, handleArticle } from "./article.ts";
import { readConfig, type Config, type Env } from "./env.ts";
import { clientKey, errorClass, json, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";
import { handlePdf } from "./pdf.ts";
import { handleSearch } from "./search.ts";
import { classifyRequestSource, isNavigation, withSecurityHeaders, type ResponseKind } from "./security.ts";
import { handleSuggest } from "./suggest.ts";

async function handleHealth(request: Request, env: Env, cfg: Config): Promise<Response> {
  if (request.method !== "GET") return methodNotAllowed("GET");
  const body: Record<string, unknown> = {
    ok: true,
    service: "ssbmagazine",
    dataVersion: cfg.dataVersion,
    suggest: cfg.suggestMode,
  };
  if (new URL(request.url).searchParams.get("deep") === "1") {
    if (!(await withinLimit(env.RL_SEARCH, `search:${clientKey(request)}`))) return tooManyRequests(60);
    try {
      // Only the data version and counts; export details stay private.
      const { results } = await env.DB.prepare(
        "SELECT key, value FROM meta WHERE key IN ('data_version', 'editions', 'articles', 'catalog')",
      ).all<{ key: string; value: string }>();
      body.d1 = { ok: true, ...Object.fromEntries((results ?? []).map((r) => [r.key, r.value])) };
    } catch (err) {
      console.error(`health: D1 check failed: ${errorClass(err)}`);
      body.ok = false;
      body.d1 = { ok: false };
      return json(body, 503);
    }
  }
  return json(body);
}

async function route(request: Request, env: Env, cfg: Config, ctx: ExecutionContext): Promise<[Response, ResponseKind]> {
  const { pathname } = new URL(request.url);

  if (pathname.startsWith("/pdf/")) return [await handlePdf(request, env, cfg), "pdf"];

  if (pathname === "/api" || pathname.startsWith("/api/")) {
    // Same-origin API: no CORS headers, and requests from other sites are
    // refused before they cost a D1 read.
    if (classifyRequestSource(request, []) === "foreign") {
      return [jsonError(403, "forbidden", "This API is only for this site."), "api"];
    }
    if (pathname.startsWith(ARTICLE_PREFIX)) return [await handleArticle(request, env, cfg, ctx), "api"];
    switch (pathname) {
      case "/api/search":
        return [await handleSearch(request, env, cfg, ctx), "api"];
      case "/api/suggest":
        return [await handleSuggest(request, env, cfg, ctx), "api"];
      case "/api/health":
        return [await handleHealth(request, env, cfg), "api"];
      default:
        return [jsonError(404, "not_found"), "api"];
    }
  }

  // The asset store only hands us requests it could not match. Page loads get
  // the SPA shell; anything else is a plain 404.
  if ((request.method === "GET" || request.method === "HEAD") && isNavigation(request)) {
    return [await env.ASSETS.fetch(request), "asset"];
  }
  return [new Response("Not found\n", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } }), "asset"];
}

export default {
  async fetch(request, env, ctx): Promise<Response> {
    const cfg = readConfig(env);
    let response: Response;
    let kind: ResponseKind;
    try {
      [response, kind] = await route(request, env, cfg, ctx);
    } catch (err) {
      // The class and stack frames, not the message (it could hold request text).
      const frames = err instanceof Error && err.stack ? err.stack.split("\n").slice(1, 6).join("\n") : "";
      console.error(`unhandled error: ${errorClass(err)}\n${frames}`);
      [response, kind] = [jsonError(500, "internal_error"), "api"];
    }
    return withSecurityHeaders(response, kind, cfg.allowedOrigins);
  },
} satisfies ExportedHandler<Env>;
