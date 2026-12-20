import { describe, expect, it } from "vitest";
import { parsePdfKey } from "../src/pdf.ts";
import { etagMatches, ifRangeAllows, parseRange } from "../src/range.ts";
import { clientKey, errorClass, ipPrefix } from "../src/http.ts";
import {
  catalogMatch,
  creditOf,
  ftsString,
  matchOffset,
  pageForOffset,
  parseScope,
  parseSearchParams,
  planFulltext,
  SHORT_TERM_CANDIDATES,
  searchCost,
  shortTermCandidates,
  prefixMatch,
  snippetParts,
  stripJoiners,
  tokenize,
  trigramMatch,
  wordMatch,
} from "../src/search.ts";
import { classifyRequestSource, parseOriginList, spaContentSecurityPolicy } from "../src/security.ts";
import { LOCAL_WORDS, localCandidates, phoneticKey } from "../src/suggest.ts";

describe("parseRange", () => {
  const size = 1000;
  it.each([
    ["bytes=0-99", { kind: "partial", start: 0, end: 99 }],
    ["bytes=900-", { kind: "partial", start: 900, end: 999 }],
    ["bytes=-100", { kind: "partial", start: 900, end: 999 }],
    ["bytes=-5000", { kind: "partial", start: 0, end: 999 }],
    ["bytes=990-5000", { kind: "partial", start: 990, end: 999 }],
    ["BYTES = 0 - 9", { kind: "partial", start: 0, end: 9 }],
    ["bytes=1000-", { kind: "unsatisfiable" }],
    ["bytes=1000-1010", { kind: "unsatisfiable" }],
    ["bytes=-0", { kind: "unsatisfiable" }],
    ["bytes=500-100", { kind: "none" }],
    ["bytes=0-1,5-6", { kind: "none" }],
    ["items=0-1", { kind: "none" }],
    ["bytes=-", { kind: "none" }],
    ["bytes=abc", { kind: "none" }],
    ["bytes=1e3-", { kind: "none" }],
    ["bytes=9999999999999999-", { kind: "none" }],
  ])("%s", (header, expected) => {
    expect(parseRange(header, size)).toEqual(expected);
  });

  it("treats every range of an empty file as unsatisfiable", () => {
    expect(parseRange("bytes=0-", 0)).toEqual({ kind: "unsatisfiable" });
    expect(parseRange("bytes=-1", 0)).toEqual({ kind: "unsatisfiable" });
  });

  it("ignores a missing header", () => {
    expect(parseRange(null, size)).toEqual({ kind: "none" });
  });
});

describe("conditional requests", () => {
  const etag = '"abc"';
  it("If-None-Match", () => {
    expect(etagMatches('"abc"', etag)).toBe(true);
    expect(etagMatches('W/"abc"', etag)).toBe(true);
    expect(etagMatches('"x", "abc"', etag)).toBe(true);
    expect(etagMatches("*", etag)).toBe(true);
    expect(etagMatches('"x"', etag)).toBe(false);
    expect(etagMatches(null, etag)).toBe(false);
  });
  it("If-Range uses strong comparison or the exact date", () => {
    const modified = new Date("2026-01-02T03:04:05Z");
    expect(ifRangeAllows(null, etag, modified)).toBe(true);
    expect(ifRangeAllows('"abc"', etag, modified)).toBe(true);
    expect(ifRangeAllows('W/"abc"', etag, modified)).toBe(false);
    expect(ifRangeAllows('"other"', etag, modified)).toBe(false);
    expect(ifRangeAllows(modified.toUTCString(), etag, modified)).toBe(true);
    expect(ifRangeAllows("Mon, 01 Jan 2024 00:00:00 GMT", etag, modified)).toBe(false);
  });
});

