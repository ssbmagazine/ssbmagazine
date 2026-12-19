import { env } from "cloudflare:workers";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import wranglerText from "../wrangler.jsonc?raw";
import {
  LIMITS,
  MAX_SEARCH_COST,
  ROWS_PER_UNIT,
  SEARCH_ALL_KEY,
  SHORT_TERM_CANDIDATES,
  TRIGRAM_RETRY_MS,
  resetEngineState,
  setEngineClock,
  type SearchHit,
} from "../src/search.ts";
import { FIXTURE, call, callWith, freshIp, sameOrigin, seedBulk, seedDatabase } from "./helpers.ts";

interface SearchBody {
  query: { q: string; mode: string; scope: string; kind: string | null; exact: boolean };
  page: number;
  limit: number;
  hasMore: boolean;
  engine: string;
  notices: string[];
  results: SearchHit[];
  debug?: { rowsRead: number };
}

function url(params: Record<string, string>): string {
  return `/api/search?${new URLSearchParams(params)}`;
}

async function search(params: Record<string, string>): Promise<SearchBody> {
  const res = await call(url(params), { headers: sameOrigin });
  expect(res.status, await res.clone().text()).toBe(200);
  return res.json();
}

const ids = (body: SearchBody) => body.results.map((h) => `${h.edition.id}/${h.kind}/${h.text ?? h.article?.id}`);
const highlighted = (hit: SearchHit) => hit.snippet.filter((p) => p.match).map((p) => p.text);

beforeAll(async () => {
  await seedDatabase();
});

afterEach(() => {
  resetEngineState();
});

describe("catalogue (P1)", () => {
  it("prefix-matches a single word and highlights it", async () => {
    const body = await search({ q: "స్వా" });
    expect(body.engine).toBe("fts5");
    expect(ids(body).sort()).toEqual(["2002-01/series/స్వామి కథ", "2013-05/series/స్వామి సందేశం"]);
    const hit = body.results.find((h) => h.edition.id === "2013-05")!;
    expect(hit).toMatchObject({
      kind: "series",
      edition: { id: "2013-05", year: 2013, month: 5, slug: "05", title: "SSBM May 2013" },
      article: { id: "03_dharmam", title: "ధర్మం" },
      page: 7,
      seriesNumber: 12,
    });
    expect(highlighted(hit)).toEqual(["స్వామి"]);
  });

  it("requires every word for multi-word queries, and a phrase for exact", async () => {
    expect(ids(await search({ q: "స్వామి కథ" }))).toEqual(["2002-01/series/స్వామి కథ"]);
    expect(ids(await search({ q: "కథ స్వామి", exact: "1" }))).toEqual([]);
    expect(ids(await search({ q: "స్వామి కథ", exact: "1" }))).toEqual(["2002-01/series/స్వామి కథ"]);
    // exact: no prefix expansion
    expect(ids(await search({ q: "స్వా", exact: "1" }))).toEqual([]);
  });

  it("filters by kind", async () => {
    expect(ids(await search({ q: "ప్రేమ", kind: "heading" }))).toEqual(["2002-01/heading/ప్రేమ కథ"]);
    expect(ids(await search({ q: "ప్రేమ", kind: "series" }))).toEqual([]);
  });

  it("filters by scope (decade, year)", async () => {
    expect(ids(await search({ q: "స్వామి", scope: "2000s" }))).toEqual(["2002-01/series/స్వామి కథ"]);
    expect(ids(await search({ q: "స్వామి", scope: "2013" }))).toEqual(["2013-05/series/స్వామి సందేశం"]);
    expect(ids(await search({ q: "స్వామి", scope: "2025" }))).toEqual([]);
  });

  it("finds special editions (no month)", async () => {
    const body = await search({ q: "శాంతి" });
    expect(body.results[0].edition).toEqual({
      id: "2020-special-gurutarangini",
      year: 2020,
      month: null,
      slug: "special-gurutarangini",
      title: "Special 2020",
    });
  });

  it("paginates with hasMore", async () => {
    const first = await search({ q: "స్వామి", limit: "1" });
    expect(first.results).toHaveLength(1);
    expect(first.hasMore).toBe(true);
    const second = await search({ q: "స్వామి", limit: "1", page: "2" });
    expect(second.results).toHaveLength(1);
    expect(second.hasMore).toBe(false);
    expect(ids(second)).not.toEqual(ids(first));
  });

  it("never returns author lists", async () => {
    const body = await search({ q: "ప్రేమ" });
    for (const hit of body.results) expect(hit).not.toHaveProperty("authors");
  });
});

