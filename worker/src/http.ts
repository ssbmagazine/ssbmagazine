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
 * Rate-limit key for the caller: the IPv4 address, or the /64 network of an
 * IPv6 address (ipPrefix). One subscriber usually holds a whole IPv6 /64, so
 * a key on the full address could be dodged by rotating through it.
 * Cloudflare sets CF-Connecting-IP at the edge (clients cannot override it
 * there); local dev has no such header.
 */
export function clientKey(request: Request): string {
  const ip = request.headers.get("CF-Connecting-IP");
  return ip ? ipPrefix(ip) : "local";
}

/**
 * An IPv4 address as it is (an IPv4-mapped IPv6 address as its IPv4
 * address); an IPv6 address as its first four hextets, the /64
 * ("2001:db8:1:2::/64"). Anything else is returned unchanged.
 */
export function ipPrefix(ip: string): string {
  const addr = ip.trim().toLowerCase().split("%")[0];
  if (!addr.includes(":")) return addr;
  const mapped = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/.exec(addr);
  if (mapped) return mapped[1];
  const halves = addr.split("::");
  if (halves.length > 2) return addr;
  const head = halves[0] ? halves[0].split(":") : [];
  const tail = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  // An embedded IPv4 address at the end takes two hextets.
  const tailGroups = tail.length + (tail.some((g) => g.includes(".")) ? 1 : 0);
  const zeros = halves.length === 2 ? 8 - head.length - tailGroups : 0;
  if (zeros < 0) return addr;
  const groups = [...head, ...Array<string>(zeros).fill("0"), ...tail].slice(0, 4);
  if (groups.length < 4 || !groups.every((g) => /^[0-9a-f]{1,4}$/.test(g))) return addr;
  return `${groups.map((g) => g.replace(/^0+(?=.)/, "")).join(":")}::/64`;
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
