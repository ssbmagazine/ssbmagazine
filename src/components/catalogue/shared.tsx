import { Link } from "react-router-dom";
import { useI18n } from "../../i18n/context";
import type { CatalogueEntry, CatalogueIndex, Series, SeriesKind } from "../../lib/catalogue";
import { articlePath, editionLabel, readerLink } from "../../lib/issues";
import type { Lang } from "../../types";

export type Tab = "series" | "authors" | "years" | "overview";
export const TABS: Tab[] = ["series", "authors", "years", "overview"];
export const KINDS: SeriesKind[] = ["series", "column", "serial story"];

export type SortKey = "az" | "count" | "recent" | "span" | "newest" | "oldest";

export const SORTS: Record<Tab, SortKey[]> = {
  series: ["count", "az", "recent", "span"],
  authors: ["count", "az", "recent"],
  years: ["newest", "oldest"],
  overview: ["count", "az", "recent", "span"],
};

export type Show = "all" | "series" | "named" | "individual";
export const SHOWS: Show[] = ["all", "series", "named", "individual"];

/** Filters shared by the views (from the page URL). */
export type Filters = {
  q: string;
  kind: SeriesKind | null;
  from: number | null;
  to: number | null;
  sort: SortKey;
  show: Show;
};

export function inYears(year: number, f: Pick<Filters, "from" | "to">): boolean {
  return (f.from === null || year >= f.from) && (f.to === null || year <= f.to);
}

export function hasYearRange(f: Pick<Filters, "from" | "to">): boolean {
  return f.from !== null || f.to !== null;
}

/** Edition label without its year, for rows grouped under a year heading. */
export function monthLabel(edition: string, year: number, lang: Lang): string {
  return editionLabel(edition, lang).replace(new RegExp(`\\s*${year}$`), "") || String(year);
}

export function groupByYear<T extends { year: number }>(items: readonly T[]): [number, T[]][] {
  const out: [number, T[]][] = [];
  for (const item of items) {
    const last = out[out.length - 1];
    if (last && last[0] === item.year) last[1].push(item);
    else out.push([item.year, [item]]);
  }
  return out;
}

export function spanYears(first: string, last: string): [number, number] {
  return [Number(first.slice(0, 4)), Number(last.slice(0, 4))];
}

/** Series name for the current language: the Telugu name, with the English gloss in English. */
export function seriesTitle(series: Series, lang: Lang): { main: string; sub: string | null } {
  if (lang === "en" && series.gloss) return { main: series.gloss, sub: series.name };
  return { main: series.name, sub: series.gloss ?? null };
}

export function compareText(lang: Lang) {
  const collator = new Intl.Collator(lang === "te" ? "te" : "en", { sensitivity: "base" });
  return (a: string, b: string) => collator.compare(a, b);
}

/** Running: seen in the last year of the archive or the one before. */
export function isRunning(last: string, index: CatalogueIndex): boolean {
  return Number(last.slice(0, 4)) >= index.latestYear - 1;
}

/** Where a catalogued piece opens: its article page when the text is on the site, else the edition at its page. */
export function pieceLink(entry: { aid?: string; edition: string; page: number }): string | null {
  return entry.aid ? articlePath(entry.aid) : readerLink(entry.edition, entry.page);
}

type EntryRowProps = {
  entry: CatalogueEntry;
  /** Shown when the entry has no title of its own (series name, or withheld). */
  fallback: string;
  /** Muted extra line (author, series). */
  note?: string | null;
  backTo: string;
  showYear?: boolean;
};

/** One piece: edition, title, page; the whole row opens the reader at that page. */
export function EntryRow({ entry, fallback, note, backTo, showYear }: EntryRowProps) {
  const { lang, t, fmt } = useI18n();
  const link = pieceLink(entry);
  const when = showYear ? editionLabel(entry.edition, lang) : monthLabel(entry.edition, entry.year, lang);
  const title = entry.title ?? fallback;
  const part = entry.part !== undefined ? fmt(t.catalogue.part, entry.part) : null;
  const body = (
    <>
      <span className="entry-when">{when}</span>
      <span className="entry-main">
        <span className={`entry-title${entry.title ? "" : " is-fallback"}`} lang="te">
          {title}
          {part ? <span className="entry-part"> · {part}</span> : null}
        </span>
        {note ? <span className="entry-note">{note}</span> : null}
      </span>
      <span className="entry-page">{fmt(t.catalogue.page, entry.page)}</span>
    </>
  );
  return (
    <li className="entry">
      {link ? (
        <Link
          className="entry-link"
          to={link}
          state={{ back: backTo, from: "catalogue" }}
          aria-label={fmt(t.catalogue.openAt, title, editionLabel(entry.edition, lang), entry.page)}
        >
          {body}
        </Link>
      ) : (
        <div className="entry-link">{body}</div>
      )}
    </li>
  );
}

/** Entries grouped under year headings. */
export function EntryList({
  entries,
  fallback,
  noteFor,
  backTo,
}: {
  entries: readonly CatalogueEntry[];
  fallback: (entry: CatalogueEntry) => string;
  noteFor?: (entry: CatalogueEntry) => string | null;
  backTo: string;
}) {
  return (
    <div className="entry-years">
      {groupByYear(entries).map(([year, list]) => (
        <section key={year} className="entry-year">
          <h4 className="entry-year-head">{year}</h4>
          <ol className="entry-list">
            {list.map((entry) => (
              <EntryRow
                key={entry.ref}
                entry={entry}
                fallback={fallback(entry)}
                note={noteFor?.(entry)}
                backTo={backTo}
              />
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}