describe("article ids for the article view", () => {
  it("carries the public article id and whether the article view shows it as text", async () => {
    const full = (await search({ q: "ప్రేమించ", mode: "fulltext" })).results[0];
    expect(full.article).toEqual({ id: "01_prema", title: "ప్రేమ కథ", readable: true });
    const cat = (await search({ q: "స్వా" })).results.find((h) => h.edition.id === "2013-05")!;
    expect(cat.article).toEqual({ id: "03_dharmam", title: "ధర్మం", readable: false });
  });
});

describe("full text (P2)", () => {
  it("substring-matches with the trigram index and maps the hit to its page", async () => {
    const body = await search({ q: "ప్రేమించ", mode: "fulltext" });
    expect(body.engine).toBe("fts5-trigram");
    expect(body.results).toHaveLength(1);
    const hit = body.results[0];
    expect(hit).toMatchObject({
      kind: "article",
      edition: { id: "2002-01" },
      article: { id: "01_prema", title: "ప్రేమ కథ" },
      pages: [3, 4],
      page: 4, // the word sits after the page-4 offset
    });
    expect(highlighted(hit).join("")).toContain("ప్రేమించ");
  });

  it("finds the same hits when a phone keyboard adds an invisible joiner", async () => {
    const plain = ids(await search({ q: "ప్రేమించ", mode: "fulltext" }));
    expect(plain).toHaveLength(1);
    expect(ids(await search({ q: "ప్రేమించ\u200C", mode: "fulltext" }))).toEqual(plain);
    expect(ids(await search({ q: "ప్రేమించ\u200D", mode: "fulltext" }))).toEqual(plain);
  });

  it("puts a hit on the first page when the word opens the article", async () => {
    const hit = (await search({ q: "చిన్న", mode: "fulltext" })).results[0];
    expect(hit.page).toBe(3);
  });

  it("exact mode matches whole words only", async () => {
    const sub = await search({ q: "ప్రేమ", mode: "fulltext" });
    const exact = await search({ q: "ప్రేమ", mode: "fulltext", exact: "1" });
    expect(sub.results.map((h) => h.article?.id).sort()).toEqual(["01_prema", "04_shanti"]);
    expect(exact.engine).toBe("fts5");
    expect(exact.results.map((h) => h.article?.id).sort()).toEqual(["01_prema", "04_shanti"]);
    const whole = await search({ q: "ప్రేమించ", mode: "fulltext", exact: "1" });
    expect(whole.results).toEqual([]);
  });

  it("ranks by bm25 like the Python search (more occurrences in a shorter body first)", async () => {
    const body = await search({ q: "ప్రేమ", mode: "fulltext" });
    expect(body.results.map((h) => h.article?.id)).toEqual(["04_shanti", "01_prema"]);
  });

  it("matches Latin text case-insensitively and still finds the page", async () => {
    const body = await search({ q: "SAI", mode: "fulltext" });
    expect(body.results.map((h) => h.article?.id)).toEqual(["02_satyam"]);
    expect(body.results[0].page).toBe(5);
  });

  it("answers a query of only short words from the word index, as word beginnings", async () => {
    // Too short for the trigram index (Python finds nothing here).
    const body = await search({ q: "కథ", mode: "fulltext" });
    expect(body.engine).toBe("fts5");
    expect(body.notices).toEqual(["short_terms"]);
    expect(body.results.map((h) => h.article?.id)).toEqual(["01_prema"]);
    expect(highlighted(body.results[0])).toEqual(["కథ"]);
    expect(body.results[0].page).toBe(3);
  });

  it("checks short words next to longer ones as plain substrings", async () => {
    const both = await search({ q: "కథ ప్రేమించ", mode: "fulltext" });
    expect(both.engine).toBe("fts5-trigram");
    expect(both.notices).toEqual([]);
    expect(both.results.map((h) => h.article?.id)).toEqual(["01_prema"]);
    expect(highlighted(both.results[0]).join("")).toContain("ప్రేమించ");
    // The short word must still occur: "రం" is in 04_shanti only, "ప్రేమ" in both.
    const narrowed = await search({ q: "ప్రేమ రం", mode: "fulltext" });
    expect(narrowed.results.map((h) => h.article?.id)).toEqual(["04_shanti"]);
    expect(highlighted(narrowed.results[0])).toContain("రం");
  });

  it("opens the page of the highlighted passage, not of the first word's first use", async () => {
    // "ప్రేమ" first occurs on page 3, but the passage with both words is on page 4.
    const body = await search({ q: "ప్రేమ శాంతి", mode: "fulltext" });
    const hit = body.results.find((h) => h.article?.id === "01_prema")!;
    expect(highlighted(hit)).toContain("శాంతి");
    expect(hit.page).toBe(4);
    const exact = await search({ q: "అందరినీ", mode: "fulltext", exact: "1" });
    expect(exact.results[0].page).toBe(4);
  });

  it("applies the scope", async () => {
    const body = await search({ q: "స్వామి", mode: "fulltext", scope: "2010s" });
    expect(body.results.map((h) => h.edition.id)).toEqual(["2013-05"]);
  });

  it("returns opaque article ids and edition data only", async () => {
    const body = await search({ q: "ధర్మం", mode: "fulltext" });
    expect(Object.keys(body.results[0]).sort()).toEqual(["article", "credit", "edition", "kind", "page", "pages", "series", "snippet"]);
  });

  it("names serial authors only; other bylined pieces are individual contributions", async () => {
    const credit = async (q: string) => (await search({ q, mode: "fulltext" })).results[0].credit;
    expect(await credit("ప్రేమించ")).toEqual({ kind: "serial", authors: ["రచయిత ఒకరు"] });
    expect(await credit("సత్యమే")).toEqual({ kind: "individual" });
    expect(await credit("విందాం")).toBeNull();
    const heading = (await search({ q: "సత్యం", kind: "heading" })).results[0];
    expect(heading.credit).toEqual({ kind: "individual" });
  });

  it("falls back to word beginnings in the word index when the trigram table is missing", async () => {
    await env.DB.prepare("DROP TABLE articles_body_fts").run();
    try {
      const body = await search({ q: "ప్రేమించ", mode: "fulltext" });
      expect(body.engine).toBe("fts5");
      expect(body.notices).toEqual(["substring_unavailable"]);
      expect(body.results.map((h) => h.article?.id)).toEqual(["01_prema"]);
      expect(body.results[0].page).toBe(4);
      expect(highlighted(body.results[0])).toEqual(["ప్రేమించండి"]);
      // Only word beginnings: the middle of "మంత్రం" is not found without the trigram index.
      expect((await search({ q: "త్రం", mode: "fulltext" })).results).toEqual([]);
    } finally {
      resetEngineState();
      await seedDatabase();
    }
    expect((await search({ q: "త్రం", mode: "fulltext" })).results.map((h) => h.article?.id)).toEqual(["04_shanti"]);
  });
});