describe("parsePdfKey", () => {
  it.each(["/pdf/issues/2002/01.pdf", "/pdf/issues/2026/12.pdf", "/pdf/issues/2020/special-gurutarangini.pdf", "/pdf/issues/2025/special-nov.pdf"])(
    "accepts %s",
    (path) => expect(parsePdfKey(path)).not.toBeNull(),
  );
  it.each([
    "/pdf/issues/2002/13.pdf",
    "/pdf/issues/2002/00.pdf",
    "/pdf/issues/2002/1.pdf",
    "/pdf/issues/1999/01.pdf",
    "/pdf/issues/2002/01.PDF",
    "/pdf/issues/2002/01.pdf/",
    "/pdf/issues/2002/../01.pdf",
    "/pdf/issues/2002/..%2F01.pdf",
    "/pdf/issues%2F2002%2F01.pdf",
    "/pdf/issues/2002/special-.pdf",
    "/pdf/issues/2002/special-a--b.pdf",
    "/pdf/issues/2002/",
    "/pdf/",
    "/pdf/covers/2002/01.jpg",
    `/pdf/issues/2002/special-${"a".repeat(80)}.pdf`,
  ])("rejects %s", (path) => expect(parsePdfKey(path)).toBeNull());
});

describe("search parameters", () => {
  const parse = (qs: string) => parseSearchParams(new URL(`https://x.example/api/search?${qs}`));

  it("applies defaults", () => {
    const r = parse(`q=${encodeURIComponent("స్వామి")}`);
    expect(r.ok && r.params).toMatchObject({ mode: "catalog", scope: "all", kind: null, exact: false, limit: 20, page: 1 });
  });

  it.each([
    ["", "missing_query"],
    ["q=%20%20", "missing_query"],
    [`q=${"a".repeat(201)}`, "query_too_long"],
    [`q=${encodeURIComponent("ప".repeat(101))}`, "query_too_long"],
    ["q=%22%22%20**", "empty_query"],
    ["q=a+b+c+d+e+f+g+h+i", "too_many_terms"],
    [`q=${"a".repeat(41)}`, "term_too_long"],
    ["q=a&mode=sql", "invalid_mode"],
    ["q=a&scope=1999s", "invalid_scope"],
    ["q=a&scope=2001s", "invalid_scope"],
    ["q=a&scope=20xx", "invalid_scope"],
    ["q=a&kind=title", "invalid_kind"],
    ["q=a&exact=yes", "invalid_exact"],
    ["q=a&limit=0", "invalid_limit"],
    ["q=a&limit=51", "invalid_limit"],
    ["q=a&limit=-1", "invalid_limit"],
    ["q=a&page=21", "invalid_page"],
    ["q=a&page=1.5", "invalid_page"],
  ])("%s → %s", (qs, error) => {
    const r = parse(qs);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toBe(error);
  });

  it("drops control and bidi characters and stray joiners", () => {
    const r = parse(`q=${encodeURIComponent("\u202Eస్వా\u200Cమి\u0000")}`);
    expect(r.ok && r.params.q).toBe("స్వామి");
  });

  it("drops a trailing ZWNJ or ZWJ (phone keyboards) but keeps a joiner after a virama", () => {
    for (const q of ["సుప్రజ\u200C", "సుప్రజ\u200D", "\u200Cసుప్రజ", "సుప్రజ\u200C\u200C"]) {
      const r = parse(`q=${encodeURIComponent(q)}`);
      expect(r.ok && r.params.q).toBe("సుప్రజ");
    }
    const r = parse(`q=${encodeURIComponent("బాలవికాస్\u200Cలో సుప్రజ\u200C")}`);
    expect(r.ok && r.params.q).toBe("బాలవికాస్\u200Cలో సుప్రజ");
    expect(stripJoiners("స్\u200C")).toBe("స్");
    expect(stripJoiners("స్\u200Dక")).toBe("స్\u200Dక");
  });

  it("ignores kind outside the catalogue (the research UI always sends it)", () => {
    const r = parse("q=a&mode=fulltext&kind=heading");
    expect(r.ok && r.params.kind).toBeNull();
  });

  it("maps scopes like search_ui.parse_scope", () => {
    expect(parseScope("all")).toEqual({ yearFrom: null, yearTo: null });
    expect(parseScope("2000s")).toEqual({ yearFrom: 2000, yearTo: 2009 });
    expect(parseScope("2013")).toEqual({ yearFrom: 2013, yearTo: 2013 });
  });
});

