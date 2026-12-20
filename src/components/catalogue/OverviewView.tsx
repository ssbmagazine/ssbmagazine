import { useMemo, useRef, useState, type PointerEvent } from "react";
import { useI18n } from "../../i18n/context";
import { isProtectedSeries, type CatalogueIndex, type Series } from "../../lib/catalogue";
import { issues } from "../../lib/issues";
import type { Matcher } from "../../lib/phonetic";
import { compareText, inYears, isRunning, KINDS, seriesTitle, spanYears, type Filters, type SortKey } from "./shared";
import { StripLegend, YearStrip } from "./YearStrip";

type Props = {
  index: CatalogueIndex;
  filters: Filters;
  matcher: Matcher;
  onOpenSeries: (id: string) => void;
  onSort: (sort: SortKey) => void;
};

type Tip = { x: number; y: number; text: string } | null;

export function OverviewView({ index, filters, matcher, onOpenSeries, onSort }: Props) {
  const { lang, t, fmt } = useI18n();
  const heatRef = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<Tip>(null);
  const series = index.data.series;

  const years = useMemo(() => index.years.filter((y) => inYears(y, filters)), [index, filters]);

  const stats = useMemo(() => {
    const inSeries = index.pieces.filter((p) => p.series).length;
    const individual = index.data.contributions.reduce((n, c) => n + c.count, 0);
    const first = index.years[0];
    return [
      { label: t.catalogue.statEditions, value: String(issues.length) },
      { label: t.catalogue.statSeries, value: String(series.length) },
      { label: t.catalogue.statInSeries, value: inSeries.toLocaleString("en-IN") },
      { label: t.catalogue.statAuthors, value: String(index.data.authors.length) },
      { label: t.catalogue.statIndividual, value: individual.toLocaleString("en-IN") },
      { label: t.catalogue.statYears, value: `${first}–${index.latestYear}` },
    ];
  }, [index, series, t]);

  const byKind = useMemo(() => {
    const rows = KINDS.map((kind) => {
      const list = series.filter((s) => s.kind === kind);
      return { kind, series: list.length, instalments: list.reduce((n, s) => n + s.count, 0) };
    });
    const max = Math.max(1, ...rows.map((r) => r.instalments));
    return rows.map((r) => ({ ...r, share: r.instalments / max }));
  }, [series]);

  const ideas = useMemo(() => {
    const open = series.filter((s) => !isProtectedSeries(s));
    const paused = open
      .filter((s) => !isRunning(s.last, index) && s.count >= 5)
      .sort((a, b) => b.count - a.count)
      .slice(0, 8);
    const running = open
      .filter((s) => isRunning(s.last, index))
      .sort((a, b) => b.count - a.count)
      .slice(0, 8);
    return { paused, running };
  }, [series, index]);

  const rows = useMemo(() => {
    const list = series.filter((s) => {
      if (filters.kind && s.kind !== filters.kind) return false;
      if (matcher && !matcher([s.name, s.gloss, s.id.replace(/-/g, " ")])) return false;
      return s.entries.some((e) => inYears(e.year, filters));
    });
    const cmp = compareText(lang);
    const inRange = (s: Series) => s.entries.filter((e) => inYears(e.year, filters)).length;
    const name = (s: Series) => seriesTitle(s, lang).main;
    return list
      .map((s) => ({ s, n: inRange(s) }))
      .sort((a, b) => {
        switch (filters.sort) {
          case "az":
            return cmp(name(a.s), name(b.s));
          case "recent":
            return b.s.last.localeCompare(a.s.last) || b.n - a.n;
          case "span": {
            const [af, al] = spanYears(a.s.first, a.s.last);
            const [bf, bl] = spanYears(b.s.first, b.s.last);
            return bl - bf - (al - af) || b.n - a.n;
          }
          default:
            return b.n - a.n || cmp(name(a.s), name(b.s));
        }
      });
  }, [series, filters, matcher, lang]);

  const cellTitle = (year: number, count: number, inArchive: boolean) =>
    inArchive || count
      ? count
        ? fmt(t.catalogue.yearCell, year, fmt(t.catalogue.instalments, count))
        : fmt(t.catalogue.yearCellNone, year)
      : fmt(t.catalogue.yearCellNotArchived, year);

  // One readout for the whole map: the cell under the pointer (or the one tapped).
  function onPointer(event: PointerEvent<HTMLDivElement>) {
    const cell = (event.target as HTMLElement).closest<HTMLElement>(".ys-cell[data-year]");
    const box = heatRef.current?.getBoundingClientRect();
    if (!cell || !box) {
      setTip(null);
      return;
    }
    const row = cell.closest<HTMLElement>("[data-series-name]");
    const year = Number(cell.dataset.year);
    const count = Number(cell.dataset.count);
    const text = `${row?.dataset.seriesName ? `${row.dataset.seriesName} · ` : ""}${cellTitle(year, count, cell.dataset.archived === "1")}`;
    const cellBox = cell.getBoundingClientRect();
    const x = cellBox.left - box.left + cellBox.width / 2;
    // Keep the readout inside the map near its edges.
    setTip({ x: Math.min(Math.max(x, 90), Math.max(90, box.width - 90)), y: cellBox.top - box.top, text });
  }

  const sortButton = (key: SortKey, label: string) => (
    <button
      type="button"
      className={`heat-sort${filters.sort === key ? " is-active" : ""}`}
      onClick={() => onSort(key)}
      aria-pressed={filters.sort === key}
    >
      {label}
      {filters.sort === key ? <span aria-hidden="true"> ▾</span> : null}
    </button>
  );

  // Year labels: the first year, every fifth, and the last unless it would crowd the one before.
  const ticks = new Set<number>();
  years.forEach((y, i) => {
    if (i === 0 || y % 5 === 0) ticks.add(y);
  });
  const lastYear = years[years.length - 1];
  if (lastYear !== undefined && ![...ticks].some((y) => y !== lastYear && lastYear - y < 3)) ticks.add(lastYear);
  for (const y of [...ticks]) if (y !== years[0] && y - years[0] < 3) ticks.delete(y);

  return (
    <div className="overview">
      <dl className="stat-grid">
        {stats.map((stat) => (
          <div key={stat.label} className="stat-tile">
            <dt>{stat.label}</dt>
            <dd>{stat.value}</dd>
          </div>
        ))}
      </dl>

      <section className="overview-section">
        <h3 className="overview-head">{t.catalogue.byKind}</h3>
        <ul className="kind-bars">
          {byKind.map((row) => (
            <li key={row.kind}>
              <span className="kind-name">{t.catalogue[`kindPlural_${row.kind}`]}</span>
              <span className="kind-bar" aria-hidden="true">
                <span style={{ width: `${Math.max(2, row.share * 100)}%` }} />
              </span>
              <span className="kind-count">{fmt(t.catalogue.byKindLine, row.series, row.instalments)}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="overview-section" id="ideas">
        <h3 className="overview-head">{t.catalogue.ideas}</h3>
        <p className="muted overview-note">{t.catalogue.ideasNote}</p>
        <div className="ideas-grid">
          {(
            [
              [t.catalogue.paused, ideas.paused],
              [t.catalogue.runningNow, ideas.running],
            ] as const
          ).map(([label, list]) => (
            <div key={label} className="ideas-col">
              <h4>{label}</h4>
              <ul>
                {list.map((s) => {
                  const [first, last] = spanYears(s.first, s.last);
                  const { main, sub } = seriesTitle(s, lang);
                  return (
                    <li key={s.id}>
                      <button
                        type="button"
                        className="idea-btn"
                        onClick={() => onOpenSeries(s.id)}
                        aria-label={fmt(t.catalogue.seeInSeries, main)}
                      >
                        <span className="idea-name" lang={main === s.name ? "te" : "en"}>
                          {main}
                        </span>
                        {sub ? (
                          <span className="idea-sub" lang={sub === s.name ? "te" : "en"}>
                            {sub}
                          </span>
                        ) : null}
                        <span className="idea-meta">
                          {fmt(t.catalogue.instalments, s.count)} · {fmt(t.catalogue.span, first, last)}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      </section>

      <section className="overview-section">
        <h3 className="overview-head">{t.catalogue.timeline}</h3>
        <p className="muted overview-note">{t.catalogue.timelineNote}</p>
        <StripLegend
          less={t.catalogue.legendLess}
          more={t.catalogue.legendMore}
          notArchived={t.catalogue.legendNotArchived}
        />
        {rows.length === 0 ? (
          <p className="muted catalogue-none">{t.catalogue.none}</p>
        ) : (
          <div
            className="heat"
            ref={heatRef}
            onPointerMove={onPointer}
            onPointerDown={onPointer}
            onPointerLeave={() => setTip(null)}
            style={{ ["--strip-years" as string]: years.length }}
          >
            <div className="heat-row heat-header">
              <div className="heat-name">{sortButton("az", t.catalogue.colSeries)}</div>
              <div className="heat-ticks" aria-hidden="true">
                {years.map((y) => (
                  <span key={y}>{ticks.has(y) ? y : ""}</span>
                ))}
              </div>
              <div className="heat-count">{sortButton("count", t.catalogue.colCount)}</div>
              <div className="heat-span">{sortButton("recent", t.catalogue.colSpan)}</div>
            </div>

            <div className="heat-row is-archive" data-series-name={t.catalogue.archiveRow}>
              <div className="heat-name muted">{t.catalogue.archiveRow}</div>
              <YearStrip
                years={years}
                counts={index.archivedPerYear}
                archived={index.archivedPerYear}
                label={`${t.catalogue.archiveRow}: ${years.map((y) => `${y} ${index.archivedPerYear.get(y) ?? 0}`).join(", ")}`}
                className="is-archive"
              />
              <div className="heat-count muted">{issues.filter((i) => inYears(i.year, filters)).length}</div>
              <div className="heat-span" />
            </div>

            {rows.map(({ s, n }) => {
              const { main } = seriesTitle(s, lang);
              const [first, last] = spanYears(s.first, s.last);
              const counts = index.seriesYears.get(s.id);
              const summary = years
                .filter((y) => counts?.get(y))
                .map((y) => `${y}: ${counts?.get(y)}`)
                .join(", ");
              return (
                <div key={s.id} className="heat-row" data-series-name={main}>
                  <div className="heat-name">
                    <button
                      type="button"
                      className="text-btn heat-link"
                      lang={main === s.name ? "te" : "en"}
                      onClick={() => onOpenSeries(s.id)}
                      title={fmt(t.catalogue.seeInSeries, main)}
                    >
                      {main}
                    </button>
                  </div>
                  <YearStrip
                    years={years}
                    counts={counts}
                    archived={index.archivedPerYear}
                    label={`${main}: ${summary}`}
                  />
                  <div className="heat-count">{n}</div>
                  <div className="heat-span">{fmt(t.catalogue.span, first, last)}</div>
                </div>
              );
            })}
            {tip ? (
              <div className="heat-tip" style={{ left: tip.x, top: tip.y }} aria-hidden="true">
                {tip.text}
              </div>
            ) : null}
          </div>
        )}
      </section>

      <p className="muted overview-note">{t.catalogue.dataNote}</p>
    </div>
  );
}
