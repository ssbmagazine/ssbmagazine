/**
 * GET /api/article/:id — one article for the in-site article view.
 *
 * The id is the public article id of the D1 export ("2003-05-a07",
 * "2020-special-gurutarangini-a100"; scripts/export_d1.py). The answer is
 * one primary-key read of article_view, which the exporter filled with the
 * piece's metadata and, only when the text is reliably the piece's own,
 * whole and cleanly decoded, its paragraphs (README, "Article view").
 * Anything else is `readable: false` with a reason, and the site opens the
 * PDF instead.
 */
import type { Config, Env } from "./env.ts";
import { clientKey, errorClass, json, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";
import { creditOf, type Credit } from "./search.ts";

export const ARTICLE_PREFIX = "/api/article/";
/** Rate-limit period of RL_ARTICLE (wrangler.jsonc). */
const RL_PERIOD_SECONDS = 60;
/** The longest id accepted (the longest exported is 31 characters). */
const MAX_ID_LENGTH = 64;
/**
 * An edition id (YYYY-MM, or YYYY-special-<words>) and the piece's number
 * in it, two or three digits ("a07", "a100").
 */
const ID_RE = /^(?:19|20)\d{2}-(?:0[1-9]|1[0-2]|special-[a-z0-9]+(?:-[a-z0-9]+)*)-a(?:0[1-9]|[1-9]\d{1,2})$/;

export type Reason = "withheld" | "low_quality" | "no_text";
const REASONS: ReadonlySet<string> = new Set<Reason>(["withheld", "low_quality", "no_text"]);

/** The answer of GET /api/article/:id (contract shared with src/lib/api.ts). */
export interface ArticleView {
  id: string;
  /** Edition id (src/data/issues.json). */
  edition: string;
  /** First page of the piece in the master PDF (1-based). */
  page: number;
  pageEnd: number | null;
  /** null: the title is withheld. */
  title: string | null;
  series: { id: string; name: string; gloss: string | null } | null;
  /** The authors credited by name (several joined with ", "); null for anyone else. */
  author: string | null;
  /** Who wrote the piece, as search results give it (additive). */
  credit: Credit;
  readable: boolean;
  reason: Reason | null;
  /** The text, paragraph by paragraph; empty unless readable. A "\n" inside one keeps verse lines apart. */
  paragraphs: string[];
}

type Row = Record<string, unknown>;

const str = (v: unknown): string | null => (typeof v === "string" ? v : null);
const int = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) && v > 0 ? v : null);

/** The id from the path, when it is one the export could have made. */
export function articleId(pathname: string): string | null {
  if (!pathname.startsWith(ARTICLE_PREFIX)) return null;
  let id = pathname.slice(ARTICLE_PREFIX.length);
  if (id.length > MAX_ID_LENGTH * 3) return null;
  try {
    id = decodeURIComponent(id);
  } catch {
    return null;
  }
  return id.length <= MAX_ID_LENGTH && ID_RE.test(id) ? id : null;
}

function paragraphsOf(value: unknown): string[] | null {
  if (typeof value !== "string" || value === "") return null;
  try {
    const items = JSON.parse(value) as unknown;
    if (Array.isArray(items) && items.length && items.every((p) => typeof p === "string" && p.trim() !== "")) {
      return items as string[];
    }
  } catch {
    /* fall through */
  }
  return null;
}

/**
 * The answer for one article_view row. Defensive: text is shown only when
 * the row says readable AND its paragraphs read as a non-empty list of
 * strings; a row that cannot be read is "no_text", never half-shown.
 */
export function articleView(row: Row): ArticleView {
  const credit = creditOf(row);
  const seriesId = str(row.series_id);
  const seriesName = str(row.series_name);
  const reason = str(row.reason);
  let readable = row.readable === 1;
  let paragraphs = readable ? paragraphsOf(row.paragraphs) : null;
  if (readable && !paragraphs) readable = false;
  if (!readable) paragraphs = null;
  return {
    id: str(row.id) ?? "",
    edition: str(row.edition_id) ?? "",
    page: int(row.page) ?? 1,
    pageEnd: int(row.page_end),
    title: str(row.title),
    series: seriesId && seriesName ? { id: seriesId, name: seriesName, gloss: str(row.series_gloss) } : null,
    author: credit?.kind === "serial" ? credit.authors.join(", ") : null,
    credit,
    readable,
    reason: readable ? null : reason && REASONS.has(reason) ? (reason as Reason) : "no_text",
    paragraphs: paragraphs ?? [],
  };
}

function cacheKey(request: Request, id: string, cfg: Config): Request {
  const key = new URL(`${ARTICLE_PREFIX}${id}`, request.url);
  key.searchParams.set("v", cfg.dataVersion);
  return new Request(key.toString(), { method: "GET" });
}

export async function handleArticle(request: Request, env: Env, cfg: Config, ctx: ExecutionContext): Promise<Response> {
  if (request.method !== "GET") return methodNotAllowed("GET");
  const id = articleId(new URL(request.url).pathname);
  // An id the export cannot have made never reaches D1 (nor the limiter).
  if (!id) return jsonError(404, "not_found");

  if (!(await withinLimit(env.RL_ARTICLE, `article:${clientKey(request)}`))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  const useCache = cfg.articleCacheSeconds > 0 && !cfg.debugMetrics && typeof caches !== "undefined";
  const key = cacheKey(request, id, cfg);
  if (useCache) {
    const cached = await caches.default.match(key);
    if (cached) return cached;
  }

  let row: Row | null;
  let rowsRead = 0;
  try {
    const result = await env.DB.prepare(
      `SELECT id, edition_id, page, page_end, title, series_id, series_name, series_gloss,
              credit, credit_names, readable, reason, paragraphs
         FROM article_view WHERE id = ?`,
    )
      .bind(id)
      .all<Row>();
    row = result.results?.[0] ?? null;
    rowsRead = typeof result.meta?.rows_read === "number" ? result.meta.rows_read : 0;
  } catch (err) {
    // Never the message: it could echo the request.
    console.error(`article failed: ${errorClass(err)}`);
    return jsonError(503, "article_unavailable", "Articles are unavailable right now. Please try again later.");
  }

  const cacheControl = cfg.articleCacheSeconds > 0 ? `public, max-age=${cfg.articleCacheSeconds}` : "no-store";
  let response: Response;
  if (!row) {
    // A well-formed id that the export does not have: cached like an
    // answer (the data version is in the key), so probing costs no reads.
    response = jsonError(404, "not_found", undefined, { "Cache-Control": cacheControl });
  } else {
    const body: Record<string, unknown> = { ...articleView(row) };
    if (cfg.debugMetrics) body.debug = { rowsRead };
    response = json(body, 200, { "Cache-Control": cacheControl });
  }
  if (useCache) ctx.waitUntil(caches.default.put(key, response.clone()));
  return response;
}
