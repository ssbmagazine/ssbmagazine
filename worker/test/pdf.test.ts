import { beforeAll, describe, expect, it } from "vitest";
import { PDF_BYTES, PDF_KEY, bodyBytes, call, callWith, freshIp, sameOrigin, seedBucket } from "./helpers.ts";

const PATH = `/pdf/${PDF_KEY}`;
const SIZE = PDF_BYTES.length;

beforeAll(async () => {
  await seedBucket();
});

describe("GET /pdf: whole file", () => {
  it("streams the object with PDF headers", async () => {
    const res = await call(PATH, { headers: sameOrigin });
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toBe("application/pdf");
    expect(res.headers.get("Accept-Ranges")).toBe("bytes");
    expect(res.headers.get("Content-Length")).toBe(String(SIZE));
    expect(res.headers.get("ETag")).toMatch(/^"[0-9a-f]+"$/);
    expect(res.headers.get("Last-Modified")).toBeTruthy();
    expect(res.headers.get("Cache-Control")).toBe("public, max-age=86400, no-transform");
    expect(res.headers.get("Content-Disposition")).toBe('inline; filename="ssbm-2002-01.pdf"');
    expect(await bodyBytes(res)).toEqual(PDF_BYTES);
  });

  it("answers HEAD with the size and no body", async () => {
    const res = await call(PATH, { method: "HEAD", headers: sameOrigin });
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Length")).toBe(String(SIZE));
    expect(res.headers.get("Accept-Ranges")).toBe("bytes");
    expect((await res.arrayBuffer()).byteLength).toBe(0);
  });

  it("404s for a valid key that is not in the bucket", async () => {
    const res = await call("/pdf/issues/2003/01.pdf", { headers: sameOrigin });
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ error: "not_found" });
  });

  it.each(["POST", "PUT", "DELETE", "OPTIONS"])("refuses %s", async (method) => {
    const res = await call(PATH, { method, headers: sameOrigin });
    expect(res.status).toBe(405);
    expect(res.headers.get("Allow")).toBe("GET, HEAD");
  });
});

describe("GET /pdf: ranges", () => {
  const range = (value: string, extra: Record<string, string> = {}) =>
    call(PATH, { headers: { ...sameOrigin, Range: value, ...extra } });

  it("serves a byte range with 206", async () => {
    const res = await range("bytes=0-99");
    expect(res.status).toBe(206);
    expect(res.headers.get("Content-Range")).toBe(`bytes 0-99/${SIZE}`);
    expect(res.headers.get("Content-Length")).toBe("100");
    expect(await bodyBytes(res)).toEqual(PDF_BYTES.slice(0, 100));
  });

  it("serves open-ended and suffix ranges", async () => {
    let res = await range(`bytes=${SIZE - 10}-`);
    expect(res.status).toBe(206);
    expect(await bodyBytes(res)).toEqual(PDF_BYTES.slice(SIZE - 10));
    res = await range("bytes=-25");
    expect(res.headers.get("Content-Range")).toBe(`bytes ${SIZE - 25}-${SIZE - 1}/${SIZE}`);
    expect(await bodyBytes(res)).toEqual(PDF_BYTES.slice(SIZE - 25));
  });

  it("clamps a range that runs past the end", async () => {
    const res = await range(`bytes=${SIZE - 5}-${SIZE + 1000}`);
    expect(res.status).toBe(206);
    expect(res.headers.get("Content-Range")).toBe(`bytes ${SIZE - 5}-${SIZE - 1}/${SIZE}`);
    expect((await bodyBytes(res)).length).toBe(5);
  });

  it("416s an unsatisfiable range", async () => {
    for (const value of [`bytes=${SIZE}-`, "bytes=-0"]) {
      const res = await range(value);
      expect(res.status).toBe(416);
      expect(res.headers.get("Content-Range")).toBe(`bytes */${SIZE}`);
    }
  });

  it("ignores multi-range, other units and malformed ranges (200, whole file)", async () => {
    for (const value of ["bytes=0-1,4-5", "items=0-1", "bytes=9-3", "bytes=x"]) {
      const res = await range(value);
      expect(res.status).toBe(200);
      expect((await bodyBytes(res)).length).toBe(SIZE);
    }
  });

  it("honours If-Range", async () => {
    const etag = (await call(PATH, { method: "HEAD", headers: sameOrigin })).headers.get("ETag")!;
    expect((await range("bytes=0-9", { "If-Range": etag })).status).toBe(206);
    expect((await range("bytes=0-9", { "If-Range": '"stale"' })).status).toBe(200);
  });
});