describe("FTS query building never passes syntax through", () => {
  it("quotes every word", () => {
    expect(ftsString('a"b')).toBe('"a""b"');
    expect(tokenize('NEAR(a b) title:x "c" OR')).toEqual([
      { text: "NEAR(a", prefix: false },
      { text: "b)", prefix: false },
      { text: "title:x", prefix: false },
      { text: "c", prefix: false },
      { text: "OR", prefix: false },
    ]);
  });

  it("matches search_catalog's prefix / phrase rules", () => {
    expect(catalogMatch(tokenize("స్వా"), false)).toBe('"స్వా"*');
    expect(catalogMatch(tokenize("స్వామి కథ"), false)).toBe('"స్వామి" "కథ"');
    expect(catalogMatch(tokenize("స్వా* కథ"), false)).toBe('"స్వా"* "కథ"');
    expect(catalogMatch(tokenize("స్వామి కథ"), true)).toBe('"స్వామి కథ"');
    expect(catalogMatch(tokenize("స్వా*"), true)).toBe('"స్వా"');
    expect(catalogMatch(tokenize("స్వా"), false, "author")).toBe('text : ("స్వా"*) AND kind : "author"');
  });

  it("full text uses plain quoted words", () => {
    expect(trigramMatch(tokenize("ప్రేమ* సాయి"))).toBe('"ప్రేమ" "సాయి"');
    expect(wordMatch(tokenize("ప్రేమ"))).toBe('"ప్రేమ"');
  });
});

describe("snippets and pages", () => {
  it("splits highlight markers into parts", () => {
    expect(snippetParts("…a \u0002b\u0003 c")).toEqual([
      { text: "…a ", match: false },
      { text: "b", match: true },
      { text: " c", match: false },
    ]);
    expect(snippetParts("<b>x</b>")).toEqual([{ text: "<b>x</b>", match: false }]);
  });

  it("finds the page holding an offset", () => {
    const starts = JSON.stringify([[3, 0], [4, 50], [5, 90]]);
    expect(pageForOffset(starts, 0, 3)).toBe(3);
    expect(pageForOffset(starts, 49, 3)).toBe(3);
    expect(pageForOffset(starts, 50, 3)).toBe(4);
    expect(pageForOffset(starts, 500, 3)).toBe(5);
    expect(pageForOffset(starts, -1, 3)).toBe(3);
    expect(pageForOffset(null, 10, 7)).toBe(7);
    expect(pageForOffset("not json", 10, 7)).toBe(7);
  });
});

describe("origins and CSP", () => {
  it("keeps only bare origins", () => {
    expect(
      parseOriginList("https://a.example, http://b.example:8080/ * 'unsafe-inline' https://c.example/path javascript:x HTTPS://A.EXAMPLE"),
    ).toEqual(["https://a.example", "http://b.example:8080"]);
  });

  it("adds allowed origins to frame-ancestors only", () => {
    const csp = spaContentSecurityPolicy(["https://portal.example.gov.in"], ["sha256-abc"]);
    expect(csp).toContain("frame-ancestors 'self' https://portal.example.gov.in");
    expect(csp).toContain("script-src 'self' 'wasm-unsafe-eval' 'sha256-abc'");
    expect(csp).not.toContain("'unsafe-eval'");
  });

  it("classifies request sources", () => {
    const r = (headers: Record<string, string>) => new Request("https://site.example/pdf/x", { headers });
    const allowed = ["https://portal.example"];
    expect(classifyRequestSource(r({ Origin: "https://site.example" }), allowed)).toBe("same");
    expect(classifyRequestSource(r({ Origin: "https://evil.example" }), allowed)).toBe("foreign");
    expect(classifyRequestSource(r({ Origin: "null" }), allowed)).toBe("foreign");
    expect(classifyRequestSource(r({ Referer: "https://portal.example/a" }), allowed)).toBe("allowed");
    expect(classifyRequestSource(r({ Referer: "https://site.example.evil.example/" }), allowed)).toBe("foreign");
    expect(classifyRequestSource(r({ Referer: "not a url" }), allowed)).toBe("foreign");
    expect(classifyRequestSource(r({ "Sec-Fetch-Site": "cross-site" }), allowed)).toBe("foreign");
    expect(classifyRequestSource(r({ "Sec-Fetch-Site": "none" }), allowed)).toBe("none");
    expect(classifyRequestSource(r({}), allowed)).toBe("none");
  });
});

