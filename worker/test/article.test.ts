import { env } from "cloudflare:workers";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { articleId, articleView } from "../src/article.ts";
import { ORIGIN, VIEW_PARAGRAPHS, call, callWith, freshIp, sameOrigin, seedDatabase } from "./helpers.ts";

type Body = Record<string, unknown> & { debug?: { rowsRead: number } };

async function article(id: string, init: RequestInit & { ip?: string } = {}): Promise<[Response, Body]> {
  const res = await call(`/api/article/${id}`, { headers: sameOrigin, ...init });
  return [res, (await res.json()) as Body];
}

beforeAll(async () => {
  await seedDatabase();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GET /api/article/:id", () => {
  it("returns a readable article with its paragraphs, series and serial author", async () => {
    const [res, body] = await article("2002-01-a01");
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    const { debug, ...rest } = body;
    expect(rest).toEqual({
      id: "2002-01-a01",
      edition: "2002-01",
      page: 3,
      pageEnd: 4,
      title: "ప్రేమ కథ",
      series: { id: "swami-katha", name: "స్వామి కథ", gloss: "Stories of Swami" },
      author: "రచయిత ఒకరు",
      credit: { kind: "serial", authors: ["రచయిత ఒకరు"] },
      readable: true,
      reason: null,
      paragraphs: [...VIEW_PARAGRAPHS],
    });
    // One primary-key read.
    expect(debug?.rowsRead).toBe(1);
  });

  it("returns a withheld piece without title, author or text", async () => {
    const [res, body] = await article("2002-02-a01");
    expect(res.status).toBe(200);
    expect(body).toMatchObject({
      id: "2002-02-a01",
      edition: "2002-02",
      page: 5,
      pageEnd: null,
      title: null,
      series: null,
      author: null,
      credit: { kind: "individual" },
      readable: false,
      reason: "withheld",
      paragraphs: [],
    });
  });

  it("returns low-quality and no-text pieces as metadata only", async () => {
    const [, low] = await article("2013-05-a01");
    expect(low).toMatchObject({
      title: "ధర్మం",
      series: { id: "swami-sandesam", name: "స్వామి సందేశం", gloss: null },
      author: null,
      credit: null,
      readable: false,
      reason: "low_quality",
      paragraphs: [],
    });
    const [, none] = await article("2020-special-gurutarangini-a100");
    expect(none).toMatchObject({ edition: "2020-special-gurutarangini", readable: false, reason: "no_text", paragraphs: [] });
  });

  it("never shows paragraphs it cannot read", async () => {
    const [res, body] = await article("2013-05-a02");
    expect(res.status).toBe(200);
    expect(body).toMatchObject({ readable: false, reason: "no_text", paragraphs: [] });
  });

  it("404s an unknown id after one read, and a malformed one without reading D1", async () => {
    const [res, body] = await article("2002-01-a99");
    expect(res.status).toBe(404);
    expect(body).toEqual({ error: "not_found" });

    const spy = vi.spyOn(env.DB, "prepare");
    for (const id of [
      "2002-01-a1", // one digit
      "2002-01-a00",
      "2002-13-a01",
      "1899-01-a01",
      "2002-01-a1000",
      "2002-01",
      "2002-01-a01x",
      "2002-01-A01",
      "2020-special--a01",
      "2020-Special-x-a01",
      "%E0%B0%85",
      "2002-01-a01%00",
      "..%2F2002-01-a01",
      "2002-01-a01/extra",
      `2002-special-${"x".repeat(60)}-a01`,
      "%ZZ",
    ]) {
      const r = await call(`/api/article/${id}`, { headers: sameOrigin });
      expect(r.status, id).toBe(404);
      expect(await r.json(), id).toEqual({ error: "not_found" });
    }
    const empty = await call("/api/article/", { headers: sameOrigin });
    expect(empty.status).toBe(404);
    expect(spy).not.toHaveBeenCalled();
  });

  it("accepts a percent-encoded valid id", async () => {
    const [res, body] = await article("2002%2D01%2Da01");
    expect(res.status).toBe(200);
    expect(body.id).toBe("2002-01-a01");
  });

  it("allows GET only", async () => {
    for (const method of ["POST", "PUT", "DELETE", "HEAD"]) {
      const res = await call("/api/article/2002-01-a01", { method, headers: sameOrigin });
      expect(res.status, method).toBe(405);
      expect(res.headers.get("Allow")).toBe("GET");
    }
  });

  it("refuses other sites before reading D1", async () => {
    const spy = vi.spyOn(env.DB, "prepare");
    const res = await call("/api/article/2002-01-a01", {
      headers: { "Sec-Fetch-Site": "cross-site", Origin: "https://evil.example" },
    });
    expect(res.status).toBe(403);
    expect(spy).not.toHaveBeenCalled();
  });

  it("rate-limits per reader", async () => {
    const ip = freshIp();
    const statuses: number[] = [];
    for (let i = 0; i < 5; i++) statuses.push((await call("/api/article/2002-01-a01", { ip, headers: sameOrigin })).status);
    expect(statuses.slice(0, 3)).toEqual([200, 200, 200]);
    const res = await call("/api/article/2002-01-a01", { ip, headers: sameOrigin });
    expect(res.status).toBe(429);
    expect(res.headers.get("Retry-After")).toBe("60");
    expect(await res.json()).toMatchObject({ error: "rate_limited" });
    // Another reader is not affected.
    expect((await call("/api/article/2002-01-a01", { headers: sameOrigin })).status).toBe(200);
  });

  it("answers 503 without the error message when D1 fails", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const failing = {
      prepare: () => {
        throw new Error("D1_ERROR: no such table: article_view (secret 2002-01-a01)");
      },
    };
    const res = await callWith({ DB: failing }, "/api/article/2002-01-a01", { headers: sameOrigin });
    expect(res.status).toBe(503);
    expect(await res.json()).toMatchObject({ error: "article_unavailable" });
    expect(errors).toHaveBeenCalledWith("article failed: schema");
    expect(JSON.stringify(errors.mock.calls)).not.toContain("secret");
  });

  it("sends the API security headers and a cache lifetime", async () => {
    const res = await call("/api/article/2002-01-a01", { headers: sameOrigin });
    expect(res.headers.get("Content-Security-Policy")).toBe("default-src 'none'; frame-ancestors 'none'");
    expect(res.headers.get("X-Robots-Tag")).toBe("noindex");
    expect(res.headers.get("Access-Control-Allow-Origin")).toBeNull();
    expect(res.headers.get("Cache-Control")).toBe("public, max-age=300");
    const off = await callWith({ ARTICLE_CACHE_SECONDS: "0" }, "/api/article/2002-01-a01", { headers: sameOrigin });
    expect(off.headers.get("Cache-Control")).toBe("no-store");
  });

  it("serves a repeat from the cache, keyed on the data version", async () => {
    const vars = { DEBUG_METRICS: "false", ARTICLE_CACHE_SECONDS: "60", DATA_VERSION: "cache-test" };
    const first = await callWith(vars, "/api/article/2002-01-a01", { headers: sameOrigin });
    expect(first.status).toBe(200);
    const key = `${ORIGIN}/api/article/2002-01-a01?v=cache-test`;
    expect(await caches.default.match(key)).toBeTruthy();
    const spy = vi.spyOn(env.DB, "prepare");
    const again = await callWith(vars, "/api/article/2002-01-a01", { headers: sameOrigin });
    expect(again.status).toBe(200);
    expect(((await again.json()) as Body).id).toBe("2002-01-a01");
    expect(spy).not.toHaveBeenCalled();
    // A new data version misses the cache.
    expect(await caches.default.match(`${ORIGIN}/api/article/2002-01-a01?v=other`)).toBeUndefined();
  });
});

