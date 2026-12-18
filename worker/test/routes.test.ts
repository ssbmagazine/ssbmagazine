import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { call, callWith, sameOrigin, seedBucket, seedDatabase } from "./helpers.ts";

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
    expect(shallow).toEqual({ ok: true, service: "ssbmagazine", dataVersion: "test", suggest: "off" });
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
  const googleReply = (candidates: unknown[]) =>
    new Response(JSON.stringify(["SUCCESS", [["swami", candidates, [], {}]]]), {
      headers: { "Content-Type": "application/json" },
    });

  it("is off by default and contacts nobody", async () => {
    const spy = vi.spyOn(globalThis, "fetch");
    const res = await call("/api/suggest?q=swami", { headers: sameOrigin });
    expect(res.status).toBe(404);
    expect(((await res.json()) as { error: string }).error).toBe("suggest_disabled");
    expect(spy).not.toHaveBeenCalled();
  });

  it("local mode uses the built-in list only", async () => {
    const spy = vi.spyOn(globalThis, "fetch");
    const res = await callWith({ SUGGEST_MODE: "local" }, "/api/suggest?q=swami", { headers: sameOrigin });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { suggestions: { value: string; kind: string }[]; source: string };
    expect(body.source).toBe("local");
    expect(body.suggestions).toEqual([
      { value: "స్వామి", label: "స్వామి", kind: "local" },
      { value: "swami", label: "swami", kind: "latin" },
    ]);
    expect(spy).not.toHaveBeenCalled();
  });

  it("google mode asks Input Tools without the reader's IP or headers, and filters the reply", async () => {
    const spy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(googleReply(["స్వామి", "స్వామీ", "<script>", "swami", 42]));
    const res = await callWith({ SUGGEST_MODE: "google" }, "/api/suggest?q=swamiz&num=3", {
      headers: { ...sameOrigin, "User-Agent": "reader-browser", Cookie: "a=b" },
      ip: "203.0.113.7",
    });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { suggestions: { value: string; kind: string }[]; source: string };
    expect(body.source).toBe("google");
    expect(body.suggestions.map((s) => s.value)).toEqual(["స్వామి", "స్వామీ", "swamiz"]);
    expect(spy).toHaveBeenCalledTimes(1);
    const [target, init] = spy.mock.calls[0];
    const sent = new URL(String(target));
    expect(sent.origin).toBe("https://inputtools.google.com");
    expect(sent.searchParams.get("text")).toBe("swamiz");
    expect(sent.searchParams.get("itc")).toBe("te-t-i0-und");
    const sentHeaders = new Headers(init?.headers);
    expect(sentHeaders.get("User-Agent")).toBe("ssbm-search/1.0");
    expect(sentHeaders.has("Cookie")).toBe(false);
    expect(sentHeaders.has("CF-Connecting-IP")).toBe(false);
    expect(sentHeaders.has("X-Forwarded-For")).toBe(false);
  });

  it("falls back to the local list when Google fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("network down"));
    const res = await callWith({ SUGGEST_MODE: "google" }, "/api/suggest?q=prema", { headers: sameOrigin });
    const body = (await res.json()) as { suggestions: { value: string; kind: string }[]; source: string };
    expect(body.source).toBe("local-fallback");
    expect(body.suggestions[0]).toEqual({ value: "ప్రేమ", label: "ప్రేమ", kind: "local" });
    expect(res.headers.get("Cache-Control")).toBe("no-store");
  });

  it("echoes and caches the lower-cased query", async () => {
    const res = await callWith({ SUGGEST_MODE: "local" }, "/api/suggest?q=SwAmI", { headers: sameOrigin });
    const body = (await res.json()) as { q: string; suggestions: { value: string; kind: string }[] };
    expect(body.q).toBe("swami");
    expect(body.suggestions.at(-1)).toEqual({ value: "swami", label: "swami", kind: "latin" });
  });

  it("validates input strictly", async () => {
    for (const q of ["", "స్వామి", "a b", "x".repeat(33), "a1", "<script>"]) {
      const res = await callWith({ SUGGEST_MODE: "local" }, `/api/suggest?q=${encodeURIComponent(q)}`, { headers: sameOrigin });
      expect(res.status, q).toBe(400);
    }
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