describe("search cost and paging limits", () => {
  const parse = (qs: string) => {
    const r = parseSearchParams(new URL(`https://x.example/api/search?${qs}`));
    if (!r.ok) throw new Error(r.error);
    return r.params;
  };
  it("caps page × limit at 200", () => {
    expect(parse("q=a&limit=50&page=4").page).toBe(4);
    expect(parse("q=a&limit=10&page=20").page).toBe(20);
    expect(() => parse("q=a&limit=50&page=5")).toThrow("page_too_deep");
    expect(() => parse("q=a&limit=20&page=11")).toThrow("page_too_deep");
  });
  it("charges one unit per 20 results up to the page asked for", () => {
    expect(searchCost(parse("q=a"))).toBe(1);
    expect(searchCost(parse("q=a&limit=5"))).toBe(1);
    expect(searchCost(parse("q=a&page=2"))).toBe(2);
    expect(searchCost(parse("q=a&limit=50"))).toBe(3);
    expect(searchCost(parse("q=a&limit=50&page=4"))).toBe(10);
  });
  it("charges the candidates checked for short words next to longer ones", () => {
    // Up to 75 candidates are 3 more units, on any page.
    expect(searchCost(parse("q=ప్రేమ+కథ&mode=fulltext"))).toBe(4);
    expect(searchCost(parse("q=ప్రేమ+కథ&mode=fulltext&limit=50&page=4"))).toBe(10 + 3);
    expect(searchCost(parse("q=ప్రేమ+కథ&mode=fulltext&exact=1"))).toBe(1);
    expect(searchCost(parse("q=ప్రేమ+కథ"))).toBe(1);
    expect(searchCost(parse("q=కథ+ఆట&mode=fulltext"))).toBe(1);
    expect(shortTermCandidates(parse("q=ప్రేమ+కథ&mode=fulltext&limit=50&page=4"))).toBe(SHORT_TERM_CANDIDATES);
    expect(shortTermCandidates(parse("q=కథ+ఆట&mode=fulltext"))).toBe(0);
    expect(planFulltext(parse("q=ప్రేమ+కథ&mode=fulltext")).candidates).toBe(SHORT_TERM_CANDIDATES);
  });
  it("plans substring searches around words too short for trigrams", () => {
    expect(planFulltext(parse("q=ప్రేమ+కథ&mode=fulltext"))).toMatchObject({
      table: "articles_body_fts",
      match: '"ప్రేమ"',
      alsoContains: [{ text: "కథ", prefix: false }],
    });
    expect(planFulltext(parse("q=కథ&mode=fulltext"))).toMatchObject({
      table: "articles_fts",
      match: 'body : ("కథ"*)',
      notice: "short_terms",
    });
    expect(planFulltext(parse("q=కథ&mode=fulltext&exact=1"))).toMatchObject({ table: "articles_fts", match: '"కథ"', notice: null });
    expect(planFulltext(parse("q=ప్రేమ+కథ&mode=fulltext"), false)).toMatchObject({
      table: "articles_fts",
      match: 'body : ("ప్రేమ"* "కథ"*)',
      alsoContains: [],
      notice: "substring_unavailable",
    });
    expect(prefixMatch([{ text: 'a"b', prefix: false }])).toBe('body : ("a""b"*)');
  });
});

describe("credits (decision D)", () => {
  it("shows serial authors by name and never a name it cannot read", () => {
    expect(creditOf({ credit: "serial", credit_names: '["రచయిత ఒకరు"]' })).toEqual({ kind: "serial", authors: ["రచయిత ఒకరు"] });
    expect(creditOf({ credit: "serial", credit_names: "not json" })).toEqual({ kind: "individual" });
    expect(creditOf({ credit: "serial", credit_names: "[]" })).toEqual({ kind: "individual" });
    expect(creditOf({ credit: "individual", credit_names: '["x"]' })).toEqual({ kind: "individual" });
    expect(creditOf({ credit: null })).toBeNull();
    expect(creditOf({})).toBeNull();
  });
});