describe("trigram fallback recovers", () => {
  it("looks for the trigram index again after TRIGRAM_RETRY_MS (e.g. after a re-import)", async () => {
    let now = 1_000_000;
    setEngineClock(() => now);
    const engine = async () => {
      const res = await callWith({}, url({ q: "ప్రేమించ", mode: "fulltext" }), { headers: sameOrigin });
      expect(res.status).toBe(200);
      return ((await res.json()) as SearchBody).engine;
    };
    try {
      await env.DB.prepare("DROP TABLE articles_body_fts").run();
      expect(await engine()).toBe("fts5"); // word-index fallback
      await seedDatabase(); // the import finishes: the table is back
      now += 1_000;
      expect(await engine()).toBe("fts5"); // still within the retry period
      now += TRIGRAM_RETRY_MS;
      expect(await engine()).toBe("fts5-trigram");
      expect(await engine()).toBe("fts5-trigram");
    } finally {
      resetEngineState();
      await seedDatabase();
    }
  });
});

describe("D1 cost of scopes and deep pages", () => {
  const WORD = "ఆనందం";
  const N = 60;
  beforeAll(async () => {
    await seedBulk(WORD, N);
  });
  afterAll(async () => {
    await seedDatabase();
  });

  it("applies a year scope inside the index: a scope without matches reads almost nothing", async () => {
    const all = await search({ q: WORD, mode: "fulltext", limit: "50" });
    expect(all.results).toHaveLength(50);
    expect(all.hasMore).toBe(true);
    for (const exact of ["0", "1"]) {
      const empty = await search({ q: WORD, mode: "fulltext", scope: "2013", exact });
      expect(empty.results).toEqual([]);
      // Before year-major ids this joined every one of the 60 matches (3 rows each).
      expect(empty.debug!.rowsRead).toBeLessThan(20);
      const year = await search({ q: WORD, mode: "fulltext", scope: "2002", exact, limit: "5" });
      expect(year.results).toHaveLength(5);
      expect(year.results.every((h) => h.edition.year === 2002)).toBe(true);
    }
    const decade = await search({ q: WORD, mode: "fulltext", scope: "2010s" });
    expect(decade.results).toEqual([]);
    expect(decade.debug!.rowsRead).toBeLessThan(20);
  });

  it("filters the catalogue kind inside the index", async () => {
    // 60 headings contain the word; none is a series.
    const none = await search({ q: WORD, kind: "series" });
    expect(none.results).toEqual([]);
    expect(none.debug!.rowsRead).toBeLessThan(20);
    const some = await search({ q: WORD, kind: "heading", limit: "5" });
    expect(some.results).toHaveLength(5);
    expect(some.results.every((h) => h.kind === "heading")).toBe(true);
    expect(some.debug!.rowsRead).toBeLessThan(40);
    const empty = await search({ q: WORD, scope: "2010s" });
    expect(empty.results).toEqual([]);
    expect(empty.debug!.rowsRead).toBeLessThan(20);
  });

  it("caps how deep results can be paged", async () => {
    expect((await call(url({ q: WORD, mode: "fulltext", limit: "50", page: "5" }), { headers: sameOrigin })).status).toBe(400);
    const last = await search({ q: WORD, mode: "fulltext", limit: "20", page: "3" });
    expect(last.results).toHaveLength(N - 40);
    expect(last.hasMore).toBe(false);
  });

  it("charges deep pages more rate-limit units (test limit: 3 per minute)", async () => {
    const ip = freshIp();
    // Page 4 of 50 reads up to result 200: 10 units. The binding still allows
    // the call that crosses the limit, then refuses the next one.
    expect((await call(url({ q: WORD, mode: "fulltext", limit: "50", page: "4" }), { ip, headers: sameOrigin })).status).toBe(200);
    expect((await call(url({ q: WORD, mode: "fulltext" }), { ip, headers: sameOrigin })).status).toBe(429);
    const other = freshIp();
    for (let i = 0; i < 3; i++) {
      expect((await call(url({ q: WORD, mode: "fulltext" }), { ip: other, headers: sameOrigin })).status).toBe(200);
    }
  });
});

