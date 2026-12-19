import catalog from "../data/issues.json";
import type { Issue, Lang } from "../types";

export const issues = catalog as Issue[];

export function assetUrl(path: string) {
  const base = import.meta.env.BASE_URL;
  const clean = path.replace(/^\//, "");
  return `${base}${clean}`;
}

/**
 * Edition PDF URL. When VITE_PDF_BASE is set, it is prepended to the PDF path:
 * the Worker build sets "/pdf/", so PDFs come from the private R2 bucket
 * through the Worker on the same origin (worker/scripts/build-site.mjs).
 * When unset (npm run dev), local web copies under public/issues-web/ are used.
 */
export function pdfUrl(path: string) {
  const clean = path.replace(/^\//, "");
  const pdfBase = (import.meta.env.VITE_PDF_BASE as string | undefined)?.trim();
  if (pdfBase) {
    const origin = pdfBase.endsWith("/") ? pdfBase : `${pdfBase}/`;
    return `${origin}${clean}`;
  }
  if (clean.startsWith("issues/")) {
    return assetUrl(clean.replace(/^issues\//, "issues-web/"));
  }
  return assetUrl(clean);
}

export function issuePath(issue: Issue) {
  return `/archive/${issue.year}/${issue.slug}`;
}

export function issueTitle(issue: Issue, lang: Lang) {
  return issue.title[lang];
}

export function sortedIssues(list = issues) {
  return [...list].sort((a, b) => {
    if (a.year !== b.year) return b.year - a.year;
    const am = a.month ?? 99;
    const bm = b.month ?? 99;
    if (am !== bm) return bm - am;
    return b.slug.localeCompare(a.slug);
  });
}

export function latestIssue() {
  return sortedIssues()[0] ?? null;
}

export function findIssue(year: string, slug: string) {
  return issues.find((issue) => String(issue.year) === year && issue.slug === slug) ?? null;
}

export function issueNeighbors(issue: Issue) {
  const chronological = [...issues].sort((a, b) => {
    if (a.year !== b.year) return a.year - b.year;
    const am = a.month ?? 99;
    const bm = b.month ?? 99;
    if (am !== bm) return am - bm;
    return a.slug.localeCompare(b.slug);
  });
  const index = chronological.findIndex((item) => item.id === issue.id);
  return {
    prev: index > 0 ? chronological[index - 1] : null,
    next: index >= 0 && index < chronological.length - 1 ? chronological[index + 1] : null,
  };
}

export function issuesForYear(year: number) {
  return [...issues]
    .filter((issue) => issue.year === year)
    .sort((a, b) => {
      const am = a.month ?? 99;
      const bm = b.month ?? 99;
      if (am !== bm) return am - bm;
      return a.slug.localeCompare(b.slug);
    });
}

export function yearsWithIssues() {
  return [...new Set(issues.map((issue) => issue.year))].sort((a, b) => b - a);
}

export function decadesWithIssues() {
  return [...new Set(yearsWithIssues().map((year) => Math.floor(year / 10) * 10))].sort(
    (a, b) => b - a,
  );
}

export function issuesByYear(decade: number | null) {
  const years = yearsWithIssues().filter((year) =>
    decade === null ? true : Math.floor(year / 10) * 10 === decade,
  );
  return years.map((year) => ({
    year,
    issues: issuesForYear(year),
  }));
}

export function lastPageKey(id: string) {
  return `ssb:lastPage:${id}`;
}

const issuesById = new Map(issues.map((issue) => [issue.id, issue]));

export function issueById(id: string) {
  return issuesById.get(id) ?? null;
}

/** "April 2002"; a special edition gets its year when its title has none. */
export function editionLabel(id: string, lang: Lang, fallbackYear?: number) {
  const issue = issuesById.get(id);
  if (!issue) return fallbackYear ? `${id} (${fallbackYear})` : id;
  const title = issueTitle(issue, lang);
  return /\d{4}/.test(title) ? title : `${title} ${issue.year}`;
}

/**
 * Reader link for an edition, opened at a page. `masterPage` is a page of the
 * master PDF (1-based), as the search API and the catalogue give it; the web
 * PDF may have jacket pages in front (pageOffset), which are added here. This
 * is the one place that turns a master page into a reader page.
 */
export function readerLink(id: string, masterPage?: number | null) {
  const issue = issuesById.get(id);
  if (!issue) return null;
  // Negative when leading master pages were left out (a partial jacket):
  // links to those pages land on the first page.
  const offset = Number.isInteger(issue.pageOffset) ? (issue.pageOffset as number) : 0;
  const page = masterPage && masterPage > 0 ? Math.max(1, masterPage + offset) : null;
  return page && page > 1 ? `${issuePath(issue)}?page=${page}` : issuePath(issue);
}

/** In-site article page (readable text, with a link to the original edition). */
export function articlePath(articleId: string) {
  return `/article/${encodeURIComponent(articleId)}`;
}
