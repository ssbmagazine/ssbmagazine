/**
 * GET /api/suggest?q=<Latin letters>&num=5 → Telugu candidates for phonetic
 * typing (a reader types "swami", the site offers "స్వామి").
 *
 * Port of build_suggestions() in search_ui.py. SUGGEST_MODE:
 *   google (default, editor's decision) Google Input Tools transliteration,
 *          asked by the Worker, with the local word list as fallback.
 *   local  the local word list only; nothing leaves the Worker.
 *   off    404; nothing is looked up.
 *
 * Google Input Tools is free but unofficial (no key, no agreement): it can
 * change, slow down or stop at any time. So the Worker:
 * - sends a fresh request with only the typed letters: no cookies, none of
 *   the reader's headers or address, and a generic User-Agent (Cloudflare
 *   adds its own CF-Worker header, which names this site's domain);
 * - waits at most GOOGLE_TIMEOUT_MS;
 * - caches good answers at the edge for SUGGEST_CACHE_SECONDS, keyed on the
 *   mode, num and the lower-cased letters, so each word is asked once a week;
 * - on an error, a timeout, a non-200 answer or unexpected JSON answers from
 *   the local word list (not cached) and leaves Google alone for
 *   GOOGLE_BACKOFF_MS, so an outage does not slow every keystroke.
 * The Worker never logs the typed text. Cloudflare's own request logs would
 * record it in the URL, so wrangler.jsonc turns off invocation logs and
 * redacts query strings (observability).
 */
import type { Config, Env } from "./env.ts";
import { clientKey, json, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";
import { stripJoiners } from "./search.ts";
import generated from "./suggest-words.json";

const RL_PERIOD_SECONDS = 60;
export const MAX_INPUT = 40;
export const GOOGLE_TIMEOUT_MS = 1200;
export const GOOGLE_BACKOFF_MS = 30_000;
const GOOGLE_ENDPOINT = "https://inputtools.google.com/request";
/** A plain browser-like User-Agent that names neither the site nor the reader. */
export const GOOGLE_USER_AGENT = "Mozilla/5.0 (compatible)";
/** Edge cache for good answers (7 days); browsers keep them for a day. */
export const SUGGEST_CACHE_SECONDS = 7 * 86_400;
const BROWSER_CACHE_SECONDS = 86_400;

/** Hand-checked spellings, as in search_ui.py. */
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
  ramayanam: "రామాయణం",
  raamaayanam: "రామాయణం",
};

export interface Suggestion {
  value: string;
  label: string;
  kind: "te" | "local" | "latin";
}

/** Only Telugu letters, ZWNJ/ZWJ and spaces may come back from upstream. */
const TELUGU_RE = /^[\u0C00-\u0C7F\u200C\u200D ]{1,64}$/;

/**
 * A spelling-tolerant key for Latin letters: "swami", "swamy", "svaami"
 * and "swamee" all give "svami"; "shanthi" and "shanti" give "santi".
 * Aspiration, long vowels, doubled letters and a y between vowels are
 * folded away, because readers type them inconsistently.
 */
export function phoneticKey(latin: string): string {
  return latin
    .toLowerCase()
    .replace(/[^a-z]/g, "")
    .replace(/chh|ch/g, "c")
    .replace(/([kgjtdpb])h/g, "$1")
    .replace(/sh/g, "s")
    .replace(/w/g, "v")
    .replace(/z/g, "j")
    .replace(/q/g, "k")
    .replace(/x/g, "ks")
    .replace(/f/g, "p")
    .replace(/ee/g, "i")
    .replace(/oo/g, "u")
    .replace(/y$/, "i")
    .replace(/([aeiou])y([aeiou])/g, "$1$2")
    .replace(/(.)\1+/g, "$1");
}

interface LocalWord {
  key: string;
  te: string;
}

/**
 * The local word list: the hand-checked spellings above plus words from the
 * catalogue's series names (src/suggest-words.json, written by
 * scripts/suggest_words.py with a simple Telugu → Latin romanisation).
 */
export const LOCAL_WORDS: readonly LocalWord[] = (() => {
  const seen = new Set<string>();
  const out: LocalWord[] = [];
  const pairs: [string, string][] = [
    ...Object.entries(LOCAL_TE),
    ...(generated.words as [string, string][]),
  ];
  for (const [latin, te] of pairs) {
    const key = phoneticKey(latin);
    if (!key || !TELUGU_RE.test(te) || seen.has(`${key} ${te}`)) continue;
    seen.add(`${key} ${te}`);
    out.push({ key, te });
  }
  return out;
})();

/** Words whose key equals the typed key, then completions (closest first), then words the typing extends. */
export function localCandidates(text: string, num: number): string[] {
  const key = phoneticKey(text);
  if (!key) return [];
  const scored: [number, string][] = [];
  for (const word of LOCAL_WORDS) {
    if (word.key === key) scored.push([0, word.te]);
    else if (word.key.startsWith(key)) scored.push([1 + word.key.length - key.length, word.te]);
    else if (word.key.length >= 3 && key.startsWith(word.key)) scored.push([1000 + key.length - word.key.length, word.te]);
  }
  scored.sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0));
  return [...new Set(scored.map(([, te]) => te))].slice(0, num);
}

