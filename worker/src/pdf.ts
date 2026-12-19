/**
 * GET/HEAD /pdf/issues/YYYY/<slug>.pdf → private R2 bucket.
 *
 * Supports single byte ranges (pdf.js), HEAD, ETag/If-None-Match, If-Range,
 * light hotlink protection and per-IP rate limiting. Keys are validated
 * against a strict pattern before R2 is touched: no listing, no traversal.
 */
import type { Config, Env } from "./env.ts";
import { clientKey, jsonError, methodNotAllowed, tooManyRequests, withinLimit } from "./http.ts";
import { etagMatches, ifRangeAllows, parseRange } from "./range.ts";
import { classifyRequestSource, isNavigation } from "./security.ts";

const KEY_RE = /^issues\/(20\d{2})\/(0[1-9]|1[0-2]|special-[a-z0-9]+(?:-[a-z0-9]+)*)\.pdf$/;
const MAX_KEY_LENGTH = 80;
const RL_PERIOD_SECONDS = 60;

export interface PdfKey {
  key: string;
  year: string;
  slug: string;
}

/** Maps a request path to an R2 key, or null if it is not an edition PDF path. */
export function parsePdfKey(pathname: string): PdfKey | null {
  if (!pathname.startsWith("/pdf/")) return null;
  const key = pathname.slice("/pdf/".length);
  if (key.length > MAX_KEY_LENGTH) return null;
  const match = KEY_RE.exec(key);
  if (!match) return null;
  return { key, year: match[1], slug: match[2] };
}

function readerPath(pdf: PdfKey): string {
  return `/archive/${pdf.year}/${pdf.slug}`;
}

function baseHeaders(object: R2Object, pdf: PdfKey, cfg: Config): Headers {
  const headers = new Headers();
  headers.set("Content-Type", "application/pdf");
  headers.set("Accept-Ranges", "bytes");
  headers.set("ETag", object.httpEtag);
  headers.set("Last-Modified", object.uploaded.toUTCString());
  // no-transform: an edge must never re-encode the bytes, or ranges break.
  headers.set("Cache-Control", `public, max-age=${cfg.pdfCacheSeconds}, no-transform`);
  headers.set("Content-Disposition", `inline; filename="ssbm-${pdf.year}-${pdf.slug}.pdf"`);
  return headers;
}

function notModified(object: R2Object, pdf: PdfKey, cfg: Config): Response {
  const headers = baseHeaders(object, pdf, cfg);
  headers.delete("Content-Type");
  headers.delete("Content-Disposition");
  return new Response(null, { status: 304, headers });
}

function fullBody(object: R2ObjectBody, pdf: PdfKey, cfg: Config): Response {
  const headers = baseHeaders(object, pdf, cfg);
  headers.set("Content-Length", String(object.size));
  return new Response(object.body, { status: 200, headers });
}

async function fullGet(env: Env, pdf: PdfKey, cfg: Config): Promise<Response> {
  const object = await env.PDFS.get(pdf.key);
  if (!object) return jsonError(404, "not_found");
  return fullBody(object, pdf, cfg);
}

export async function handlePdf(request: Request, env: Env, cfg: Config): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") return methodNotAllowed("GET, HEAD");

  const pdf = parsePdfKey(new URL(request.url).pathname);
  if (!pdf) return jsonError(404, "not_found");

  const source = classifyRequestSource(request, cfg.allowedOrigins);
  const directBlocked = source === "none" && !cfg.pdfAllowDirect;
  if (source === "foreign" || directBlocked) {
    // A link from another site opens the edition in our reader instead.
    if (isNavigation(request)) {
      return new Response(null, {
        status: 302,
        headers: { Location: new URL(readerPath(pdf), request.url).toString(), "Cache-Control": "no-store" },
      });
    }
    return jsonError(403, "forbidden", "Edition PDFs can only be loaded from this site.");
  }

  if (!(await withinLimit(env.RL_PDF, `pdf:${clientKey(request)}`))) {
    return tooManyRequests(RL_PERIOD_SECONDS);
  }

  const rangeHeader = request.method === "GET" ? request.headers.get("Range") : null;
  const ifNoneMatch = request.headers.get("If-None-Match");

  // Plain GET (the common first request): a single R2 read.
  if (request.method === "GET" && !rangeHeader && !ifNoneMatch) return fullGet(env, pdf, cfg);

  // HEAD, ranges and revalidation need the size/ETag first.
  const head = await env.PDFS.head(pdf.key);
  if (!head) return jsonError(404, "not_found");

  if (etagMatches(ifNoneMatch, head.httpEtag)) return notModified(head, pdf, cfg);

  if (request.method === "HEAD") {
    const headers = baseHeaders(head, pdf, cfg);
    headers.set("Content-Length", String(head.size));
    return new Response(null, { status: 200, headers });
  }

  if (!rangeHeader || !ifRangeAllows(request.headers.get("If-Range"), head.httpEtag, head.uploaded)) {
    return fullGet(env, pdf, cfg);
  }

  const range = parseRange(rangeHeader, head.size);
  if (range.kind === "none") return fullGet(env, pdf, cfg);
  if (range.kind === "unsatisfiable") {
    const headers = baseHeaders(head, pdf, cfg);
    headers.set("Content-Range", `bytes */${head.size}`);
    headers.set("Content-Type", "text/plain; charset=utf-8");
    headers.delete("Content-Disposition");
    return new Response("Range not satisfiable\n", { status: 416, headers });
  }

  const length = range.end - range.start + 1;
  const object = await env.PDFS.get(pdf.key, {
    range: { offset: range.start, length },
    onlyIf: { etagMatches: head.etag },
  });
  if (!object) return jsonError(404, "not_found");
  // The object changed between HEAD and GET: send the new file whole.
  if (!("body" in object)) return fullGet(env, pdf, cfg);

  const headers = baseHeaders(object, pdf, cfg);
  headers.set("Content-Range", `bytes ${range.start}-${range.end}/${object.size}`);
  headers.set("Content-Length", String(length));
  return new Response(object.body, { status: 206, headers });
}