describe("D1 cost of short words next to longer ones", () => {
  // WORD is in N articles, RARE in 40 of them (fewer than the 75 candidates
  // checked). Every bulk article also contains "ఒక" (in ఒకటి) and none "zq".
  // Before the candidate bound, a rare short word made the query read every
  // match of the long word (2 rows each).
  const WORD = "ఉత్సాహం";
  const RARE = "ఝంఝా";
  const N = 300;
  beforeAll(async () => {
    await seedDatabase();
    await seedBulk(WORD, N, { extraEvery: [RARE, 300 / 40] });
  });
  afterAll(async () => {
    await seedDatabase();
  });

  it("checks every match of a rare long word for the short word", async () => {
    const all = await search({ q: `${RARE} ఒక`, mode: "fulltext", limit: "50" });
    expect(all.engine).toBe("fts5-trigram");
    expect(all.notices).toEqual([]);
    expect(all.results).toHaveLength(40);
    expect(all.hasMore).toBe(false);
    expect(highlighted(all.results[0])).toEqual(expect.arrayContaining([RARE, "ఒక"]));
    // Counted (41), checked (40 index rows, 40 articles), the page looked up
    // again (3 rows a result): not 2 rows per match of every word.
    expect(all.debug!.rowsRead).toBeLessThanOrEqual(41 + 2 * 40 + 3 * 40 + 5);
    const none = await search({ q: `${RARE} zq`, mode: "fulltext" });
    expect(none.results).toEqual([]);
    expect(none.debug!.rowsRead).toBeLessThanOrEqual(41 + 2 * 40 + 5);
    const elsewhere = await search({ q: `${RARE} zq`, mode: "fulltext", scope: "2010s" });
    expect(elsewhere.debug!.rowsRead).toBeLessThan(5);
    const page2 = await search({ q: `${RARE} ఒక`, mode: "fulltext", page: "2" });
    expect(page2.results.map((h) => h.article?.id)).toEqual(all.results.slice(20).map((h) => h.article?.id));
  });

  it("answers as word beginnings when the long word matches too many articles", async () => {
    const none = await search({ q: `${WORD} zq`, mode: "fulltext" });
    expect(none.results).toEqual([]);
    expect(none.engine).toBe("fts5");
    expect(none.notices).toEqual(["short_terms"]);
    // The count stops at 76; the word index finds no "zq…" word.
    expect(none.debug!.rowsRead).toBeLessThanOrEqual(SHORT_TERM_CANDIDATES + 1 + 5);
    const first = await search({ q: `${WORD} ఒక`, mode: "fulltext" });
    expect(first.results).toHaveLength(20);
    expect(first.hasMore).toBe(true);
    expect(first.notices).toEqual(["short_terms"]);
    expect(first.debug!.rowsRead).toBeLessThanOrEqual(SHORT_TERM_CANDIDATES + 1 + 3 * 21 + 5);
    const deep = await search({ q: `${WORD} ఒక`, mode: "fulltext", limit: "50", page: "4" });
    expect(deep.results).toHaveLength(50);
    expect(deep.debug!.rowsRead).toBeLessThan(SHORT_TERM_CANDIDATES + 1 + 3 * 201 + 10);
    const seen = new Set([...first.results, ...deep.results].map((h) => h.article?.id));
    expect(seen.size).toBe(70);
  });

  it("charges the candidates on the rate limit (test limit: 3 units per minute)", async () => {
    const ip = freshIp();
    // 1 unit for the page plus 3 for 75 candidates: the binding lets the call
    // that crosses the limit through, then refuses the next one.
    expect((await call(url({ q: `${WORD} zq`, mode: "fulltext" }), { ip, headers: sameOrigin })).status).toBe(200);
    expect((await call(url({ q: WORD, mode: "fulltext" }), { ip, headers: sameOrigin })).status).toBe(429);
  });
});

