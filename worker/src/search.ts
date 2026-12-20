/**
 * GET /api/search → D1.
 *
 * Port of SSBMDatabase.search_catalog / search_articles from the
 * ssbm-extraction-index-search repo (db_manager.py), as search_ui.py calls
 * them:
 *
 * - mode=catalog  (P1): FTS5 unicode61 over catalogue entries (heading /
 *   author / series). One word → prefix match; several words → all words;
 *   exact → the words as one phrase.
 * - mode=fulltext (P2): FTS5 trigram over article bodies (substring match);
 *   exact → FTS5 unicode61 whole-word match over title, series and body.
 * - scope: all | decade ("2000s") | year ("2004"), on the edition year.
 *
 * Differences from the Python code, all deliberate:
 * - User text is never passed to FTS5 as query syntax. Each word is quoted,
 *   so operators (AND/OR/NOT/NEAR, column filters, ^, parentheses) are
 *   literal text and malformed input cannot reach the LIKE fallback path.
 *   A trailing * on a word still asks for a prefix match in unicode61 modes.
 * - Authors (names shown, 20 Dec 2026): a hit names the authors the
 *   catalogue names (credit {kind: "serial", authors}; the kind keeps its
 *   old name); a byline it does not name, a child's for example, is
 *   {kind: "individual"}, with no name. The exact
 *   full-text index has no authors column (scripts/export_d1.py).
 * - Results are paginated (limit + page, at most LIMITS.maxWindow deep) and
 *   carry the page to open.
 * - Substring search with a word under 3 letters: Python finds nothing (the
 *   trigram index cannot match it). Here short words next to longer ones
 *   are checked as plain substrings in every match of the longer words when
 *   there are at most SHORT_TERM_CANDIDATES of them (in the scope).
 *   Otherwise, and for a query of only short words, the search is answered
 *   from the word index as word beginnings (notice "short_terms").
 * - Without the trigram index (a D1 without the tokenizer, or during a
 *   re-import) substring search falls back to word beginnings in the word
 *   index (notice "substring_unavailable"), not to a table scan.
 *
 * D1 cost (D1 bills the rows each query reads): every query starts from the
 * FTS5 index (CROSS JOIN fixes the join order), a kind filter uses
 * catalog_kind_fts, where the kind is an indexed column, and row ids are
 * year-major (export_d1.py) so a year or decade scope is a rowid range that
 * FTS5 applies inside the index.
 * What is left grows with how deep a page is (skipped rows are read too),
 * so paging is capped and costs rate-limit units in proportion. A short
 * word checked in the article text reads the article of every candidate,
 * so that is done only for a bounded number of candidates, which cost
 * extra units.
 */
