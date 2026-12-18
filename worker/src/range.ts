/**
 * HTTP Range parsing (RFC 9110 §14), single byte ranges only.
 *
 * pdf.js asks for one range at a time. Anything we do not serve as a single
 * range (other units, several ranges, malformed syntax) is ignored and the
 * whole file is sent with 200, which the RFC allows.
 */

export type RangeResult =
  | { kind: "none" }
  | { kind: "partial"; start: number; end: number }
  | { kind: "unsatisfiable" };

const SPEC_RE = /^(\d{0,15})-(\d{0,15})$/;

export function parseRange(header: string | null, size: number): RangeResult {
  if (!header) return { kind: "none" };
  const match = /^\s*bytes\s*=\s*(.*?)\s*$/i.exec(header);
  if (!match) return { kind: "none" };
  const spec = match[1];
  if (spec.includes(",")) return { kind: "none" };

  const parts = SPEC_RE.exec(spec.replace(/\s+/g, ""));
  if (!parts) return { kind: "none" };
  const [, first, last] = parts;
  if (first === "" && last === "") return { kind: "none" };

  if (first === "") {
    const suffix = Number(last);
    if (suffix === 0 || size === 0) return { kind: "unsatisfiable" };
    return { kind: "partial", start: Math.max(0, size - suffix), end: size - 1 };
  }

  const start = Number(first);
  // last-pos < first-pos is invalid syntax: ignore the header.
  if (last !== "" && Number(last) < start) return { kind: "none" };
  if (start >= size) return { kind: "unsatisfiable" };
  const end = last === "" ? size - 1 : Math.min(Number(last), size - 1);
  return { kind: "partial", start, end };
}

/** Strips a weak-validator prefix for weak comparison (If-None-Match). */
function opaque(tag: string): string {
  return tag.trim().replace(/^W\//, "");
}

/** If-None-Match: true when the client's copy is current (send 304). */
export function etagMatches(ifNoneMatch: string | null, etag: string): boolean {
  if (!ifNoneMatch) return false;
  if (ifNoneMatch.trim() === "*") return true;
  const current = opaque(etag);
  return ifNoneMatch.split(",").some((candidate) => opaque(candidate) === current);
}

/**
 * If-Range: the Range header only applies when the validator still matches
 * (strong comparison for entity tags, exact date for Last-Modified).
 */
export function ifRangeAllows(ifRange: string | null, etag: string, lastModified: Date): boolean {
  if (!ifRange) return true;
  const value = ifRange.trim();
  if (value.startsWith('"') || value.startsWith("W/")) {
    return !value.startsWith("W/") && value === etag;
  }
  const date = Date.parse(value);
  return !Number.isNaN(date) && Math.floor(lastModified.getTime() / 1000) === Math.floor(date / 1000);
}