/** Thrown for every way Google can fail; the caller falls back to the local list. */
class UpstreamError extends Error {}

/**
 * Asks Google Input Tools. Resolves to the Telugu candidates (possibly none);
 * rejects with UpstreamError on a network error, timeout, redirect, non-200
 * answer or a body that is not the expected JSON.
 */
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
  }).toString();
  let data: unknown;
  try {
    // A new Headers object: nothing from the reader's request is passed on.
    const res = await fetch(url.toString(), {
      method: "GET",
      headers: { "User-Agent": GOOGLE_USER_AGENT, Accept: "application/json" },
      redirect: "manual",
      signal: AbortSignal.timeout(GOOGLE_TIMEOUT_MS),
    });
    if (res.status !== 200) throw new UpstreamError(`status ${res.status}`);
    data = JSON.parse(await res.text());
  } catch (err) {
    throw err instanceof UpstreamError ? err : new UpstreamError(err instanceof Error ? err.name : "error");
  }
  // ["SUCCESS", [["swami", ["స్వామి", …], [], {…}]]]
  if (!Array.isArray(data) || data[0] !== "SUCCESS" || !Array.isArray(data[1])) {
    throw new UpstreamError("unexpected reply");
  }
  const first = data[1][0];
  if (first === undefined) return [];
  if (!Array.isArray(first) || !Array.isArray(first[1])) throw new UpstreamError("unexpected reply");
  return (first[1] as unknown[])
    .filter((c): c is string => typeof c === "string")
    .map((c) => stripJoiners(c.normalize("NFC")).trim())
    .filter((c) => TELUGU_RE.test(c));
}

/** Per isolate: until this time, Google is not asked (it failed recently). */
let googleRetryAt = 0;
let clock: () => number = () => Date.now();

/** For tests. */
export function resetSuggestState(now: () => number = () => Date.now()): void {
  googleRetryAt = 0;
  clock = now;
}

export type SuggestSource = "google" | "local" | "local-fallback";

export async function buildSuggestions(
  text: string,
  num: number,
  mode: "local" | "google",
): Promise<{ suggestions: Suggestion[]; source: SuggestSource }> {
  const out: Suggestion[] = [];
  const seen = new Set<string>();
  const add = (value: string, kind: Suggestion["kind"]) => {
    const v = value.trim();
    if (!v || seen.has(v)) return;
    seen.add(v);
    out.push({ value: v, label: v, kind });
  };

  let source: SuggestSource = "local";
  if (mode === "google") {
    if (clock() < googleRetryAt) {
      source = "local-fallback";
    } else {
      try {
        for (const c of await googleCandidates(text, num)) add(c, "te");
        source = "google";
      } catch (err) {
        if (!(err instanceof UpstreamError)) throw err;
        googleRetryAt = clock() + GOOGLE_BACKOFF_MS;
        // Only the kind of failure: never the typed text.
        console.warn(`suggest: Google Input Tools failed (${err.message}); local list for ${GOOGLE_BACKOFF_MS / 1000} s`);
        source = "local-fallback";
      }
    }
  }
  // The local list fills in when Google is off, failed, or had nothing.
  if (out.length === 0) for (const c of localCandidates(text, num)) add(c, "local");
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
  if (!new RegExp(`^[A-Za-z]{1,${MAX_INPUT}}$`).test(raw)) {
    return jsonError(400, "invalid_query", `q is 1–${MAX_INPUT} Latin letters.`);
  }
  // Lower-cased once: the cache key, the upstream request and the echoed q
  // all use the same form, so a cached reply never shows another caller's text.
  const q = raw.toLowerCase();
  const numRaw = url.searchParams.get("num") ?? "5";
  const num = /^\d{1,2}$/.test(numRaw) ? Math.min(8, Math.max(1, Number(numRaw))) : 5;

  if (!(await withinLimit(env.RL_SUGGEST, `suggest:${clientKey(request)}`))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  // Same letters → same candidates: one edge cache entry per normalised input
  // (and per version of the local list, which a deploy can change).
  const cacheKey = new Request(
    new URL(`/api/suggest?mode=${cfg.suggestMode}&w=${generated.version}&num=${num}&q=${q}`, request.url).toString(),
  );
  const cache = typeof caches !== "undefined" ? caches.default : null;
  if (cache) {
    const hit = await cache.match(cacheKey);
    if (hit) {
      const fresh = new Response(hit.body, hit);
      fresh.headers.set("Cache-Control", `public, max-age=${BROWSER_CACHE_SECONDS}`);
      return fresh;
    }
  }

  const { suggestions, source } = await buildSuggestions(q, num, cfg.suggestMode);
  const body = { q, suggestions, source };
  if (source === "local-fallback") return json(body, 200, { "Cache-Control": "no-store" });
  if (cache) {
    ctx.waitUntil(cache.put(cacheKey, json(body, 200, { "Cache-Control": `public, max-age=${SUGGEST_CACHE_SECONDS}` })));
  }
  return json(body, 200, { "Cache-Control": `public, max-age=${BROWSER_CACHE_SECONDS}` });
}
