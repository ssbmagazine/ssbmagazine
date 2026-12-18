/**
 * GET /api/suggest?q=<roman letters>&num=5 → Telugu candidates.
 *
 * Port of build_suggestions() in search_ui.py. SUGGEST_MODE decides what
 * runs, because the editor has not yet decided whether typed letters may be
 * sent to Google:
 *   off    (default) 404 — nothing is looked up.
 *   local  built-in word list only; nothing leaves the Worker.
 *   google Google Input Tools, with the word list as fallback. The request
 *          goes from the Worker, so the reader's IP and browser headers are
 *          not passed on; the typed letters are.
 * The Worker never logs the typed text. Cloudflare's own request logs
 * would record it in the URL, so wrangler.jsonc turns off invocation logs
 * and redacts query strings (observability).
 */
import type { Config, Env } from "./env.ts";
import { clientKey, json, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";

const RL_PERIOD_SECONDS = 60;
const MAX_INPUT = 32;
const GOOGLE_TIMEOUT_MS = 2500;
const GOOGLE_ENDPOINT = "https://inputtools.google.com/request";

/** Offline fallback list, as in search_ui.py. */
export const LOCAL_TE: Readonly<Record<string, string>> = {
  sai: "సాయి",
  saayi: "సాయి",
  swami: "స్వామి",
  swamy: "స్వామి",
  prema: "ప్రేమ",
  guru: "గురు",
  katha: "కథ",
  kadha: "కథ",
  balavikas: "బాలవికాస్",
  balavikaas: "బాలవికాస్",
  editor: "ఎడిటర్",
  sathyam: "సత్యం",
  satyam: "సత్యం",
  dharmam: "ధర్మం",
  shanthi: "శాంతి",
  shanti: "శాంతి",
  matha: "మాట",
  maata: "మాట",
  sayimaata: "సాయిమాట",
  sayimata: "సాయిమాట",
};

export interface Suggestion {
  value: string;
  label: string;
  kind: "te" | "local" | "latin";
}

/** Only Telugu letters, ZWNJ/ZWJ and spaces may come back from upstream. */
const TELUGU_RE = /^[\u0C00-\u0C7F\u200C\u200D ]{1,64}$/;

export async function googleCandidates(text: string, num: number): Promise<string[]> {
  const url = new URL(GOOGLE_ENDPOINT);
  url.search = new URLSearchParams({
    text,
    itc: "te-t-i0-und",
    num: String(num),
    cp: "0",
    cs: "1",
    ie: "utf-8",
    oe: "utf-8",
    app: "ssbm-search",
  }).toString();
  const res = await fetch(url.toString(), {
    headers: { "User-Agent": "ssbm-search/1.0", Accept: "application/json" },
    signal: AbortSignal.timeout(GOOGLE_TIMEOUT_MS),
  });
  if (!res.ok) throw new Error(`upstream ${res.status}`);
  const data = (await res.json()) as unknown;
  if (!Array.isArray(data) || data[0] !== "SUCCESS" || !Array.isArray(data[1])) return [];
  const first = data[1][0];
  if (!Array.isArray(first) || !Array.isArray(first[1])) return [];
  return (first[1] as unknown[])
    .filter((c): c is string => typeof c === "string")
    .map((c) => c.trim())
    .filter((c) => TELUGU_RE.test(c));
}

function localCandidates(text: string): string[] {
  const key = text.toLowerCase();
  const out: string[] = [];
  if (LOCAL_TE[key]) out.push(LOCAL_TE[key]);
  for (const [k, v] of Object.entries(LOCAL_TE)) {
    if (k.startsWith(key) || key.startsWith(k)) out.push(v);
  }
  return out;
}

export async function buildSuggestions(
  text: string,
  num: number,
  mode: "local" | "google",
): Promise<{ suggestions: Suggestion[]; source: string }> {
  const out: Suggestion[] = [];
  const seen = new Set<string>();
  const add = (value: string, kind: Suggestion["kind"]) => {
    const v = value.trim();
    if (!v || seen.has(v)) return;
    seen.add(v);
    out.push({ value: v, label: v, kind });
  };

  let source = "local";
  let useLocal = mode === "local";
  if (mode === "google") {
    try {
      for (const c of await googleCandidates(text, num)) add(c, "te");
      source = "google";
    } catch {
      useLocal = true;
      source = "local-fallback";
    }
  }
  if (useLocal) for (const c of localCandidates(text)) add(c, "local");
  add(text, "latin");
  return { suggestions: out.slice(0, Math.max(2, num + 1)), source };
}

export async function handleSuggest(
  request: Request,
  env: Env,
  cfg: Config,
  ctx: ExecutionContext,
): Promise<Response> {
  if (request.method !== "GET") return methodNotAllowed("GET");
  if (cfg.suggestMode === "off") {
    return jsonError(404, "suggest_disabled", "Phonetic suggestions are turned off.");
  }

  const url = new URL(request.url);
  const raw = (url.searchParams.get("q") ?? "").trim();
  if (!/^[A-Za-z]{1,32}$/.test(raw)) {
    return jsonError(400, "invalid_query", `q is 1–${MAX_INPUT} Roman letters.`);
  }
  // Lower-cased once: the cache key, the upstream request and the echoed q
  // all use the same form, so a cached reply never shows another caller's text.
  const q = raw.toLowerCase();
  const numRaw = url.searchParams.get("num") ?? "5";
  const num = /^\d{1,2}$/.test(numRaw) ? Math.min(8, Math.max(1, Number(numRaw))) : 5;

  if (!(await withinLimit(env.RL_SUGGEST, `suggest:${clientKey(request)}`))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  // Same letters → same candidates: cache them at the edge for a day.
  const cacheKey = new Request(
    new URL(`/api/suggest?mode=${cfg.suggestMode}&num=${num}&q=${q}`, request.url).toString(),
  );
  const cache = typeof caches !== "undefined" ? caches.default : null;
  if (cache) {
    const hit = await cache.match(cacheKey);
    if (hit) return hit;
  }

  const { suggestions, source } = await buildSuggestions(q, num, cfg.suggestMode);
  const cacheable = source !== "local-fallback";
  const response = json({ q, suggestions, source }, 200, {
    "Cache-Control": cacheable ? "public, max-age=86400" : "no-store",
  });
  if (cache && cacheable) ctx.waitUntil(cache.put(cacheKey, response.clone()));
  return response;
}