describe("match offsets", () => {
  it("uses the first highlight inside the snippet", () => {
    // snippet text starts at body offset 10 (instr 11); FTS5 added a leading ellipsis
    expect(matchOffset("…ab\u0002cd\u0003ef…", 11, 2)).toBe(12);
    expect(matchOffset("\u0002ab\u0003 cd", 1, 5)).toBe(0);
    expect(matchOffset("no highlight", 7, 2)).toBe(6);
    expect(matchOffset("x", 0, 4)).toBe(3);
    expect(matchOffset("x", null, null)).toBe(-1);
  });
});

describe("local phonetic word list", () => {
  it("folds spelling variants to one key", () => {
    for (const typed of ["swami", "swamy", "svaami", "swamee", "SWAMI"]) expect(phoneticKey(typed)).toBe("svami");
    expect(phoneticKey("shanthi")).toBe(phoneticKey("shanti"));
    expect(phoneticKey("sathyam")).toBe(phoneticKey("satyam"));
    expect(phoneticKey("sai")).toBe(phoneticKey("saayi"));
    expect(phoneticKey("raamaayanam")).toBe(phoneticKey("ramayanam"));
    expect(phoneticKey("123")).toBe("");
  });

  it("finds exact words first, then completions", () => {
    expect(localCandidates("swamy", 5)[0]).toBe("స్వామి");
    expect(localCandidates("raamaayanam", 5)).toEqual(["రామాయణం"]);
    const completions = localCandidates("bomm", 5);
    expect(completions.slice(0, 2)).toEqual(["బొమ్మ", "బొమ్మల"]);
    expect(localCandidates("s", 3)).toHaveLength(3);
    expect(localCandidates("vkvk", 5)).toEqual([]);
    expect(localCandidates("", 5)).toEqual([]);
  });

  it("holds only Telugu words with Latin keys", () => {
    expect(LOCAL_WORDS.length).toBeGreaterThan(20);
    for (const w of LOCAL_WORDS) {
      expect(w.key).toMatch(/^[a-z]+$/);
      expect(w.te).toMatch(/^[\u0C00-\u0C7F\u200C\u200D ]+$/);
    }
  });
});

describe("error classes for logs", () => {
  it("never returns the message", () => {
    expect(errorClass(new Error('D1_ERROR: fts5: syntax error near "secret words"'))).toBe("query");
    expect(errorClass(new Error("no such table: articles_body_fts"))).toBe("schema");
    expect(errorClass(new Error("D1 limit exceeded"))).toBe("limit");
    expect(errorClass(new TypeError("secret words"))).toBe("TypeError");
    expect(errorClass("secret words")).toBe("unknown");
  });
});

describe("clientKey", () => {
  // Documentation address ranges (RFC 5737, RFC 3849).
  it.each([
    ["203.0.113.7", "203.0.113.7"],
    ["2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"],
    ["2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"],
    ["2001:0DB8:0001:0002::1", "2001:db8:1:2::/64"],
    ["2001:db8::1", "2001:db8:0:0::/64"],
    ["2001:db8:0:1::", "2001:db8:0:1::/64"],
    ["2001:db8:1::6:7:8:9", "2001:db8:1:0::/64"],
    ["::ffff:203.0.113.7", "203.0.113.7"],
    ["fe80::1%eth0", "fe80:0:0:0::/64"],
    ["not-an-ip", "not-an-ip"],
  ])("keys %s as %s", (ip, key) => {
    expect(ipPrefix(ip)).toBe(key);
  });

  it("gives one key to every address of an IPv6 /64, and a local key without the header", () => {
    const key = (ip?: string) =>
      clientKey(new Request("https://example.org/api/search", ip ? { headers: { "CF-Connecting-IP": ip } } : {}));
    expect(key("2001:db8:1:2::5")).toBe(key("2001:db8:1:2:ffff:ffff:ffff:ffff"));
    expect(key("2001:db8:1:3::5")).not.toBe(key("2001:db8:1:2::5"));
    expect(key("203.0.113.7")).not.toBe(key("203.0.113.8"));
    expect(key()).toBe("local");
  });
});