describe("articleId and articleView", () => {
  it("parses only ids the export can make", () => {
    expect(articleId("/api/article/2003-05-a07")).toBe("2003-05-a07");
    expect(articleId("/api/article/2025-special-nov-a12")).toBe("2025-special-nov-a12");
    expect(articleId("/api/article/2020-special-gurutarangini-a100")).toBe("2020-special-gurutarangini-a100");
    expect(articleId("/api/article/2003-05-a7")).toBeNull();
    expect(articleId("/api/search")).toBeNull();
  });

  it("reads a row defensively", () => {
    const base = { id: "2003-05-a07", edition_id: "2003-05", page: 4, page_end: null, title: "శీర్షిక" };
    expect(articleView({ ...base, readable: 1, paragraphs: JSON.stringify(["ఒకటి", 2]) })).toMatchObject({
      readable: false,
      reason: "no_text",
      paragraphs: [],
    });
    expect(articleView({ ...base, readable: 1, paragraphs: "[]" })).toMatchObject({ readable: false, reason: "no_text" });
    expect(articleView({ ...base, readable: 0, reason: "something", paragraphs: '["ఒకటి"]' })).toMatchObject({
      readable: false,
      reason: "no_text",
      paragraphs: [],
    });
    expect(articleView({ ...base, readable: 1, paragraphs: '["ఒకటి"]', page: 0 })).toMatchObject({
      readable: true,
      reason: null,
      page: 1,
      paragraphs: ["ఒకటి"],
    });
    // A serial credit whose names cannot be read names nobody.
    expect(articleView({ ...base, readable: 0, reason: "withheld", credit: "serial", credit_names: "{" })).toMatchObject({
      author: null,
      credit: { kind: "individual" },
    });
    // Several serial authors.
    expect(
      articleView({ ...base, readable: 0, reason: "low_quality", credit: "serial", credit_names: '["ఒకరు","ఇద్దరు"]' }),
    ).toMatchObject({ author: "ఒకరు, ఇద్దరు" });
  });
});
