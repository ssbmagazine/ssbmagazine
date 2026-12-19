import { useMemo, useState } from "react";
import { useI18n } from "../../i18n/context";
import type { Author, CatalogueIndex } from "../../lib/catalogue";
import type { Matcher } from "../../lib/phonetic";
import { compareText, EntryList, hasYearRange, inYears, isRunning, spanYears, type Filters } from "./shared";
import { YearStrip } from "./YearStrip";

type Props = {
  index: CatalogueIndex;
  filters: Filters;
  matcher: Matcher;
  openId: string | null;
  backTo: string;
  /** Switches to the By year view with only individual contributions. */
  onBrowseIndividual: () => void;
  /** Opens a series in the Series view. */
  onOpenSeries: (id: string) => void;
};

const ROLES = ["written", "presented", "collected", "compiled", "translated", "illustrated"] as const;
type Role = (typeof ROLES)[number];

export function AuthorsView({ index, filters, matcher, openId, backTo, onBrowseIndividual, onOpenSeries }: Props) {
  const { lang, t, fmt } = useI18n();
  const [open, setOpen] = useState<Set<string>>(() => new Set(openId ? [openId] : []));

  const seriesName = (id: string | undefined) => (id ? index.seriesById.get(id)?.name : undefined);

  const rows = useMemo(() => {
    const out: { author: Author; entries: Author["entries"]; entryMatch: boolean }[] = [];
    for (const author of index.data.authors) {
      let entries = author.entries.filter((e) => inYears(e.year, filters));
      if (entries.length === 0) continue;
      let entryMatch = false;
      if (matcher && !matcher([author.name, author.gloss, author.place, ...(author.aliases ?? [])])) {
        entries = entries.filter((e) => matcher([e.title, seriesName(e.series), index.seriesById.get(e.series ?? "")?.gloss]));
        if (entries.length === 0) continue;
        entryMatch = true;
      }
      out.push({ author, entries, entryMatch });
    }
    const cmp = compareText("te");
    out.sort((a, b) => {
      if (filters.sort === "az") return cmp(a.author.name, b.author.name);
      if (filters.sort === "recent") return b.author.last.localeCompare(a.author.last) || b.entries.length - a.entries.length;
      return b.entries.length - a.entries.length || cmp(a.author.name, b.author.name);
    });
    return out;
    // seriesName reads index only.
  }, [index, filters, matcher]);

  const individual = index.data.contributions[0];
  const individualYears = useMemo(() => {
    const m = new Map<number, number>();
    for (const e of individual?.entries ?? []) m.set(e.year, (m.get(e.year) ?? 0) + 1);
    return m;
  }, [individual]);

  function toggle(id: string) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const strip = (counts: ReadonlyMap<number, number> | undefined) => (
    <YearStrip
      years={index.years}
      counts={counts}
      archived={index.archivedPerYear}
      cellTitle={(year, count, inArchive) =>
        inArchive || count
          ? fmt(t.catalogue.yearCell, year, fmt(t.catalogue.pieces, count))
          : fmt(t.catalogue.yearCellNotArchived, year)
      }
      className="is-mini"
    />
  );

  return (
    <>
      <div className="cat-note-box">
        <p>{t.catalogue.authorsNote}</p>
        <button type="button" className="btn" onClick={onBrowseIndividual}>
          {t.catalogue.browseIndividual} →
        </button>
      </div>

      {rows.length === 0 ? <p className="muted catalogue-none">{t.catalogue.none}</p> : null}
      {rows.length > 0 ? (
        <p className="catalogue-count">{fmt(t.catalogue.matches, rows.length, index.data.authors.length)}</p>
      ) : null}

      <ul className="card-list">
        {rows.map(({ author, entries, entryMatch }) => {
          const [first, last] = spanYears(author.first, author.last);
          const isOpen = open.has(author.id);
          const listId = `author-list-${author.id}`;
          const roles = (author.roles ?? []).filter((r): r is Role => (ROLES as readonly string[]).includes(r));
          const series = [...new Set(author.entries.map((e) => e.series).filter((s): s is string => !!s))];
          const filtered = hasYearRange(filters) || entryMatch;
          return (
            <li key={author.id} id={`author-${author.id}`} className={`cat-card${isOpen ? " is-open" : ""}`}>
              <div className="cat-card-head">
                <div className="cat-badges">
                  {roles.map((role) => (
                    <span key={role} className="cat-badge">
                      {t.catalogue[`role_${role}`]}
                    </span>
                  ))}
                  <span className={`cat-status${isRunning(author.last, index) ? " is-running" : ""}`}>
                    {fmt(t.catalogue.span, first, last)}
                  </span>
                </div>
                <h3 className="cat-name" lang="te">
                  {author.name}
                </h3>
                {author.gloss && lang === "en" ? <p className="cat-sub">{author.gloss}</p> : null}
                {author.place ? (
                  <p className="cat-sub" lang="te">
                    {author.place}
                  </p>
                ) : null}
                <p className="cat-meta">
                  <span>{fmt(t.catalogue.pieces, author.count)}</span>
                  <span>{fmt(t.catalogue.editions, author.editions)}</span>
                  {filtered ? (
                    <span className="cat-meta-hit">{fmt(t.catalogue.matches, entries.length, author.count)}</span>
                  ) : null}
                </p>
                {strip(index.authorYears.get(author.id))}
              </div>

              {series.length > 0 ? (
                <p className="cat-writers">
                  <span className="cat-recent-label">{t.catalogue.seriesWritten}</span>{" "}
                  {series.map((id, i) => (
                    <span key={id}>
                      {i > 0 ? " · " : null}
                      <button type="button" className="text-btn" lang="te" onClick={() => onOpenSeries(id)}>
                        {seriesName(id) ?? id}
                      </button>
                    </span>
                  ))}
                </p>
              ) : null}

              <div className="cat-actions">
                <button
                  type="button"
                  className="btn cat-toggle"
                  aria-expanded={isOpen}
                  aria-controls={listId}
                  onClick={() => toggle(author.id)}
                >
                  {isOpen
                    ? t.catalogue.hideInstalments
                    : filtered
                      ? fmt(t.catalogue.showMatching, entries.length)
                      : fmt(t.catalogue.showPieces, author.count)}
                </button>
              </div>

              {isOpen ? (
                <div className="cat-entries" id={listId}>
                  <EntryList
                    entries={entries}
                    fallback={(e) => seriesName(e.series) ?? t.catalogue.titleNotShown}
                    noteFor={(e) => {
                      const parts: string[] = [];
                      if (e.title && e.series) parts.push(seriesName(e.series) ?? "");
                      if (e.role && (ROLES as readonly string[]).includes(e.role)) {
                        parts.push(t.catalogue[`role_${e.role as Role}`]);
                      }
                      return parts.filter(Boolean).join(" · ") || null;
                    }}
                    backTo={backTo}
                  />
                </div>
              ) : null}
            </li>
          );
        })}

        {individual && !matcher ? (
          <li className="cat-card is-individual">
            <div className="cat-card-head">
              <div className="cat-badges">
                <span className="cat-status">{fmt(t.catalogue.span, individual.first.slice(0, 4), individual.last.slice(0, 4))}</span>
              </div>
              <h3 className="cat-name">{t.catalogue.individualTitle}</h3>
              <p className="cat-sub">{t.catalogue.individualText}</p>
              <p className="cat-meta">
                <span>{fmt(t.catalogue.pieces, individual.count)}</span>
                <span>{fmt(t.catalogue.editions, individual.editions)}</span>
              </p>
              {strip(individualYears)}
            </div>
            <div className="cat-actions">
              <button type="button" className="btn cat-toggle" onClick={onBrowseIndividual}>
                {t.catalogue.browseIndividual} →
              </button>
            </div>
          </li>
        ) : null}
      </ul>
    </>
  );
}
