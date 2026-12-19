import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import {
  GOOGLE_BACKOFF_MS,
  GOOGLE_TIMEOUT_MS,
  GOOGLE_USER_AGENT,
  SUGGEST_CACHE_SECONDS,
  resetSuggestState,
} from "../src/suggest.ts";
import words from "../src/suggest-words.json";
import { readConfig, type Env } from "../src/env.ts";
import { ORIGIN, call, callWith, sameOrigin, seedBucket, seedDatabase } from "./helpers.ts";

beforeAll(async () => {
  await seedDatabase();
  await seedBucket();
});

afterEach(() => {
  vi.restoreAllMocks();
});

const BASE = ["X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy", "Strict-Transport-Security"];

describe("security headers", () => {
  it("API responses: strict CSP, no CORS, not indexable", async () => {
    for (const path of ["/api/health", "/api/search?q=x", "/api/search?q=", "/api/nope"]) {
      const res = await call(path, { headers: sameOrigin });
      for (const name of BASE) expect(res.headers.has(name), `${path} ${name}`).toBe(true);
      expect(res.headers.get("Content-Security-Policy")).toBe("default-src 'none'; frame-ancestors 'none'");
      expect(res.headers.get("Cross-Origin-Resource-Policy")).toBe("same-origin");
      expect(res.headers.get("X-Robots-Tag")).toBe("noindex");
      expect(res.headers.get("Access-Control-Allow-Origin")).toBeNull();
      expect(res.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    }
  });

  it("PDF responses: frame-ancestors with the allow-list only", async () => {
    const res = await call("/pdf/issues/2002/01.pdf", { method: "HEAD", headers: sameOrigin });
    for (const name of BASE) expect(res.headers.has(name)).toBe(true);
    expect(res.headers.get("Content-Security-Policy")).toBe("frame-ancestors 'self' https://portal.example.gov.in");
    expect(res.headers.get("Access-Control-Allow-Origin")).toBeNull();
  });

  it("HTML passed through the Worker gets the SPA policy", async () => {
    const res = await call("/archive/2002/01", { headers: { "Sec-Fetch-Mode": "navigate", Accept: "text/html" } });
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toMatch(/^text\/html/);
    const csp = res.headers.get("Content-Security-Policy")!;
    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("frame-ancestors 'self' https://portal.example.gov.in");
    expect(csp).toContain("object-src 'none'");
    // An allow-list exists, so X-Frame-Options (which cannot express it) is left out.
    expect(res.headers.get("X-Frame-Options")).toBeNull();
  });

  it("errors also carry the headers", async () => {
    const res = await call("/pdf/../../etc/passwd");
    expect(res.headers.get("X-Content-Type-Options")).toBe("nosniff");
  });
});

describe("same-origin API", () => {
  it("refuses other sites before touching D1", async () => {
    for (const headers of [
      { Origin: "https://elsewhere.example" },
      { Referer: "https://elsewhere.example/x" },
      { "Sec-Fetch-Site": "cross-site" },
    ] as Record<string, string>[]) {
      const res = await call("/api/search?q=%E0%B0%B8", { headers });
      expect(res.status).toBe(403);
    }
  });

  it("allows non-browser clients and same-origin pages", async () => {
    expect((await call("/api/health")).status).toBe(200);
    expect((await call("/api/health", { headers: { Origin: "https://archive.example" } })).status).toBe(200);
  });

  it("unknown API paths are JSON 404s; other methods 405", async () => {
    expect((await call("/api/nope", { headers: sameOrigin })).status).toBe(404);
    expect((await call("/api", { headers: sameOrigin })).status).toBe(404);
    const res = await call("/api/search?q=a", { method: "POST", headers: sameOrigin });
    expect(res.status).toBe(405);
    expect(res.headers.get("Allow")).toBe("GET");
  });

  it("non-page requests the asset store could not match are 404", async () => {
    const res = await call("/nope.json", { headers: { "Sec-Fetch-Mode": "cors" } });
    expect(res.status).toBe(404);
  });
});

describe("/api/health", () => {
  it("is cheap by default and checks D1 on ?deep=1", async () => {
    const shallow = (await (await call("/api/health")).json()) as Record<string, unknown>;
    expect(shallow).toEqual({ ok: true, service: "ssbmagazine", dataVersion: "test", suggest: "google" });
    const deep = (await (await call("/api/health?deep=1")).json()) as { d1: Record<string, string> };
    // Counts and the data version only; export details (hashes, dates, policies) stay private.
    expect(deep.d1).toEqual({ ok: true, data_version: "test", editions: "4", articles: "4", catalog: "7" });
  });

  it("reports 503 when D1 is unreachable", async () => {
    const failing = { prepare: () => ({ all: () => Promise.reject(new Error("down")) }) };
    const res = await callWith({ DB: failing }, "/api/health?deep=1");
    expect(res.status).toBe(503);
  });
});

describe("/api/suggest", () => {
  interface SuggestBody {
    q: string;
    suggestions: { value: string; label: string; kind: string }[];
    source: string;
  }
  const googleReply = (candidates: unknown[], word = "x") =>
    new Response(JSON.stringify(["SUCCESS", [[word, candidates, [], {}]]]), {
      headers: { "Content-Type": "application/json" },
    });
  let fetchSpy: ReturnType<typeof vi.spyOn<typeof globalThis, "fetch">>;
  let word = 0;
  /** A fresh made-up word per call, so the edge cache never answers for another test. */
  const fresh = (stem: string) => `${stem}${"abcdefghij"[word++ % 10]}${"klmnopqrst"[Math.floor(word / 10) % 10]}`;

  beforeEach(() => {
    resetSuggestState();
    // Nothing may reach the network: a test that forgets to mock gets an error.
    fetchSpy = vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("network disabled in tests"));
  });

  it("is on by default (google) and reports it", async () => {
    const health = (await (await call("/api/health")).json()) as { suggest: string };
    expect(health.suggest).toBe("google");
    expect(readConfig({} as Env).suggestMode).toBe("google");
    expect(readConfig({ SUGGEST_MODE: " " } as Env).suggestMode).toBe("google");
    fetchSpy.mockResolvedValue(googleReply(["స్వామి"]));
    const res = await callWith({}, `/api/suggest?q=${fresh("swami")}`, { headers: sameOrigin });
    expect(res.status).toBe(200);
    expect(((await res.json()) as SuggestBody).source).toBe("google");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("drops invisible joiners from Input Tools' candidates, so a picked word finds its hits", async () => {
    fetchSpy.mockResolvedValue(googleReply(["సుప్రజ\u200C", "బాలవికాస్\u200Cలో"]));
    const res = await callWith({}, `/api/suggest?q=${fresh("supraja")}`, { headers: sameOrigin });
    expect(res.status).toBe(200);
    const values = ((await res.json()) as SuggestBody).suggestions.map((s) => s.value);
    expect(values).toContain("సుప్రజ");
    expect(values).toContain("బాలవికాస్\u200Cలో");
    expect(values.some((v) => v.endsWith("\u200C"))).toBe(false);
  });

  it("cannot reach the network from tests (outboundService answers 599)", async () => {
    vi.restoreAllMocks();
    const res = await fetch("https://inputtools.google.com/request?text=a");
    expect(res.status).toBe(599);
  });

  it("off mode answers 404 and contacts nobody", async () => {
    const res = await callWith({ SUGGEST_MODE: "off" }, "/api/suggest?q=swami", { headers: sameOrigin });
    expect(res.status).toBe(404);
    expect(((await res.json()) as { error: string }).error).toBe("suggest_disabled");
    // An unrecognised value is "off" too.
    expect((await callWith({ SUGGEST_MODE: "yes" }, "/api/suggest?q=swami", { headers: sameOrigin })).status).toBe(404);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("local mode uses the local word list only", async () => {
    const res = await callWith({ SUGGEST_MODE: "local" }, "/api/suggest?q=swamy", { headers: sameOrigin });
    expect(res.status).toBe(200);
    const body = (await res.json()) as SuggestBody;
    expect(body.source).toBe("local");
    expect(body.suggestions[0]).toEqual({ value: "స్వామి", label: "స్వామి", kind: "local" });
    expect(body.suggestions.at(-1)).toEqual({ value: "swamy", label: "swamy", kind: "latin" });
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("asks Input Tools with only the typed letters: no reader headers, a generic User-Agent", async () => {
    fetchSpy.mockResolvedValue(googleReply(["స్వామి", "స్వామీ", "<script>", "swami", 42]));
    const q = fresh("swami");
    const res = await callWith({}, `/api/suggest?q=${q}&num=3`, {
      headers: { ...sameOrigin, "User-Agent": "reader-browser", Cookie: "a=b", "Accept-Language": "te-IN" },
      ip: "203.0.113.7",
    });
    expect(res.status).toBe(200);
    const body = (await res.json()) as SuggestBody;
    expect(body.source).toBe("google");
    expect(body.suggestions.map((s) => s.value)).toEqual(["స్వామి", "స్వామీ", q]);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [target, init] = fetchSpy.mock.calls[0];
    const sent = new URL(String(target));
    expect(sent.origin + sent.pathname).toBe("https://inputtools.google.com/request");
    expect(Object.fromEntries(sent.searchParams)).toEqual({
      text: q,
      itc: "te-t-i0-und",
      num: "3",
      cp: "0",
      cs: "1",
      ie: "utf-8",
      oe: "utf-8",
    });
    const sentHeaders = new Headers(init?.headers);
    expect([...sentHeaders.keys()].sort()).toEqual(["accept", "user-agent"]);
    expect(sentHeaders.get("User-Agent")).toBe(GOOGLE_USER_AGENT);
    expect(init?.redirect).toBe("manual");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
  });

  it("caches good answers at the edge for a week, keyed on the lower-cased letters", async () => {
    fetchSpy.mockResolvedValue(googleReply(["గోవిందం"]));
    const q = fresh("govindam");
    const first = await callWith({}, `/api/suggest?q=${q.toUpperCase()}`, { headers: sameOrigin });
    expect(((await first.json()) as SuggestBody).q).toBe(q);
    expect(first.headers.get("Cache-Control")).toBe("public, max-age=86400");
    const second = await callWith({}, `/api/suggest?q=${q}`, { headers: sameOrigin });
    expect(((await second.json()) as SuggestBody).suggestions[0].value).toBe("గోవిందం");
    expect(second.headers.get("Cache-Control")).toBe("public, max-age=86400");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const stored = await caches.default.match(`${ORIGIN}/api/suggest?mode=google&w=${words.version}&num=5&q=${q}`);
    expect(stored?.headers.get("Cache-Control")).toBe(`public, max-age=${SUGGEST_CACHE_SECONDS}`);
    expect(SUGGEST_CACHE_SECONDS).toBe(7 * 86_400);
  });

  it.each([
    ["a network error", () => Promise.reject(new TypeError("fetch failed"))],
    ["a 503", () => Promise.resolve(new Response("busy", { status: 503 }))],
    ["a redirect", () => Promise.resolve(new Response(null, { status: 302, headers: { Location: "https://example.com/" } }))],
    ["an HTML page", () => Promise.resolve(new Response("<html>consent</html>", { status: 200 }))],
    ["a FAILED reply", () => Promise.resolve(new Response(JSON.stringify(["FAILED_TO_PROCESS", []])))],
    ["an unexpected shape", () => Promise.resolve(new Response(JSON.stringify(["SUCCESS", [["prema", "not a list"]]])))],
  ])("falls back to the local list on %s, and does not cache it", async (_, reply) => {
    fetchSpy.mockImplementation(reply as () => Promise<Response>);
    const res = await callWith({}, "/api/suggest?q=prema", { headers: sameOrigin });
    expect(res.status).toBe(200);
    const body = (await res.json()) as SuggestBody;
    expect(body.source).toBe("local-fallback");
    expect(body.suggestions[0]).toEqual({ value: "ప్రేమ", label: "ప్రేమ", kind: "local" });
    expect(res.headers.get("Cache-Control")).toBe("no-store");
  });

  it(`gives up on a slow answer after ${GOOGLE_TIMEOUT_MS} ms`, async () => {
    fetchSpy.mockImplementation(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          const signal = init?.signal as AbortSignal;
          signal.addEventListener("abort", () => reject(signal.reason));
        }),
    );
    const started = Date.now();
    const res = await callWith({}, "/api/suggest?q=prema", { headers: sameOrigin });
    const elapsed = Date.now() - started;
    expect(((await res.json()) as SuggestBody).source).toBe("local-fallback");
    expect(elapsed).toBeGreaterThanOrEqual(GOOGLE_TIMEOUT_MS - 100);
    expect(elapsed).toBeLessThan(GOOGLE_TIMEOUT_MS + 1500);
  });

  it("leaves Google alone for a while after a failure", async () => {
    let now = 5_000_000;
    resetSuggestState(() => now);
    fetchSpy.mockRejectedValueOnce(new TypeError("fetch failed"));
    expect(((await (await callWith({}, "/api/suggest?q=prema", { headers: sameOrigin })).json()) as SuggestBody).source).toBe(
      "local-fallback",
    );
    now += 1_000;
    const during = (await (await callWith({}, "/api/suggest?q=sathyam", { headers: sameOrigin })).json()) as SuggestBody;
    expect(during.source).toBe("local-fallback");
    expect(during.suggestions[0].value).toBe("సత్యం");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    now += GOOGLE_BACKOFF_MS;
    fetchSpy.mockResolvedValue(googleReply(["సత్యం"]));
    const q = fresh("sathyam");
    expect(((await (await callWith({}, `/api/suggest?q=${q}`, { headers: sameOrigin })).json()) as SuggestBody).source).toBe("google");
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("fills in from the local list when Google has no candidates", async () => {
    fetchSpy.mockResolvedValue(googleReply([]));
    const res = await callWith({}, "/api/suggest?q=ramayanam", { headers: sameOrigin });
    const body = (await res.json()) as SuggestBody;
    expect(body.source).toBe("google");
    expect(body.suggestions[0]).toEqual({ value: "రామాయణం", label: "రామాయణం", kind: "local" });
  });

  it("echoes the lower-cased query", async () => {
    const res = await callWith({ SUGGEST_MODE: "local" }, "/api/suggest?q=SwAmI", { headers: sameOrigin });
    const body = (await res.json()) as SuggestBody;
    expect(body.q).toBe("swami");
    expect(body.suggestions.at(-1)).toEqual({ value: "swami", label: "swami", kind: "latin" });
  });

  it("validates input strictly: 1 to 40 Latin letters", async () => {
    for (const q of ["", "స్వామి", "a b", "x".repeat(41), "a1", "<script>", "é"]) {
      const res = await callWith({}, `/api/suggest?q=${encodeURIComponent(q)}`, { headers: sameOrigin });
      expect(res.status, q).toBe(400);
    }
    fetchSpy.mockResolvedValue(googleReply([]));
    expect((await callWith({}, `/api/suggest?q=${"x".repeat(40)}`, { headers: sameOrigin })).status).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("rate-limits per IP (test limit: 3 per minute)", async () => {
    const ip = "203.0.113.99";
    const statuses = [];
    for (let i = 0; i < 5; i++) {
      statuses.push((await callWith({ SUGGEST_MODE: "local" }, `/api/suggest?q=sai${"a".repeat(i)}`, { ip, headers: sameOrigin })).status);
    }
    expect(statuses.slice(0, 3)).toEqual([200, 200, 200]);
    expect(statuses.at(-1)).toBe(429);
  });
});