describe("input validation and injection attempts", () => {
  it.each([
    ["q=", "missing_query"],
    ["q=a&mode=raw", "invalid_mode"],
    ["q=a&limit=1000", "invalid_limit"],
    ["q=a&limit=50&page=5", "page_too_deep"],
    ["q=a&scope=all;DROP", "invalid_scope"],
  ])("400 for %s", async (qs, error) => {
    const res = await call(`/api/search?${qs}`, { headers: sameOrigin });
    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toBe(error);
  });

  const attacks = [
    `" OR 1=1 --`,
    `'; DROP TABLE articles; --`,
    `NEAR(స్వామి ప్రేమ, 2)`,
    `title:స్వామి`,
    `body:* OR *`,
    `^స్వామి`,
    `స్వామి AND OR NOT`,
    `(((`,
    `")) UNION SELECT body FROM articles --`,
    `* * *`,
    `\u0000\u0001\u0002స్వామి\u0003`,
    `${"స్వామి ".repeat(8)}`,
    `%' OR '%'='`,
    `\\"\\'`,
    `{స్వామి}`,
    `- స్వామి`,
    `+స్వామి`,
  ];

  it.each(attacks)("survives %j in every mode", async (q) => {
    const modes: Record<string, string>[] = [
      { q },
      { q, exact: "1" },
      { q, mode: "fulltext" },
      { q, mode: "fulltext", exact: "1" },
      { q, kind: "author" },
    ];
    for (const params of modes) {
      const res = await call(url(params), { headers: sameOrigin });
      expect([200, 400]).toContain(res.status);
    }
  });

  it("leaves the database intact", async () => {
    const { results } = await env.DB.prepare("SELECT count(*) AS n FROM articles").all<{ n: number }>();
    expect(results[0].n).toBe(FIXTURE.articles.length);
  });

  it("treats operators as plain words", async () => {
    // "OR" would widen the query if it were syntax; as a word it matches nothing.
    const both = await search({ q: "స్వామి ధర్మం", mode: "fulltext", exact: "1" });
    expect(both.results.map((h) => h.article?.id).sort()).toEqual(["01_prema", "03_dharmam"]);
    expect((await search({ q: "స్వామి OR ధర్మం", mode: "fulltext", exact: "1" })).results).toEqual([]);
    expect((await search({ q: "title:ప్రేమ" })).results).toEqual([]);
  });
});

