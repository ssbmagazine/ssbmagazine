import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { AuthorsView } from "../components/catalogue/AuthorsView";
import { OverviewView } from "../components/catalogue/OverviewView";
import { SeriesView } from "../components/catalogue/SeriesView";
import {
  KINDS,
  SHOWS,
  SORTS,
  TABS,
  type Filters,
  type Show,
  type SortKey,
  type Tab,
} from "../components/catalogue/shared";
import { YearsView } from "../components/catalogue/YearsView";
import { PhoneticInput } from "../components/PhoneticInput";
import { useI18n } from "../i18n/context";
import { catalogueVocabulary, loadCatalogue, type CatalogueIndex, type SeriesKind } from "../lib/catalogue";
import { makeMatcher, useLatinSpellings } from "../lib/phonetic";

const TAB_DEFAULT: Tab = "series";

function readYear(value: string | null): number | null {
  return value && /^\d{4}$/.test(value) ? Number(value) : null;
}

export function CataloguePage() {
  const { t, fmt } = useI18n();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const [index, setIndex] = useState<CatalogueIndex | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const tabRefs = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    loadCatalogue()
      .then((data) => {
        if (!cancelled) setIndex(data);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const tabRaw = params.get("tab") as Tab | null;
  const tab: Tab = tabRaw && TABS.includes(tabRaw) ? tabRaw : TAB_DEFAULT;
  const sortRaw = params.get("sort") as SortKey | null;
  const kindRaw = params.get("kind") as SeriesKind | null;
  const showRaw = params.get("show") as Show | null;
  const filters: Filters = {
    q: params.get("q") ?? "",
    kind: kindRaw && KINDS.includes(kindRaw) && tab !== "authors" ? kindRaw : null,
    from: readYear(params.get("from")),
    to: readYear(params.get("to")),
    sort: sortRaw && SORTS[tab].includes(sortRaw) ? sortRaw : SORTS[tab][0],
    show: tab === "years" && showRaw && SHOWS.includes(showRaw) ? showRaw : "all",
  };
  const openId = params.get("open");

  // The filter text is typed locally and written to the URL (replace) as it changes.
  const [text, setText] = useState(filters.q);
  useEffect(() => setText(params.get("q") ?? ""), [params]);
  const spellings = useLatinSpellings(text);
  const matcher = useMemo(() => makeMatcher(text, spellings), [text, spellings]);

  function update(patch: Record<string, string | null>, push = false) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setParams(next, { replace: !push });
  }

  function setTab(next: Tab) {
    if (next === tab) return;
    // Sort and "show" belong to a view; the text, kind and years carry over.
    update({ tab: next === TAB_DEFAULT ? null : next, sort: null, show: null, open: null }, true);
  }

  function onTabKey(event: KeyboardEvent<HTMLButtonElement>) {
    const i = TABS.indexOf(tab);
    let next: Tab | null = null;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") next = TABS[(i + 1) % TABS.length];
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = TABS[(i - 1 + TABS.length) % TABS.length];
    else if (event.key === "Home") next = TABS[0];
    else if (event.key === "End") next = TABS[TABS.length - 1];
    if (!next) return;
    event.preventDefault();
    setTab(next);
    tabRefs.current[next]?.focus();
  }

  const openSeries = (id: string) =>
    setParams(new URLSearchParams({ tab: "series", open: id }), { replace: false });
  const browseIndividual = () =>
    setParams(new URLSearchParams({ tab: "years", show: "individual" }), { replace: false });

  const filtersActive = !!(text.trim() || filters.kind || filters.from || filters.to || filters.show !== "all");
  const backTo = `${location.pathname}${location.search}`;
  const tabLabel: Record<Tab, [string, string]> = {
    series: [t.catalogue.tabSeries, t.catalogue.tabSeriesHint],
    authors: [t.catalogue.tabAuthors, t.catalogue.tabAuthorsHint],
    years: [t.catalogue.tabYears, t.catalogue.tabYearsHint],
    overview: [t.catalogue.tabOverview, t.catalogue.tabOverviewHint],
  };
  const sortLabel: Record<SortKey, string> = {
    az: t.catalogue.sortAz,
    count: tab === "authors" ? t.catalogue.sortPieces : t.catalogue.sortCount,
    recent: t.catalogue.sortRecent,
    span: t.catalogue.sortSpan,
    newest: t.catalogue.sortNewest,
    oldest: t.catalogue.sortOldest,
  };
  const showLabel: Record<Show, string> = {
    all: t.catalogue.showAll,
    series: t.catalogue.showSeries,
    named: t.catalogue.showNamed,
    individual: t.catalogue.showIndividual,
  };
  const placeholder =
    tab === "authors" ? t.catalogue.filterAuthors : tab === "years" ? t.catalogue.filterYears : t.catalogue.filterSeries;
  const years = index?.years ?? [];

  return (
    <article className="catalogue-page">
      <p className="page-kicker">{t.nav.catalogue}</p>
      <h2 className="page-title">{t.catalogue.title}</h2>
      <p className="lede">
        {index
          ? fmt(t.catalogue.lede, index.data.source.editions, index.data.source.first.slice(0, 4), index.data.source.last.slice(0, 4))
          : t.catalogue.loading}
      </p>

      <div className="cat-tabs" role="tablist" aria-label={t.catalogue.views}>
        {TABS.map((key) => (
          <button
            key={key}
            ref={(el) => {
              tabRefs.current[key] = el;
            }}
            type="button"
            role="tab"
            id={`cat-tab-${key}`}
            aria-selected={tab === key}
            aria-controls="cat-panel"
            tabIndex={tab === key ? 0 : -1}
            className="cat-tab"
            onClick={() => setTab(key)}
            onKeyDown={onTabKey}
          >
            <span className="cat-tab-name">{tabLabel[key][0]}</span>
            <span className="cat-tab-hint">{tabLabel[key][1]}</span>
          </button>
        ))}
      </div>

      <div className="cat-filters" role="group" aria-label={t.catalogue.filter}>
        <PhoneticInput
          value={text}
          onChange={(value) => {
            setText(value);
            update({ q: value.trim() ? value : null, open: null });
          }}
          label={placeholder}
          placeholder={placeholder}
          className="cat-filter-text"
          vocabulary={index ? catalogueVocabulary(index) : null}
        />
        <div className="cat-filter-row">
          {tab !== "authors" ? (
            <label className="select-field">
              <span className="option-label">{t.catalogue.kind}</span>
              <select value={filters.kind ?? ""} onChange={(e) => update({ kind: e.target.value || null })}>
                <option value="">{t.catalogue.kindAll}</option>
                {KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {t.catalogue[`kindPlural_${kind}`]}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {tab === "years" ? (
            <label className="select-field">
              <span className="option-label">{t.catalogue.show}</span>
              <select value={filters.show} onChange={(e) => update({ show: e.target.value === "all" ? null : e.target.value })}>
                {SHOWS.map((show) => (
                  <option key={show} value={show}>
                    {showLabel[show]}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label className="select-field is-year">
            <span className="option-label">{t.catalogue.from}</span>
            <select value={filters.from ?? ""} onChange={(e) => update({ from: e.target.value || null })}>
              <option value="">{years[0] ?? "—"}</option>
              {years.slice(1).map((y) => (
                <option key={y} value={y} disabled={filters.to !== null && y > filters.to}>
                  {y}
                </option>
              ))}
            </select>
          </label>
          <label className="select-field is-year">
            <span className="option-label">{t.catalogue.to}</span>
            <select value={filters.to ?? ""} onChange={(e) => update({ to: e.target.value || null })}>
              <option value="">{years[years.length - 1] ?? "—"}</option>
              {years
                .slice(0, -1)
                .reverse()
                .map((y) => (
                  <option key={y} value={y} disabled={filters.from !== null && y < filters.from}>
                    {y}
                  </option>
                ))}
            </select>
          </label>
          <label className="select-field">
            <span className="option-label">{t.catalogue.sort}</span>
            <select
              value={filters.sort}
              onChange={(e) => update({ sort: e.target.value === SORTS[tab][0] ? null : e.target.value })}
            >
              {SORTS[tab].map((key) => (
                <option key={key} value={key}>
                  {sortLabel[key]}
                </option>
              ))}
            </select>
          </label>
          {filtersActive ? (
            <button
              type="button"
              className="text-btn cat-reset"
              onClick={() => {
                setText("");
                update({ q: null, kind: null, from: null, to: null, show: null, open: null });
              }}
            >
              {t.catalogue.reset}
            </button>
          ) : null}
        </div>
      </div>

      <div id="cat-panel" role="tabpanel" aria-labelledby={`cat-tab-${tab}`} className="cat-panel">
        {failed ? (
          <div className="search-problem" role="alert">
            <p>{t.catalogue.error}</p>
            <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
              {t.search.retry}
            </button>
          </div>
        ) : !index ? (
          <p className="muted" aria-live="polite">
            {t.catalogue.loading}
          </p>
        ) : tab === "series" ? (
          <SeriesView index={index} filters={filters} matcher={matcher} openId={openId} backTo={backTo} />
        ) : tab === "authors" ? (
          <AuthorsView
            index={index}
            filters={filters}
            matcher={matcher}
            openId={openId}
            backTo={backTo}
            onBrowseIndividual={browseIndividual}
            onOpenSeries={openSeries}
          />
        ) : tab === "years" ? (
          <YearsView index={index} filters={filters} matcher={matcher} backTo={backTo} />
        ) : (
          <OverviewView
            index={index}
            filters={filters}
            matcher={matcher}
            onOpenSeries={openSeries}
            onSort={(sort) => update({ sort: sort === SORTS.overview[0] ? null : sort })}
          />
        )}
      </div>

      <p className="cat-footer">
        <Link className="inline-link" to="/search">
          {t.search.title} →
        </Link>
      </p>
    </article>
  );
}
