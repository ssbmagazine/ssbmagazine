import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useI18n } from "../../i18n/context";
import { isProtectedSeries, type CatalogueEntry, type CatalogueIndex, type Series } from "../../lib/catalogue";
import type { Matcher } from "../../lib/phonetic";
import {
  compareText,
  EntryList,
  hasYearRange,
  inYears,
  isRunning,
  pieceLink,
  seriesTitle,
  spanYears,
  type Filters,
} from "./shared";
import { YearStrip } from "./YearStrip";

type Props = {
  index: CatalogueIndex;
  filters: Filters;
  matcher: Matcher;
  /** Series to open and scroll to (from ?open=). */
  openId: string | null;
  backTo: string;
};

type Row = {
  series: Series;
  /** Entries in the year range (and matching the text, when only entries match). */
  entries: CatalogueEntry[];
  /** The text matched entries, not the series itself. */
  entryMatch: boolean;
};

export function SeriesView({ index, filters, matcher, openId, backTo }: Props) {
  const { lang, t, fmt } = useI18n();
  const [open, setOpen] = useState<Set<string>>(() => new Set(openId ? [openId] : []));
  const [showAll, setShowAll] = useState<Set<string>>(new Set());
  const scrolled = useRef<string | null>(null);

  const rows = useMemo(() => {
    const out: Row[] = [];
    for (const series of index.data.series) {
      if (filters.kind && series.kind !== filters.kind) continue;
      let entries = series.entries.filter((e) => inYears(e.year, filters));
      if (entries.length === 0) continue;
      let entryMatch = false;
      if (matcher && !matcher([series.name, series.gloss, series.id.replace(/-/g, " ")])) {
        if (isProtectedSeries(series)) continue;
        entries = entries.filter((e) => matcher([e.title]));
        if (entries.length === 0) continue;
        entryMatch = true;
      }
      out.push({ series, entries, entryMatch });
    }
    const cmp = compareText(lang);
    const name = (s: Series) => seriesTitle(s, lang).main;
    const count = (r: Row) => (hasYearRange(filters) || r.entryMatch ? r.entries.length : r.series.count);
    const last = (r: Row) => r.entries[r.entries.length - 1];
    out.sort((a, b) => {
      switch (filters.sort) {
        case "az":
          return cmp(name(a.series), name(b.series));
        case "recent":
          return (
            b.series.last.localeCompare(a.series.last) ||
            last(b).year - last(a).year ||
            count(b) - count(a)
          );
        case "span": {
          const [af, al] = spanYears(a.series.first, a.series.last);
          const [bf, bl] = spanYears(b.series.first, b.series.last);
          return bl - bf - (al - af) || count(b) - count(a);
        }
        default:
          return count(b) - count(a) || cmp(name(a.series), name(b.series));
      }
    });
    return out;
  }, [index, filters, matcher, lang]);

  // Open and scroll to a linked series once.
  useEffect(() => {
    if (!openId || scrolled.current === openId) return;
    scrolled.current = openId;
    setOpen((prev) => new Set(prev).add(openId));
    requestAnimationFrame(() =>
      document.getElementById(`series-${openId}`)?.scrollIntoView({ behavior: "smooth", block: "start" }),
    );
  }, [openId]);

  function toggle(set: Set<string>, id: string, update: (next: Set<string>) => void) {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    update(next);
  }

  if (rows.length === 0) return <p className="muted catalogue-none">{t.catalogue.none}</p>;

  return (
    <>
      <p className="catalogue-count">{fmt(t.catalogue.matches, rows.length, index.data.series.length)}</p>
      <ul className="card-list">
        {rows.map(({ series, entries, entryMatch }) => {
          const { main, sub } = seriesTitle(series, lang);
          const [first, last] = spanYears(series.first, series.last);
          const isOpen = open.has(series.id);
          const protectedSeries = isProtectedSeries(series);
          const running = isRunning(series.last, index);
          // The last three distinct titles (a piece in two parts repeats its title).
          const recent: CatalogueEntry[] = [];
          if (!protectedSeries) {
            for (let i = series.entries.length - 1; i >= 0 && recent.length < 3; i--) {
              const e = series.entries[i];
              if (e.title && !recent.some((r) => r.title === e.title)) recent.push(e);
            }
          }
          const authorCounts = new Map<string, number>();
          for (const e of series.entries) for (const a of e.authors ?? []) authorCounts.set(a, (authorCounts.get(a) ?? 0) + 1);
          const writers = [...authorCounts.entries()]
            .filter(([id]) => index.authorById.has(id))
            .sort((a, b) => b[1] - a[1]);
          const firstEntry = series.entries[0];
          const lastEntry = series.entries[series.entries.length - 1];
          const listed = entryMatch && !showAll.has(series.id) ? entries : series.entries.filter((e) => inYears(e.year, filters));
          const filtered = hasYearRange(filters) || entryMatch;
          const listId = `series-list-${series.id}`;
          return (
            <li key={series.id} id={`series-${series.id}`} className={`cat-card${isOpen ? " is-open" : ""}`}>
              <div className="cat-card-head">
                <div className="cat-badges">
                  <span className="cat-badge">{t.catalogue[`kind_${series.kind}`]}</span>
                  {series.audience && protectedSeries ? (
                    <span className="cat-badge is-quiet">
                      {series.audience === "children" ? t.catalogue.audience_children : t.catalogue.audience_readers}
                    </span>
                  ) : null}
                  <span className={`cat-status${running ? " is-running" : ""}`}>
                    {running ? t.catalogue.running : fmt(t.catalogue.lastSeen, last)}
                  </span>
                </div>
                <h3 className="cat-name" lang={main === series.name ? "te" : "en"}>
                  {main}
                </h3>
                {sub ? (
                  <p className="cat-sub" lang={sub === series.name ? "te" : "en"}>
                    {sub}
                  </p>
                ) : null}
                <p className="cat-meta">
                  <span>{fmt(t.catalogue.span, first, last)}</span>
                  <span>{fmt(t.catalogue.instalmentsIn, series.count, series.editions)}</span>
                  {filtered ? <span className="cat-meta-hit">{fmt(t.catalogue.matches, entries.length, series.count)}</span> : null}
                </p>
                <YearStrip
                  years={index.years}
                  counts={index.seriesYears.get(series.id)}
                  archived={index.archivedPerYear}
                  cellTitle={(year, count, inArchive) =>
                    inArchive || count
                      ? fmt(t.catalogue.yearCell, year, fmt(t.catalogue.instalments, count))
                      : fmt(t.catalogue.yearCellNotArchived, year)
                  }
                  className="is-mini"
                />
              </div>

              {recent.length > 0 ? (
                <div className="cat-recent">
                  <span className="cat-recent-label">{t.catalogue.recent}</span>
                  <ul lang="te">
                    {recent.map((e) => (
                      <li key={e.ref}>{e.title}</li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {writers.length > 0 ? (
                <p className="cat-writers">
                  <span className="cat-recent-label">{t.catalogue.writtenBy}</span>{" "}
                  <span lang="te">
                    {writers.map(([id, n]) => `${index.authorById.get(id)?.name} (${n})`).join(" · ")}
                  </span>
                </p>
              ) : null}

              <div className="cat-actions">
                <button
                  type="button"
                  className="btn cat-toggle"
                  aria-expanded={isOpen}
                  aria-controls={listId}
                  onClick={() => toggle(open, series.id, setOpen)}
                >
                  {isOpen
                    ? t.catalogue.hideInstalments
                    : filtered
                      ? fmt(t.catalogue.showMatching, entries.length)
                      : fmt(t.catalogue.showInstalments, series.count)}
                </button>
                {pieceLink(firstEntry) ? (
                  <Link
                    className="inline-link"
                    to={pieceLink(firstEntry) as string}
                    state={{ back: backTo, from: "catalogue" }}
                  >
                    {t.catalogue.readFirst}
                  </Link>
                ) : null}
                {lastEntry !== firstEntry && pieceLink(lastEntry) ? (
                  <Link
                    className="inline-link"
                    to={pieceLink(lastEntry) as string}
                    state={{ back: backTo, from: "catalogue" }}
                  >
                    {t.catalogue.readLatest}
                  </Link>
                ) : null}
              </div>

              {isOpen ? (
                <div className="cat-entries" id={listId}>
                  {protectedSeries ? <p className="cat-note">{t.catalogue.protectedNote}</p> : null}
                  <EntryList
                    entries={listed}
                    fallback={() => series.name}
                    noteFor={
                      writers.length > 1
                        ? (e) => (e.authors ?? []).map((id) => index.authorById.get(id)?.name).filter(Boolean).join(", ") || null
                        : undefined
                    }
                    backTo={backTo}
                  />
                  {entryMatch && !showAll.has(series.id) ? (
                    <button
                      type="button"
                      className="text-btn"
                      onClick={() => toggle(showAll, series.id, setShowAll)}
                    >
                      {t.catalogue.showEveryInstalment}
                    </button>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </>
  );
}