import type { Config, Env } from "./env.ts";
import { clientKey, errorClass, json, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";

export type SearchMode = "catalog" | "fulltext";
export type CatalogKind = "heading" | "author" | "series";

export interface Term {
  text: string;
  prefix: boolean;
}

export interface SearchParams {
  q: string;
  terms: Term[];
  mode: SearchMode;
  scope: string;
  yearFrom: number | null;
  yearTo: number | null;
  kind: CatalogKind | null;
  exact: boolean;
  limit: number;
  page: number;
}

export const LIMITS = {
  rawQueryChars: 200,
  queryCodePoints: 100,
  terms: 8,
  termCodePoints: 40,
  maxLimit: 50,
  defaultLimit: 20,
  maxPage: 20,
  /** page × limit may not exceed this: skipped rows are read too. */
  maxWindow: 200,
} as const;

/** Row ids are year * YEAR_ID_STRIDE + n (scripts/export_d1.py, ID_STRIDE). */
export const YEAR_ID_STRIDE = 100_000;

const RL_PERIOD_SECONDS = 60;
/**
 * Rate-limit units: one per 20 results up to the requested page (page ×
 * limit), at least one. A search reads at most about 4 D1 rows per result
 * up to its page (catalogue: index, entry, edition, article; full text: 3;
 * measured on the full archive: 83 rows for page 1 of 20, 803 for the
 * deepest page), so a unit is at most about 80 rows.
 */
const RL_RESULTS_PER_UNIT = 20;
/**
 * The shared key of RL_SEARCH_ALL: every search that misses the cache spends
 * its units here too, whoever sends it, so two readers' keys (or an IPv6 /48
 * of them) cannot spend more than this cap of D1 reads together. The binding
 * still admits the call that crosses its limit (it checks the counter before
 * adding `delta`), so the most it admits in a period is (limit − 1 +
 * MAX_SEARCH_COST) units: wrangler.jsonc sizes RL_SEARCH_ALL from that
 * (README, "Free plan limits budget").
 */
export const SEARCH_ALL_KEY = "search:all";
/**
 * Short words next to longer ones (substring search) are checked in the
 * article text of every match of the longer words when there are at most
 * this many matches (in the scope); with more, the search is answered as
 * word beginnings. Each candidate reads at most 3 rows (counted, then the
 * index row and the article for the check), so 25 candidates are one more
 * unit (about 75 rows).
 */
export const SHORT_TERM_CANDIDATES = 75;
const RL_CANDIDATES_PER_UNIT = 25;
/** The most units one search costs: the deepest page and the short-word candidates (13). */
export const MAX_SEARCH_COST =
  Math.ceil(LIMITS.maxWindow / RL_RESULTS_PER_UNIT) + Math.ceil(SHORT_TERM_CANDIDATES / RL_CANDIDATES_PER_UNIT);
/** D1 rows one unit reads at most (measured worst case: catalogue page 1, 83 rows). */
export const ROWS_PER_UNIT = 83;
/** After the trigram table is found missing, use the fallback for this long, then look again. */
export const TRIGRAM_RETRY_MS = 60_000;
/** Highlight markers: control characters never present in exported text. */
const HL_OPEN = "\u0002";
const HL_CLOSE = "\u0003";
const ELLIPSIS = "…";
const MIN_TRIGRAM_CODEPOINTS = 3;

type ParseResult = { ok: true; params: SearchParams } | { ok: false; error: string; detail: string };

const fail = (error: string, detail: string): ParseResult => ({ ok: false, error, detail });

function codePoints(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

/**
 * Drops the invisible joiners (ZWNJ U+200C, ZWJ U+200D) that phone keyboards
 * add at a word's end or after a vowel ("సుప్రజ\u200C" found nothing). A joiner
 * stays only where Telugu spelling puts one and the index holds it: right
 * after a virama and before a Telugu letter ("బాలవికాస్\u200Cలో").
 */
export function stripJoiners(text: string): string {
  return text.replace(/(?<!\u0C4D)[\u200C\u200D]|[\u200C\u200D](?![\u0C00-\u0C7F])/gu, "");
}

/** Removes control and invisible formatting characters, and stray joiners (stripJoiners). */
function cleanText(raw: string): string {
  return stripJoiners(
    raw
      .normalize("NFC")
      .replace(/(?![\u200C\u200D])[\p{Cc}\p{Cf}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/gu, " ")
      .replace(/\s+/g, " ")
      .trim(),
  );
}

/** Splits cleaned text into search words; quotes and stars are syntax, not text. */
export function tokenize(q: string): Term[] {
  const terms: Term[] = [];
  for (const word of q.split(" ")) {
    const prefix = /\*+$/.test(word);
    const text = word.replace(/["*]/g, "");
    if (/[\p{L}\p{N}\p{M}]/u.test(text)) terms.push({ text, prefix });
  }
  return terms;
}

function smallInt(value: string | null, fallback: number, min: number, max: number): number | null {
  if (value === null || value === "") return fallback;
  if (!/^\d{1,4}$/.test(value)) return null;
  const n = Number(value);
  return n >= min && n <= max ? n : null;
}

export function parseScope(scope: string): { yearFrom: number | null; yearTo: number | null } | null {
  if (scope === "" || scope === "all") return { yearFrom: null, yearTo: null };
  const decade = /^(\d{4})s$/.exec(scope);
  if (decade) {
    const start = Number(decade[1]);
    if (start % 10 !== 0 || start < 1990 || start > 2090) return null;
    return { yearFrom: start, yearTo: start + 9 };
  }
  if (/^\d{4}$/.test(scope)) {
    const year = Number(scope);
    if (year < 1990 || year > 2099) return null;
    return { yearFrom: year, yearTo: year };
  }
  return null;
}

export function parseSearchParams(url: URL): ParseResult {
  const sp = url.searchParams;
  const rawQ = sp.get("q");
  if (rawQ === null || rawQ.trim() === "") return fail("missing_query", "Parameter q is required.");
  if (rawQ.length > LIMITS.rawQueryChars) return fail("query_too_long", "The query is too long.");
  const q = cleanText(rawQ);
  if (codePoints(q) > LIMITS.queryCodePoints) return fail("query_too_long", "The query is too long.");
  const terms = tokenize(q);
  if (terms.length === 0) return fail("empty_query", "The query has no letters or digits.");
  if (terms.length > LIMITS.terms) return fail("too_many_terms", `Use at most ${LIMITS.terms} words.`);
  if (terms.some((t) => codePoints(t.text) > LIMITS.termCodePoints)) {
    return fail("term_too_long", `Words can be at most ${LIMITS.termCodePoints} letters.`);
  }

  const mode = sp.get("mode") ?? "catalog";
  if (mode !== "catalog" && mode !== "fulltext") return fail("invalid_mode", "mode is catalog or fulltext.");

  const scope = (sp.get("scope") ?? "all").trim() || "all";
  const years = parseScope(scope);
  if (!years) return fail("invalid_scope", "scope is all, a decade like 2000s, or a year.");

  const kindRaw = sp.get("kind") ?? "";
  let kind: CatalogKind | null = null;
  if (kindRaw !== "") {
    if (kindRaw !== "heading" && kindRaw !== "author" && kindRaw !== "series") {
      return fail("invalid_kind", "kind is heading, author or series.");
    }
    // The research UI always sends its kind selector; it only applies to the catalogue.
    kind = mode === "catalog" ? kindRaw : null;
  }

  const exactRaw = sp.get("exact") ?? "";
  if (!["", "0", "1", "true", "false"].includes(exactRaw)) return fail("invalid_exact", "exact is 1 or 0.");
  const exact = exactRaw === "1" || exactRaw === "true";

  const limit = smallInt(sp.get("limit"), LIMITS.defaultLimit, 1, LIMITS.maxLimit);
  if (limit === null) return fail("invalid_limit", `limit is 1–${LIMITS.maxLimit}.`);
  const page = smallInt(sp.get("page"), 1, 1, LIMITS.maxPage);
  if (page === null) return fail("invalid_page", `page is 1–${LIMITS.maxPage}.`);
  if (page * limit > LIMITS.maxWindow) {
    return fail("page_too_deep", `Only the first ${LIMITS.maxWindow} results can be paged through; narrow the search.`);
  }

  return {
    ok: true,
    params: { q, terms, mode, scope, ...years, kind, exact, limit, page },
  };
}

/**
 * How many candidates a substring search may check for short words (words
 * under 3 letters next to longer ones), or 0 when it checks none.
 */
export function shortTermCandidates(params: SearchParams): number {
  if (params.mode !== "fulltext" || params.exact) return 0;
  const short = params.terms.filter(isShortTerm).length;
  if (short === 0 || short === params.terms.length) return 0;
  return SHORT_TERM_CANDIDATES;
}

/** Rate-limit units this search costs (the Workers Rate Limiting binding's `delta`). */
export function searchCost(params: SearchParams): number {
  const results = Math.ceil((params.page * params.limit) / RL_RESULTS_PER_UNIT);
  const candidates = Math.ceil(shortTermCandidates(params) / RL_CANDIDATES_PER_UNIT);
  return Math.max(1, results + candidates);
}

/** An FTS5 string literal: the text is data, never query syntax. */
export function ftsString(text: string): string {
  return `"${text.replace(/"/g, '""')}"`;
}

/**
 * search_catalog: exact → one phrase; one word → prefix; several → all
 * words. With a kind, the query is for catalog_kind_fts, where the kind is
 * an indexed column: the filter narrows the match inside FTS5 instead of
 * reading every matching entry.
 */
export function catalogMatch(terms: Term[], exact: boolean, kind: CatalogKind | null = null): string {
  let text: string;
  if (exact) text = ftsString(terms.map((t) => t.text).join(" "));
  else if (terms.length === 1) text = `${ftsString(terms[0].text)}*`;
  else text = terms.map((t) => ftsString(t.text) + (t.prefix ? "*" : "")).join(" ");
  return kind ? `text : (${text}) AND kind : ${ftsString(kind)}` : text;
}

/** search_articles exact: whole words (unicode61), all must occur. */
export function wordMatch(terms: Term[]): string {
  return terms.map((t) => ftsString(t.text)).join(" ");
}

/** search_articles default: substrings (trigram), all must occur. */
export function trigramMatch(terms: Term[]): string {
  return terms.map((t) => ftsString(t.text)).join(" ");
}

/** Word beginnings in the body column of the word index (short words; no trigram index). */
export function prefixMatch(terms: Term[]): string {
  return `body : (${terms.map((t) => `${ftsString(t.text)}*`).join(" ")})`;
}

export const isShortTerm = (t: Term): boolean => codePoints(t.text) < MIN_TRIGRAM_CODEPOINTS;

export interface SnippetPart {
  text: string;
  match: boolean;
}

/** Turns marker-delimited highlight text into parts the UI can render without HTML. */
export function snippetParts(marked: string | null): SnippetPart[] {
  if (!marked) return [];
  const parts: SnippetPart[] = [];
  let match = false;
  let buf = "";
  const flush = () => {
    if (buf) parts.push({ text: buf, match });
    buf = "";
  };
  for (const ch of marked) {
    if (ch === HL_OPEN) {
      flush();
      match = true;
    } else if (ch === HL_CLOSE) {
      flush();
      match = false;
    } else {
      buf += ch;
    }
  }
  flush();
  return parts;
}

function termsRegex(terms: Term[]): RegExp | null {
  const words = [...new Set(terms.map((t) => t.text))].sort((a, b) => b.length - a.length);
  if (words.length === 0) return null;
  const escaped = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(escaped.join("|"), "giu");
}

function markTerms(text: string, terms: Term[]): string {
  const re = termsRegex(terms);
  return re ? text.replace(re, (m) => `${HL_OPEN}${m}${HL_CLOSE}`) : text;
}

/** Also highlights words the FTS snippet did not mark (short words checked with instr()). */
export function markParts(parts: SnippetPart[], terms: Term[]): SnippetPart[] {
  const re = termsRegex(terms);
  if (!re) return parts;
  return parts.flatMap((part) => (part.match ? [part] : snippetParts(markTerms(part.text, terms))));
}

/** Page holding a character offset, from the article's page map ([[page, offset], …]). */
export function pageForOffset(pageStarts: string | null, offset: number, fallback: number | null): number | null {
  if (!pageStarts || offset < 0) return fallback;
  try {
    const starts = JSON.parse(pageStarts) as unknown;
    if (!Array.isArray(starts)) return fallback;
    let page = fallback;
    for (const entry of starts) {
      if (!Array.isArray(entry) || typeof entry[0] !== "number" || typeof entry[1] !== "number") continue;
      if (entry[1] <= offset) page = entry[0];
      else break;
    }
    return page;
  } catch {
    return fallback;
  }
}

/**
 * Character offset (0-based) of the first highlighted match in the body.
 * snippetPos is where the plain snippet text starts in the body (instr,
 * 1-based); FTS5 prefixes an ellipsis when the snippet does not start the
 * text. Falls back to firstTermPos (instr of the first word), then -1.
 */
export function matchOffset(marked: string, snippetPos: number | null, firstTermPos: number | null): number {
  if (snippetPos && snippetPos > 0) {
    const open = marked.indexOf(HL_OPEN);
    if (open < 0) return snippetPos - 1;
    let before = marked.slice(0, open);
    if (snippetPos > 1 && before.startsWith(ELLIPSIS)) before = before.slice(ELLIPSIS.length);
    return snippetPos - 1 + codePoints(before);
  }
  return firstTermPos && firstTermPos > 0 ? firstTermPos - 1 : -1;
}

export interface EditionRef {
  id: string;
  year: number;
  month: number | null;
  slug: string;
  title: string;
}

/** Who wrote a piece: the catalogue's named authors by name; a child or a hidden person never named. */
export type Credit = { kind: "serial"; authors: string[] } | { kind: "individual" } | null;

export interface SearchHit {
  kind: CatalogKind | "article";
  edition: EditionRef;
  /** readable: the article view shows the piece as text (GET /api/article/:id). */
  article: { id: string; title: string; readable: boolean } | null;
  /** Page to open in the reader (1-based), when known. */
  page: number | null;
  /** First and last page of the article (full-text hits). */
  pages?: [number | null, number | null];
  /** Catalogue entry text (catalogue hits). */
  text?: string;
  series?: string | null;
  seriesNumber?: number | null;
  /** Credit of the article (null: no byline found, or no article). */
  credit: Credit;
  snippet: SnippetPart[];
}

type Row = Record<string, unknown>;

const str = (v: unknown): string => (typeof v === "string" ? v : v == null ? "" : String(v));
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Reads articles.credit / credit_names; a list that cannot be read is never shown. */
export function creditOf(row: Row): Credit {
  if (row.credit === "serial") {
    try {
      const names = JSON.parse(str(row.credit_names)) as unknown;
      if (Array.isArray(names)) {
        const authors = names.filter((n): n is string => typeof n === "string" && n.trim() !== "");
        if (authors.length) return { kind: "serial", authors };
      }
    } catch {
      /* fall through */
    }
    return { kind: "individual" };
  }
  return row.credit === "individual" ? { kind: "individual" } : null;
}

function articleRef(row: Row): { id: string; title: string; readable: boolean } {
  return { id: str(row.article_id), title: str(row.article_title), readable: row.readable === 1 };
}

function edition(row: Row): EditionRef {
  return {
    id: str(row.edition_id),
    year: num(row.year) ?? 0,
    month: num(row.month),
    slug: str(row.slug),
    title: str(row.edition_title),
  };
}

/**
 * Scope as a rowid range, which FTS5 applies inside the index, plus the
 * plain year filter, which then only checks rows that are joined anyway.
 * The CASTs matter: D1 binds JavaScript numbers as REAL, and FTS5 ignores
 * a rowid bound that is not an INTEGER (it then reads every match and lets
 * SQLite filter them; measured: 60 rows read instead of 0).
 */
function scopeFilter(params: SearchParams, rowid: string, sql: string[], binds: unknown[]): void {
  rowidRange(params, rowid, sql, binds);
  yearFilter(params, sql, binds);
}

function rowidRange(params: SearchParams, rowid: string, sql: string[], binds: unknown[]): void {
  if (params.yearFrom === null || params.yearTo === null) return;
  sql.push(`AND ${rowid} >= CAST(? AS INTEGER) AND ${rowid} <= CAST(? AS INTEGER)`);
  binds.push(params.yearFrom * YEAR_ID_STRIDE, (params.yearTo + 1) * YEAR_ID_STRIDE - 1);
}

function yearFilter(params: SearchParams, sql: string[], binds: unknown[]): void {
  if (params.yearFrom === null || params.yearTo === null) return;
  sql.push("AND e.year >= ? AND e.year <= ?");
  binds.push(params.yearFrom, params.yearTo);
}

interface QueryOutcome {
  rows: Row[];
  rowsRead: number;
}

async function run(db: D1Database, sql: string, binds: unknown[]): Promise<QueryOutcome> {
  const result = await db.prepare(sql).bind(...binds).all<Row>();
  return { rows: result.results ?? [], rowsRead: num(result.meta?.rows_read) ?? 0 };
}

function window(params: SearchParams, sql: string[], binds: unknown[]): void {
  sql.push("LIMIT ? OFFSET ?");
  binds.push(params.limit + 1, (params.page - 1) * params.limit);
}

export async function searchCatalog(db: D1Database, params: SearchParams): Promise<QueryOutcome & { hits: SearchHit[] }> {
  // catalog_fts ranks exactly like Python; catalog_kind_fts filters by kind inside the index.
  const table = params.kind ? "catalog_kind_fts" : "catalog_fts";
  const binds: unknown[] = [HL_OPEN, HL_CLOSE, catalogMatch(params.terms, params.exact, params.kind)];
  const sql = [
    `SELECT c.entry_id, c.kind, c.text, c.page, c.series_number,
            highlight(${table}, 0, ?, ?) AS marked,
            e.id AS edition_id, e.title AS edition_title, e.year, e.month, e.slug,
            a.article_id, a.title AS article_title, a.credit, a.credit_names, a.readable
       FROM ${table}
      CROSS JOIN catalog c ON c.id = ${table}.rowid
      CROSS JOIN editions e ON e.id = c.edition_id
       LEFT JOIN articles a ON a.id = c.article_ref
      WHERE ${table} MATCH ?`,
  ];
  scopeFilter(params, `${table}.rowid`, sql, binds);
  sql.push("ORDER BY rank");
  window(params, sql, binds);
  const outcome = await run(db, sql.join("\n"), binds);
  const hits = outcome.rows.map(
    (row): SearchHit => ({
      kind: str(row.kind) as CatalogKind,
      edition: edition(row),
      article: row.article_id ? articleRef(row) : null,
      page: num(row.page),
      text: str(row.text),
      seriesNumber: num(row.series_number),
      credit: row.article_id ? creditOf(row) : null,
      snippet: snippetParts(str(row.marked)),
    }),
  );
  return { ...outcome, hits };
}

/** Lower-cases ASCII only, like SQLite's lower() without ICU. */
const asciiLower = (s: string): string => s.replace(/[A-Z]/g, (c) => c.toLowerCase());

function articleHit(row: Row, marked: string, offset: number, extraMarks: Term[] = []): SearchHit {
  const startPage = num(row.start_page);
  const parts = snippetParts(marked);
  return {
    kind: "article",
    edition: edition(row),
    article: articleRef(row),
    page: pageForOffset(row.page_starts == null ? null : str(row.page_starts), offset, startPage),
    pages: [startPage, num(row.end_page)],
    series: row.series == null ? null : str(row.series),
    credit: creditOf(row),
    snippet: extraMarks.length ? markParts(parts, extraMarks) : parts,
  };
}

const ARTICLE_COLUMNS = `a.article_id, a.title AS article_title, a.series, a.start_page, a.end_page, a.page_starts,
            a.credit, a.credit_names, a.readable,
            instr(lower(a.body), ?) AS pos,
            e.id AS edition_id, e.title AS edition_title, e.year, e.month, e.slug`;

/** How to run one full-text search over an FTS5 table. */
export interface FulltextPlan {
  table: "articles_fts" | "articles_body_fts";
  /** Body column of the table, for snippets: articles_fts(title, series, body), articles_body_fts(body). */
  column: number;
  /** Snippet size in tokens (trigram tokens are characters). */
  tokens: number;
  match: string;
  /** Words that must also occur in the body (substring), checked with instr(). */
  alsoContains: Term[];
  /** How many of the best matches are checked for alsoContains (0: none). */
  candidates: number;
}

type Plan = FulltextPlan & { notice: string | null };

/** Every word as a word beginning, in the word index. */
function prefixPlan(params: SearchParams, notice: string): Plan {
  return { table: "articles_fts", column: 2, tokens: 20, alsoContains: [], candidates: 0, match: prefixMatch(params.terms), notice };
}

/**
 * exact → whole words; otherwise substrings with the trigram index, short
 * words next to longer ones checked with instr() (searchShortTerms); only
 * short words, or no trigram index → word beginnings in the word index
 * (with the notice to show).
 */
export function planFulltext(params: SearchParams, trigram = true): Plan {
  if (params.exact) {
    return { table: "articles_fts", column: 2, tokens: 20, alsoContains: [], candidates: 0, match: wordMatch(params.terms), notice: null };
  }
  const long = params.terms.filter((t) => !isShortTerm(t));
  const short = params.terms.filter(isShortTerm);
  if (long.length === 0) return prefixPlan(params, "short_terms");
  if (!trigram) return prefixPlan(params, "substring_unavailable");
  const match = trigramMatch(long);
  const candidates = short.length ? shortTermCandidates(params) : 0;
  return { table: "articles_body_fts", column: 0, tokens: 64, match, alsoContains: short, candidates, notice: null };
}

function articleHits(rows: Row[], plan: FulltextPlan): SearchHit[] {
  return rows.map((row) => {
    const marked = str(row.marked);
    return articleHit(row, marked, matchOffset(marked, num(row.spos), num(row.pos)), plan.alsoContains);
  });
}

/**
 * Short words next to longer ones. First the matches of the longer words
 * in the scope's rowid range are counted, up to plan.candidates + 1. When
 * there are at most plan.candidates, every one is checked for the short
 * words in the article text, and only the rows of the page asked for are
 * then looked up again in the index for their snippet (rowid = hit.id): the
 * list is complete, and the rows read stay below 3 × candidates + 3 per
 * result however rare the short word is (D1 bills rows read). When there
 * are more, checking all would read rows without bound and checking only
 * the best few would leave out most results (the best-ranked matches are
 * short texts), so `wordBeginnings` asks the caller to answer from the word
 * index instead.
 */
async function searchShortTerms(
  db: D1Database,
  params: SearchParams,
  plan: FulltextPlan,
): Promise<QueryOutcome & { hits: SearchHit[]; wordBeginnings: boolean }> {
  const fts = "articles_body_fts";
  const countBinds: unknown[] = [plan.match];
  const count = [`SELECT count(*) AS n FROM (SELECT 1 FROM ${fts} WHERE ${fts} MATCH ?`];
  rowidRange(params, "rowid", count, countBinds);
  count.push("LIMIT ?)");
  countBinds.push(plan.candidates + 1);
  const counted = await run(db, count.join("\n"), countBinds);
  const matches = num(counted.rows[0]?.n) ?? 0;
  if (matches === 0 || matches > plan.candidates) {
    return { rows: [], rowsRead: counted.rowsRead, hits: [], wordBeginnings: matches > 0 };
  }
  const binds: unknown[] = [plan.match];
  const sql = [`WITH top AS (SELECT rowid AS id, rank AS r FROM ${fts} WHERE ${fts} MATCH ?`];
  rowidRange(params, "rowid", sql, binds);
  sql.push(
    `ORDER BY rank LIMIT ?),
     hit AS (SELECT top.id, top.r FROM top CROSS JOIN articles f ON f.id = top.id WHERE 1`,
  );
  binds.push(plan.candidates);
  for (const term of plan.alsoContains) {
    sql.push("AND instr(lower(f.body), ?) > 0");
    binds.push(asciiLower(term.text));
  }
  sql.push(
    `ORDER BY top.r LIMIT ? OFFSET ?)
     SELECT snippet(${fts}, 0, ?, ?, ?, ${plan.tokens}) AS marked,
            instr(a.body, snippet(${fts}, 0, '', '', '', ${plan.tokens})) AS spos,
            ${ARTICLE_COLUMNS}
       FROM hit
      CROSS JOIN ${fts} ON ${fts}.rowid = hit.id
      CROSS JOIN articles a ON a.id = hit.id
      CROSS JOIN editions e ON e.id = a.edition_id
      WHERE ${fts} MATCH ?`,
  );
  binds.push(params.limit + 1, (params.page - 1) * params.limit);
  binds.push(HL_OPEN, HL_CLOSE, ELLIPSIS, asciiLower(params.terms[0].text), plan.match);
  yearFilter(params, sql, binds);
  sql.push("ORDER BY hit.r");
  const outcome = await run(db, sql.join("\n"), binds);
  return {
    rows: outcome.rows,
    rowsRead: counted.rowsRead + outcome.rowsRead,
    hits: articleHits(outcome.rows, plan),
    wordBeginnings: false,
  };
}

export async function searchFulltextFts(
  db: D1Database,
  params: SearchParams,
  plan: FulltextPlan = planFulltext(params),
): Promise<QueryOutcome & { hits: SearchHit[]; wordBeginnings: boolean }> {
  if (plan.alsoContains.length && plan.table === "articles_body_fts") return searchShortTerms(db, params, plan);
  const { table, column, tokens } = plan;
  const binds: unknown[] = [HL_OPEN, HL_CLOSE, ELLIPSIS, asciiLower(params.terms[0].text), plan.match];
  const sql = [
    `SELECT snippet(${table}, ${column}, ?, ?, ?, ${tokens}) AS marked,
            instr(a.body, snippet(${table}, ${column}, '', '', '', ${tokens})) AS spos,
            ${ARTICLE_COLUMNS}
       FROM ${table}
      CROSS JOIN articles a ON a.id = ${table}.rowid
      CROSS JOIN editions e ON e.id = a.edition_id
      WHERE ${table} MATCH ?`,
  ];
  scopeFilter(params, `${table}.rowid`, sql, binds);
  sql.push("ORDER BY rank");
  window(params, sql, binds);
  const outcome = await run(db, sql.join("\n"), binds);
  return { ...outcome, hits: articleHits(outcome.rows, plan), wordBeginnings: false };
}

/**
 * Per isolate: until this time, substring searches use the fallback because
 * the trigram table was missing. Expires, so an isolate that saw the table
 * missing (for example during a re-import, which drops and rebuilds it)
 * goes back to the trigram index once it is there again.
 */
let trigramRetryAt = 0;
let clock: () => number = () => Date.now();

/** For tests. */
export function resetEngineState(): void {
  trigramRetryAt = 0;
  clock = () => Date.now();
}

/** For tests: replaces the clock used for TRIGRAM_RETRY_MS. */
export function setEngineClock(now: () => number): void {
  clock = now;
}

const trigramKnownMissing = (): boolean => clock() < trigramRetryAt;

function isMissingTrigram(err: unknown): boolean {
  const message = String(err instanceof Error ? err.message : err);
  return /no such table: (main\.)?articles_body_fts|no such tokenizer/i.test(message);
}

export type Engine = "fts5" | "fts5-trigram";

type SearchOutcome = QueryOutcome & { hits: SearchHit[]; engine: Engine; notices: string[] };

async function runPlan(db: D1Database, params: SearchParams, plan: Plan): Promise<SearchOutcome> {
  const engine: Engine = plan.table === "articles_body_fts" ? "fts5-trigram" : "fts5";
  const { wordBeginnings, ...outcome } = await searchFulltextFts(db, params, plan);
  if (wordBeginnings) {
    // Too many matches of the longer words to check for the short ones.
    const words = await runPlan(db, params, prefixPlan(params, "short_terms"));
    return { ...words, rowsRead: outcome.rowsRead + words.rowsRead };
  }
  return { ...outcome, engine, notices: plan.notice ? [plan.notice] : [] };
}

async function runSearch(db: D1Database, params: SearchParams): Promise<SearchOutcome> {
  if (params.mode === "catalog") return { ...(await searchCatalog(db, params)), engine: "fts5", notices: [] };
  const plan = planFulltext(params, !trigramKnownMissing());
  if (plan.table !== "articles_body_fts") return runPlan(db, params, plan);
  try {
    return await runPlan(db, params, plan);
  } catch (err) {
    if (!isMissingTrigram(err)) throw err;
    trigramRetryAt = clock() + TRIGRAM_RETRY_MS;
    console.warn(`search: trigram index missing; word-index fallback for ${TRIGRAM_RETRY_MS / 1000} s`);
    return runPlan(db, params, planFulltext(params, false));
  }
}

function canonicalKey(request: Request, params: SearchParams, cfg: Config): Request {
  const key = new URL("/api/search", request.url);
  key.searchParams.set("v", cfg.dataVersion);
  key.searchParams.set("mode", params.mode);
  key.searchParams.set("q", params.q);
  key.searchParams.set("scope", params.scope);
  key.searchParams.set("kind", params.kind ?? "");
  key.searchParams.set("exact", params.exact ? "1" : "0");
  key.searchParams.set("limit", String(params.limit));
  key.searchParams.set("page", String(params.page));
  return new Request(key.toString(), { method: "GET" });
}

export async function handleSearch(
  request: Request,
  env: Env,
  cfg: Config,
  ctx: ExecutionContext,
): Promise<Response> {
  if (request.method !== "GET") return methodNotAllowed("GET");

  const parsed = parseSearchParams(new URL(request.url));
  if (!parsed.ok) return jsonError(400, parsed.error, parsed.detail);
  const params = parsed.params;

  if (!(await withinLimit(env.RL_SEARCH, `search:${clientKey(request)}`, searchCost(params)))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  const useCache = cfg.searchCacheSeconds > 0 && !cfg.debugMetrics && typeof caches !== "undefined";
  const cacheKey = canonicalKey(request, params, cfg);
  if (useCache) {
    const cached = await caches.default.match(cacheKey);
    if (cached) return cached;
  }
  // Only a search that reads D1 spends the shared budget.
  if (!(await withinLimit(env.RL_SEARCH_ALL, SEARCH_ALL_KEY, searchCost(params)))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  let outcome: SearchOutcome;
  try {
    outcome = await runSearch(env.DB, params);
  } catch (err) {
    // Never the message: D1 errors can echo the query text.
    console.error(`search failed: ${errorClass(err)}`);
    return jsonError(503, "search_unavailable", "Search is unavailable right now. Please try again later.");
  }

  const hasMore = outcome.hits.length > params.limit && params.page * params.limit < LIMITS.maxWindow;
  const body: Record<string, unknown> = {
    query: {
      q: params.q,
      mode: params.mode,
      scope: params.scope,
      kind: params.kind,
      exact: params.exact,
    },
    page: params.page,
    limit: params.limit,
    hasMore,
    engine: outcome.engine,
    notices: outcome.notices,
    results: outcome.hits.slice(0, params.limit),
  };
  if (cfg.debugMetrics) body.debug = { rowsRead: outcome.rowsRead };

  // A fallback answer is not cached: the trigram index may be back soon.
  const cacheable = cfg.searchCacheSeconds > 0 && !outcome.notices.includes("substring_unavailable");
  const response = json(body, 200, {
    "Cache-Control": cacheable ? `public, max-age=${cfg.searchCacheSeconds}` : "no-store",
  });
  if (useCache && cacheable) ctx.waitUntil(caches.default.put(cacheKey, response.clone()));
  return response;
}
