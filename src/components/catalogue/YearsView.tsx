import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useI18n } from "../../i18n/context";
import type { CatalogueIndex, Piece } from "../../lib/catalogue";
import { editionLabel, issuePath, issuesForYear } from "../../lib/issues";
import type { Matcher } from "../../lib/phonetic";
import { inYears, pieceLink, type Filters } from "./shared";

type Props = {
  index: CatalogueIndex;
  filters: Filters;
  matcher: Matcher;
  backTo: string;
};

type YearBlock =
  | { kind: "year"; year: number; editions: { id: string; pieces: Piece[] }[]; pieces: number }
  | { kind: "gap"; from: number; to: number };

export function YearsView({ index, filters, matcher, backTo }: Props) {
  const { lang, t, fmt } = useI18n();
  const [open, setOpen] = useState<Set<number>>(new Set());
  const filtering = !!matcher || filters.show !== "all" || filters.kind !== null;

  const keep = useMemo(() => {
    return (p: Piece) => {
      const series = p.series ? index.seriesById.get(p.series) : undefined;
      if (filters.kind && series?.kind !== filters.kind) return false;
      if (filters.show === "series" && !series) return false;
      if (filters.show === "named" && p.authors.length === 0) return false;
      if (filters.show === "individual" && !p.individual) return false;
      if (matcher) {
        const names = p.authors.map((id) => index.authorById.get(id)?.name);
        if (!matcher([p.title, series?.name, series?.gloss, ...names])) return false;
      }
      return true;
    };
  }, [index, filters.kind, filters.show, matcher]);

  const blocks = useMemo(() => {
    const out: YearBlock[] = [];
    const years = index.years.filter((y) => inYears(y, filters));
    if (filters.sort === "newest") years.reverse();
    for (const year of years) {
      const editions = issuesForYear(year);
      if (editions.length === 0) {
        if (filtering) continue;
        const prev = out[out.length - 1];
        if (prev?.kind === "gap" && (prev.to === year - 1 || prev.from === year + 1)) {
          prev.from = Math.min(prev.from, year);
          prev.to = Math.max(prev.to, year);
        } else {
          out.push({ kind: "gap", from: year, to: year });
        }
        continue;
      }
      const list = editions.map((issue) => ({
        id: issue.id,
        pieces: (index.piecesByEdition.get(issue.id) ?? []).filter(keep),
      }));
      const pieces = list.reduce((n, e) => n + e.pieces.length, 0);
      if (filtering && pieces === 0) continue;
      out.push({ kind: "year", year, editions: filtering ? list.filter((e) => e.pieces.length) : list, pieces });
    }
    return out;
  }, [index, filters, keep, filtering]);

  function toggle(year: number) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(year)) next.delete(year);
      else next.add(year);
      return next;
    });
  }

  function pieceRow(p: Piece) {
    const series = p.series ? index.seriesById.get(p.series) : undefined;
    const title = p.title ?? series?.name ?? t.catalogue.titleNotShown;
    const authors = p.authors.map((id) => index.authorById.get(id)?.name).filter(Boolean) as string[];
    const link = pieceLink(p);
    const body = (
      <>
        <span className="entry-page is-lead">{fmt(t.catalogue.page, p.page)}</span>
        <span className="entry-main">
          <span className={`entry-title${p.title ? "" : " is-fallback"}`} lang={p.title || series ? "te" : undefined}>
            {title}
            {p.part !== undefined ? <span className="entry-part"> · {fmt(t.catalogue.part, p.part)}</span> : null}
          </span>
          <span className="entry-tags">
            {series && p.title ? (
              <span className="entry-tag" lang="te">
                {series.name}
              </span>
            ) : null}
            {authors.length ? (
              <span className="entry-tag is-author" lang="te">
                {authors.join(", ")}
              </span>
            ) : p.individual ? (
              <span className="entry-tag is-individual">{t.catalogue.individual}</span>
            ) : null}
          </span>
        </span>
      </>
    );
    return (
      <li key={p.ref} className="entry">
        {link ? (
          <Link
            className="entry-link is-piece"
            to={link}
            state={{ back: backTo, from: "catalogue" }}
            aria-label={fmt(t.catalogue.openAt, title, editionLabel(p.edition, lang), p.page)}
          >
            {body}
          </Link>
        ) : (
          <div className="entry-link is-piece">{body}</div>
        )}
      </li>
    );
  }

  if (blocks.length === 0) return <p className="muted catalogue-none">{t.catalogue.none}</p>;

  return (
    <div className="year-blocks">
      {blocks.map((block) => {
        if (block.kind === "gap") {
          const label = block.from === block.to ? String(block.from) : `${block.from}–${block.to}`;
          return (
            <p key={`gap-${block.from}`} className="year-gap">
              {fmt(t.catalogue.notArchived, label)}
            </p>
          );
        }
        const isOpen = filtering || open.has(block.year);
        const panelId = `year-panel-${block.year}`;
        return (
          <section key={block.year} className={`year-block${isOpen ? " is-open" : ""}`}>
            <h3 className="year-block-head">
              <button
                type="button"
                className="year-toggle"
                aria-expanded={isOpen}
                aria-controls={panelId}
                disabled={filtering}
                onClick={() => toggle(block.year)}
              >
                <span className="year-toggle-year">{block.year}</span>
                <span className="year-toggle-meta">
                  {fmt(t.catalogue.yearSummary, block.editions.length, block.pieces)}
                </span>
                <span className="year-toggle-icon" aria-hidden="true">
                  {isOpen ? "−" : "+"}
                </span>
              </button>
            </h3>
            {isOpen ? (
              <div className="year-panel" id={panelId}>
                {block.editions.map(({ id, pieces }) => {
                  const issue = issuesForYear(block.year).find((i) => i.id === id);
                  return (
                    <div key={id} className="edition-block">
                      <div className="edition-head">
                        <h4>{editionLabel(id, lang)}</h4>
                        {issue ? (
                          <Link className="inline-link" to={issuePath(issue)} state={{ back: backTo, from: "catalogue" }}>
                            {t.catalogue.openEdition}
                          </Link>
                        ) : null}
                      </div>
                      {pieces.length ? (
                        <ol className="entry-list">{pieces.map(pieceRow)}</ol>
                      ) : (
                        <p className="muted edition-empty">{t.catalogue.noPieces}</p>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}
