/**
 * Client for the Worker's search API (worker/src/search.ts, suggest.ts;
 * contract in worker/README.md, "Search API"). Same origin only: the Worker
 * refuses calls from other sites, and the Vite dev server proxies /api.
 */

export type SearchMode = "catalog" | "fulltext";
export type CatalogKind = "heading" | "author" | "series";

export type SnippetPart = { text: string; match: boolean };

export type Credit = { kind: "serial"; authors: string[] } | { kind: "individual" } | null;

export type SearchHit = {
  kind: CatalogKind | "article";
  edition: { id: string; year: number; month: number | null; slug: string; title: string };
  article: { id: string; title: string; readable?: boolean } | null;
  /** PDF page to open in the reader (1-based), when known. */
  page: number | null;
  pages?: [number | null, number | null];
  text?: string;
  series?: string | null;
  seriesNumber?: number | null;
  credit: Credit;
  snippet: SnippetPart[];
};

export type SearchResponse = {
  query: { q: string; mode: SearchMode; scope: string; kind: CatalogKind | null; exact: boolean };
  page: number;
  limit: number;
  hasMore: boolean;
  engine: string;
  notices: string[];
  results: SearchHit[];
};

export type SearchRequest = {
  q: string;
  mode: SearchMode;
  kind: CatalogKind | null;
  scope: string;
  exact: boolean;
  page: number;
};

/** The server's caps (LIMITS in worker/src/search.ts). */
export const SEARCH_LIMITS = {
  pageSize: 20,
  /** page × limit may not exceed this. */
  maxWindow: 200,
  queryCodePoints: 100,
  terms: 8,
} as const;

export class ApiError extends Error {
  constructor(
    /** HTTP status, or 0 for a network failure. */
    readonly status: number,
    /** The API's error code (rate_limited, search_unavailable, query_too_long, …). */
    readonly code: string,
    /** Seconds to wait, from Retry-After (429 only). */
    readonly retryAfter: number | null = null,
  ) {
    super(code);
    this.name = "ApiError";
  }
}

const API_BASE = "/api";

async function getJson<T>(path: string, params: URLSearchParams | null, signal?: AbortSignal): Promise<T> {
  let res: Response;
  const query = params?.toString();
  try {
    res = await fetch(`${API_BASE}/${path}${query ? `?${query}` : ""}`, {
      signal,
      headers: { Accept: "application/json" },
    });
  } catch (err) {
    if ((err as { name?: string }).name === "AbortError") throw err;
    throw new ApiError(0, "network");
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* not JSON (an HTML 404 page, a proxy error) */
  }
  if (!res.ok || body === null) {
    const code =
      body && typeof body === "object" && typeof (body as { error?: unknown }).error === "string"
        ? (body as { error: string }).error
        : res.status === 429
          ? "rate_limited"
          : "unavailable";
    const retry = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, code, Number.isFinite(retry) && retry > 0 ? retry : null);
  }
  return body as T;
}

export function searchParamsFor(req: SearchRequest): URLSearchParams {
  const params = new URLSearchParams({ q: req.q });
  if (req.mode !== "catalog") params.set("mode", req.mode);
  if (req.mode === "catalog" && req.kind) params.set("kind", req.kind);
  if (req.scope && req.scope !== "all") params.set("scope", req.scope);
  if (req.exact) params.set("exact", "1");
  params.set("limit", String(SEARCH_LIMITS.pageSize));
  if (req.page > 1) params.set("page", String(req.page));
  return params;
}

/** Answers kept for this visit, so back/forward and repeated searches cost nothing. */
const searchCache = new Map<string, SearchResponse>();

export function cachedSearch(req: SearchRequest): SearchResponse | undefined {
  return searchCache.get(searchParamsFor(req).toString());
}

export async function search(req: SearchRequest, signal?: AbortSignal): Promise<SearchResponse> {
  const params = searchParamsFor(req);
  const key = params.toString();
  const hit = searchCache.get(key);
  if (hit) return hit;
  const body = await getJson<SearchResponse>("search", params, signal);
  if (searchCache.size > 60) searchCache.delete(searchCache.keys().next().value as string);
  searchCache.set(key, body);
  return body;
}

export type Suggestion = { value: string; label: string; kind: "te" | "local" | "latin" };

const suggestCache = new Map<string, string[]>();

/** Telugu spellings for 1–40 Latin letters (the Latin text itself is not included). */
export async function suggest(latin: string, signal?: AbortSignal): Promise<string[]> {
  const q = latin.toLowerCase();
  const hit = suggestCache.get(q);
  if (hit) return hit;
  const body = await getJson<{ q: string; suggestions: Suggestion[] }>(
    "suggest",
    new URLSearchParams({ q, num: "5" }),
    signal,
  );
  const values = body.suggestions.filter((s) => s.kind !== "latin").map((s) => s.value);
  suggestCache.set(q, values);
  return values;
}

export function cachedSuggest(latin: string): string[] | undefined {
  return suggestCache.get(latin.toLowerCase());
}

/** GET /api/article/:id: one article as text (contract shared with worker/). */
export type Article = {
  /** D1 article id, e.g. "2003-05-a07". */
  id: string;
  /** Edition id (src/data/issues.json). */
  edition: string;
  /** First page in the MASTER PDF (1-based); readerLink() adds the edition's pageOffset. */
  page: number;
  pageEnd: number | null;
  /** null: the title is withheld. */
  title: string | null;
  series: { id: string; name: string; gloss: string | null } | null;
  /** The authors credited by name (the catalogue's named authors); null otherwise. */
  author: string | null;
  readable: boolean;
  reason: "withheld" | "low_quality" | "no_text" | null;
  paragraphs: string[];
};

const articleCache = new Map<string, Article>();

export async function fetchArticle(id: string, signal?: AbortSignal): Promise<Article> {
  const hit = articleCache.get(id);
  if (hit) return hit;
  const body = await getJson<Article>(`article/${encodeURIComponent(id)}`, null, signal);
  if (articleCache.size > 40) articleCache.delete(articleCache.keys().next().value as string);
  articleCache.set(id, body);
  return body;
}
