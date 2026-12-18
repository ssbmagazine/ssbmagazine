/** Small response helpers shared by the route handlers. */

export function json(body: unknown, status = 200, headers: HeadersInit = {}): Response {
  const out = new Headers(headers);
  out.set("Content-Type", "application/json; charset=utf-8");
  if (!out.has("Cache-Control")) out.set("Cache-Control", "no-store");
  return new Response(JSON.stringify(body), { status, headers: out });
}

export function jsonError(
  status: number,
  error: string,
  detail?: string,
  headers: HeadersInit = {},
): Response {
  return json(detail ? { error, detail } : { error }, status, headers);
}

export function methodNotAllowed(allow: string): Response {
  return jsonError(405, "method_not_allowed", undefined, { Allow: allow });
}

export function tooManyRequests(periodSeconds: number): Response {
  return jsonError(429, "rate_limited", "Too many requests; try again shortly.", {
    "Retry-After": String(periodSeconds),
  });
}

/**
 * Rate-limit key for the caller. Cloudflare sets CF-Connecting-IP at the
 * edge (clients cannot override it there); local dev has no such header.
 */
export function clientKey(request: Request): string {
  return request.headers.get("CF-Connecting-IP") ?? "local";
}

/**
 * Consults a Workers Rate Limiting binding. Fails open: a missing binding
 * (local tools without support, or a plan without it) or a binding error
 * never blocks a reader.
 */
export async function withinLimit(
  limiter: RateLimit | undefined,
  key: string,
  delta = 1,
): Promise<boolean> {
  if (!limiter) return true;
  try {
    const { success } = await limiter.limit(delta === 1 ? { key } : { key, delta });
    return success;
  } catch (err) {
    console.warn(`rate limiter unavailable (${errorClass(err)}); allowing request`);
    return true;
  }
}

/**
 * A coarse class of an error, for logs. Error messages are never logged:
 * D1 and FTS5 messages can echo the reader's query text.
 */
export function errorClass(err: unknown): string {
  const message = String(err instanceof Error ? err.message : err);
  if (/no such (table|column|tokenizer)/i.test(message)) return "schema";
  if (/fts5|syntax error|malformed/i.test(message)) return "query";
  if (/limit|exceeded|quota|too many/i.test(message)) return "limit";
  if (/timed? ?out|abort/i.test(message)) return "timeout";
  if (/network|connect|unavailable|reset|overloaded/i.test(message)) return "unavailable";
  return err instanceof Error ? err.name.replace(/[^A-Za-z]/g, "").slice(0, 40) || "Error" : "unknown";
}
