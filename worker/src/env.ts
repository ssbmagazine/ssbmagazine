import { parseOriginList } from "./security.ts";

/** Bindings and vars declared in wrangler.jsonc. */
export interface Env {
  ASSETS: Fetcher;
  PDFS: R2Bucket;
  DB: D1Database;
  RL_PDF?: RateLimit;
  RL_SEARCH?: RateLimit;
  RL_SUGGEST?: RateLimit;
  /** One key for all readers: caps D1 reads per location (search.ts, SEARCH_ALL_KEY). */
  RL_SEARCH_ALL?: RateLimit;
  /** Per reader, for /api/article/:id (article.ts). */
  RL_ARTICLE?: RateLimit;
  ALLOWED_ORIGINS?: string;
  SUGGEST_MODE?: string;
  PDF_ALLOW_DIRECT?: string;
  PDF_CACHE_SECONDS?: string;
  SEARCH_CACHE_SECONDS?: string;
  ARTICLE_CACHE_SECONDS?: string;
  DATA_VERSION?: string;
  DEBUG_METRICS?: string;
}

export type SuggestMode = "off" | "local" | "google";

export interface Config {
  allowedOrigins: string[];
  suggestMode: SuggestMode;
  pdfAllowDirect: boolean;
  pdfCacheSeconds: number;
  searchCacheSeconds: number;
  articleCacheSeconds: number;
  dataVersion: string;
  debugMetrics: boolean;
}

function flag(value: string | undefined, fallback: boolean): boolean {
  if (value === undefined || value.trim() === "") return fallback;
  return /^(1|true|yes|on)$/i.test(value.trim());
}

function seconds(value: string | undefined, fallback: number): number {
  const n = Number(value);
  return Number.isInteger(n) && n >= 0 && n <= 31_536_000 ? n : fallback;
}

/**
 * Reads vars with safe defaults: anything unrecognised falls back to the
 * strict setting. SUGGEST_MODE defaults to "google" (editor's decision); a
 * value that is set but not recognised turns suggestions off.
 */
export function readConfig(env: Env): Config {
  const mode = (env.SUGGEST_MODE ?? "").trim().toLowerCase() || "google";
  return {
    allowedOrigins: parseOriginList(env.ALLOWED_ORIGINS),
    suggestMode: mode === "local" || mode === "google" ? mode : "off",
    pdfAllowDirect: flag(env.PDF_ALLOW_DIRECT, true),
    pdfCacheSeconds: seconds(env.PDF_CACHE_SECONDS, 86_400),
    searchCacheSeconds: seconds(env.SEARCH_CACHE_SECONDS, 300),
    articleCacheSeconds: seconds(env.ARTICLE_CACHE_SECONDS, 300),
    dataVersion: (env.DATA_VERSION ?? "").trim().slice(0, 64) || "dev",
    debugMetrics: flag(env.DEBUG_METRICS, false),
  };
}