describe("GET /pdf: revalidation", () => {
  it("returns 304 for a current ETag, also when a range is asked", async () => {
    const etag = (await call(PATH, { method: "HEAD", headers: sameOrigin })).headers.get("ETag")!;
    for (const extra of [{}, { Range: "bytes=0-9" }] as Record<string, string>[]) {
      const res = await call(PATH, { headers: { ...sameOrigin, "If-None-Match": etag, ...extra } });
      expect(res.status).toBe(304);
      expect(res.headers.get("ETag")).toBe(etag);
    }
    const stale = await call(PATH, { headers: { ...sameOrigin, "If-None-Match": '"old"' } });
    expect(stale.status).toBe(200);
  });
});

describe("GET /pdf: key validation (no listing, no traversal)", () => {
  it.each([
    "/pdf/",
    "/pdf/issues/",
    "/pdf/issues/2002/",
    "/pdf/issues/2002/13.pdf",
    "/pdf/issues/2002/01.PDF",
    "/pdf/issues/2002/..%2F01.pdf",
    "/pdf/issues%2F2002%2F01.pdf",
    "/pdf/issues/2002/01.pdf%00.jpg",
    "/pdf/covers/2002/01.jpg",
    "/pdf/issues/2002/special-.pdf",
  ])("404 %s", async (path) => {
    const res = await call(path, { headers: sameOrigin });
    expect(res.status).toBe(404);
  });
});

describe("hotlink protection", () => {
  it("serves same-origin, allow-listed and direct requests", async () => {
    expect((await call(PATH, { headers: sameOrigin })).status).toBe(200);
    expect((await call(PATH, { headers: { Referer: "https://portal.example.gov.in/page" } })).status).toBe(200);
    expect((await call(PATH)).status).toBe(200);
    expect((await call(PATH, { headers: { "Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate" } })).status).toBe(200);
  });

  it("refuses embeds and fetches from other sites", async () => {
    const cases: Record<string, string>[] = [
      { Referer: "https://elsewhere.example/page", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "embed" },
      { Origin: "https://elsewhere.example", "Sec-Fetch-Mode": "cors" },
      { "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors" },
      { Origin: "null" },
    ];
    for (const headers of cases) {
      const res = await call(PATH, { headers });
      expect(res.status).toBe(403);
    }
  });

  it("sends a link followed from another site to the reader page", async () => {
    const res = await call(PATH, {
      headers: { Referer: "https://elsewhere.example/post", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site" },
      redirect: "manual",
    });
    expect(res.status).toBe(302);
    expect(res.headers.get("Location")).toBe("https://archive.example/archive/2002/01");
  });

  it("can refuse direct requests too (PDF_ALLOW_DIRECT=false)", async () => {
    const strict = { PDF_ALLOW_DIRECT: "false" };
    expect((await callWith(strict, PATH)).status).toBe(403);
    expect((await callWith(strict, PATH, { headers: sameOrigin })).status).toBe(200);
  });
});

describe("rate limiting", () => {
  it("429s after the per-IP limit (test limit: 4 per minute)", async () => {
    const ip = freshIp();
    const statuses = [];
    for (let i = 0; i < 6; i++) {
      const res = await call(PATH, { ip, method: "HEAD", headers: sameOrigin });
      statuses.push(res.status);
    }
    expect(statuses.slice(0, 4)).toEqual([200, 200, 200, 200]);
    expect(statuses.at(-1)).toBe(429);
    const limited = await call(PATH, { ip, headers: sameOrigin });
    expect(limited.headers.get("Retry-After")).toBe("60");
    // Another reader is unaffected.
    expect((await call(PATH, { method: "HEAD", headers: sameOrigin })).status).toBe(200);
  });

  it("fails open when the binding is missing or broken", async () => {
    const broken = { limit: () => Promise.reject(new Error("unavailable")) };
    expect((await callWith({ RL_PDF: broken }, PATH, { method: "HEAD", headers: sameOrigin })).status).toBe(200);
    expect((await callWith({ RL_PDF: undefined }, PATH, { method: "HEAD", headers: sameOrigin })).status).toBe(200);
  });
});