describe("rate limiting, caching and failures", () => {
  it("429s after the per-IP limit (test limit: 3 per minute)", async () => {
    const ip = freshIp();
    const statuses = [];
    for (let i = 0; i < 5; i++) statuses.push((await call(url({ q: "స్వామి" }), { ip, headers: sameOrigin })).status);
    expect(statuses.slice(0, 3)).toEqual([200, 200, 200]);
    expect(statuses.at(-1)).toBe(429);
  });

  it("429s when the shared budget of all readers is spent, without reading D1", async () => {
    const keys: string[] = [];
    const spent = { limit: async ({ key }: { key: string }) => (keys.push(key), { success: false }) };
    let prepares = 0;
    const counting = { prepare: () => (prepares++, env.DB.prepare("SELECT 1")) };
    const res = await callWith(
      { RL_SEARCH_ALL: spent, DB: counting, DATA_VERSION: `all-${Date.now()}` },
      url({ q: "స్వామి" }),
      { headers: sameOrigin },
    );
    expect(res.status).toBe(429);
    expect(keys).toEqual([SEARCH_ALL_KEY]);
    expect(prepares).toBe(0);
  });

  it("sizes the shared budget for the call that crosses the limit", async () => {
    // A limiter that behaves like the binding: it admits a call while the
    // counter is below the limit, even when delta takes it past the limit.
    const limitOf = (name: string): number => {
      const m = wranglerText.match(new RegExp(`"name": "${name}"[^}]*"limit": (\\d+)`));
      if (!m) throw new Error(`no ${name} in wrangler.jsonc`);
      return Number(m[1]);
    };
    const shared = limitOf("RL_SEARCH_ALL");
    let counter = shared - 1;
    const binding = {
      limit: async ({ delta = 1 }: { key: string; delta?: number }) => {
        if (counter >= shared) return { success: false };
        counter += delta;
        return { success: true };
      },
    };
    // The deepest page of a substring search with a short word costs the most.
    const deepest = url({ q: "స్వామి ఈ", mode: "fulltext", limit: "20", page: String(LIMITS.maxWindow / 20) });
    const res = await callWith({ RL_SEARCH_ALL: binding, DATA_VERSION: `deep-${Date.now()}` }, deepest, {
      headers: sameOrigin,
    });
    expect(res.status).toBe(200);
    expect(counter).toBe(shared - 1 + MAX_SEARCH_COST);
    expect(MAX_SEARCH_COST).toBe(13);
    // Documented worst case (README "Free plan limits budget", wrangler.jsonc):
    // all readers at one location stay under 4.5M of D1's 5M rows a day.
    expect((shared - 1 + MAX_SEARCH_COST) * ROWS_PER_UNIT * 1440).toBeLessThanOrEqual(4_500_000);
    expect((limitOf("RL_SEARCH") - 1 + MAX_SEARCH_COST) * ROWS_PER_UNIT * 1440).toBeLessThanOrEqual(2_700_000);
    // ... and the next search is refused without reading D1.
    expect((await callWith({ RL_SEARCH_ALL: binding }, url({ q: "ధర్మం" }), { headers: sameOrigin })).status).toBe(429);
  });

  it("does not spend the rate limit or D1 on invalid input", async () => {
    const ip = freshIp();
    for (let i = 0; i < 5; i++) {
      expect((await call("/api/search?q=", { ip, headers: sameOrigin })).status).toBe(400);
    }
    expect((await call(url({ q: "స్వామి" }), { ip, headers: sameOrigin })).status).toBe(200);
  });

  it("answers repeated queries from the edge cache", async () => {
    let prepares = 0;
    const counting = new Proxy(env.DB, {
      get(target, prop, receiver) {
        if (prop === "prepare") {
          return (sql: string) => {
            prepares++;
            return target.prepare(sql);
          };
        }
        const value = Reflect.get(target, prop, receiver);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
    const vars = { DB: counting, SEARCH_CACHE_SECONDS: "300", DEBUG_METRICS: "false", DATA_VERSION: `cache-${Date.now()}` };
    const path = url({ q: "ధర్మం", mode: "fulltext" });
    const first = await callWith(vars, path, { headers: sameOrigin });
    expect(first.status).toBe(200);
    expect(first.headers.get("Cache-Control")).toBe("public, max-age=300");
    const second = await callWith(vars, path, { headers: sameOrigin });
    expect(await second.json()).toEqual(await first.json());
    expect(prepares).toBe(1);
  });

  it("returns 503 (not 500) when D1 fails, e.g. over the daily free limit", async () => {
    const failing = { prepare: () => ({ bind: () => ({ all: () => Promise.reject(new Error("D1 limit exceeded")) }) }) };
    const res = await callWith({ DB: failing }, url({ q: "స్వామి" }), { headers: sameOrigin });
    expect(res.status).toBe(503);
    expect(((await res.json()) as { error: string }).error).toBe("search_unavailable");
  });

  it("reports D1 rows read when DEBUG_METRICS is on", async () => {
    const body = await search({ q: "స్వామి" });
    expect(body.debug?.rowsRead).toBeGreaterThan(0);
  });
});
