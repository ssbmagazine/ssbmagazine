/**
 * Security headers and origin checks.
 *
 * This module has no imports and uses only erasable TypeScript, so
 * scripts/build-site.mjs can import it directly with Node's type stripping
 * to write the static-asset `_headers` file from the same definitions.
 */

/** Response classes that get different header sets. */
export type ResponseKind = "html" | "api" | "pdf" | "asset";

const ORIGIN_RE = /^https?:\/\/[a-z0-9.-]+(?::\d{1,5})?$/;

/**
 * Parses a space- or comma-separated list of origins. Entries that are not a
 * bare scheme://host[:port] origin are dropped, so a stray path, wildcard or
 * CSP keyword can never widen the policy.
 */
export function parseOriginList(value: string | undefined | null): string[] {
  if (!value) return [];
  const out: string[] = [];
  for (const raw of value.split(/[\s,]+/)) {
    let candidate = raw.trim().toLowerCase();
    // Strip trailing slashes without a regex (linear on any input).
    while (candidate.endsWith("/")) candidate = candidate.slice(0, -1);
    if (candidate && ORIGIN_RE.test(candidate) && !out.includes(candidate)) {
      out.push(candidate);
    }
  }
  return out;
}

export function frameAncestors(allowedOrigins: readonly string[]): string {
  return ["frame-ancestors 'self'", ...allowedOrigins].join(" ");
}

/**
 * Content-Security-Policy for the SPA documents.
 *
 * - script-src: own bundles plus the hashes of the inline scripts in
 *   index.html (theme bootstrap). 'wasm-unsafe-eval' lets pdf.js use its
 *   WebAssembly image decoders. No 'unsafe-eval': pdf.js detects that eval is
 *   blocked and falls back to its interpreter.
 * - style-src 'unsafe-inline': React/pdf.js position text and pages with
 *   inline styles.
 * - img-src data:/blob:: cover thumbnails rendered from a PDF page.
 * - worker-src 'self': the pdf.js worker bundle.
 */
export function spaContentSecurityPolicy(
  allowedOrigins: readonly string[],
  inlineScriptHashes: readonly string[] = [],
): string {
  return [
    "default-src 'self'",
    ["script-src 'self' 'wasm-unsafe-eval'", ...inlineScriptHashes.map((h) => `'${h}'`)].join(" "),
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "worker-src 'self'",
    "manifest-src 'self'",
    "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    frameAncestors(allowedOrigins),
  ].join("; ");
}

/** CSP for JSON responses: nothing may load, nothing may frame them. */
export const API_CSP = "default-src 'none'; frame-ancestors 'none'";

/**
 * CSP for PDFs: only frame-ancestors. Stricter directives break the built-in
 * PDF viewers of some browsers when a PDF is opened directly.
 */
export function pdfContentSecurityPolicy(allowedOrigins: readonly string[]): string {
  return frameAncestors(allowedOrigins);
}

export const PERMISSIONS_POLICY = [
  "camera=()",
  "microphone=()",
  "geolocation=()",
  "payment=()",
  "usb=()",
  "serial=()",
  "bluetooth=()",
  "hid=()",
  "midi=()",
].join(", ");

/** Headers every response carries. */
export function baseSecurityHeaders(): Record<string, string> {
  return {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": PERMISSIONS_POLICY,
    "Strict-Transport-Security": "max-age=31536000",
  };
}

/** Full header set for one kind of response. */
export function securityHeaders(
  kind: ResponseKind,
  allowedOrigins: readonly string[],
  inlineScriptHashes: readonly string[] = [],
): Record<string, string> {
  const headers = baseSecurityHeaders();
  switch (kind) {
    case "html":
      headers["Content-Security-Policy"] = spaContentSecurityPolicy(allowedOrigins, inlineScriptHashes);
      headers["Cross-Origin-Opener-Policy"] = "same-origin";
      if (allowedOrigins.length === 0) headers["X-Frame-Options"] = "SAMEORIGIN";
      break;
    case "api":
      headers["Content-Security-Policy"] = API_CSP;
      headers["Cross-Origin-Resource-Policy"] = "same-origin";
      headers["X-Robots-Tag"] = "noindex";
      break;
    case "pdf":
      headers["Content-Security-Policy"] = pdfContentSecurityPolicy(allowedOrigins);
      headers["Cross-Origin-Resource-Policy"] = "same-origin";
      break;
    case "asset":
      break;
  }
  return headers;
}

/**
 * Applies security headers to a response. Existing headers win for "asset"
 * responses (the asset store may already have applied `_headers`); for the
 * Worker's own responses ours always win.
 */
export function withSecurityHeaders(
  response: Response,
  kind: ResponseKind,
  allowedOrigins: readonly string[],
): Response {
  const out = new Response(response.body, response);
  const overwrite = kind !== "asset";
  // HTML passed through from the asset store without a CSP (no _headers):
  // use the SPA policy without inline-script hashes (the theme bootstrap
  // script is then blocked, which only affects the first paint's theme).
  const effective =
    kind === "asset" &&
    (out.headers.get("Content-Type") ?? "").startsWith("text/html") &&
    !out.headers.has("Content-Security-Policy")
      ? "html"
      : kind;
  for (const [name, value] of Object.entries(securityHeaders(effective, allowedOrigins))) {
    if (overwrite || !out.headers.has(name)) out.headers.set(name, value);
  }
  return out;
}

/** Where a request came from, as far as the browser tells us. */
export type RequestSource = "same" | "allowed" | "none" | "foreign";

function originOf(url: string): string | null {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
    return parsed.origin.toLowerCase();
  } catch {
    return null;
  }
}

/**
 * Classifies a request by its Origin, then Referer, then Sec-Fetch-Site
 * header. "none" means the browser sent nothing that names a page: a typed
 * URL, a bookmark, a link opened from an app, or a non-browser client.
 */
export function classifyRequestSource(
  request: Request,
  allowedOrigins: readonly string[],
): RequestSource {
  const self = new URL(request.url).origin.toLowerCase();
  const judge = (origin: string | null): RequestSource => {
    if (!origin) return "foreign";
    if (origin === self) return "same";
    return allowedOrigins.includes(origin) ? "allowed" : "foreign";
  };

  const origin = request.headers.get("Origin");
  if (origin) return origin === "null" ? "foreign" : judge(originOf(origin));

  const referer = request.headers.get("Referer");
  if (referer) return judge(originOf(referer));

  switch (request.headers.get("Sec-Fetch-Site")) {
    case "same-origin":
      return "same";
    case "same-site":
    case "cross-site":
      return "foreign";
    default:
      return "none";
  }
}

/** True when the browser is loading the URL as a top-level page. */
export function isNavigation(request: Request): boolean {
  const mode = request.headers.get("Sec-Fetch-Mode");
  if (mode) return mode === "navigate";
  return (request.headers.get("Accept") ?? "").includes("text/html");
}
