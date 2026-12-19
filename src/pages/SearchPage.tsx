import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { PhoneticInput } from "../components/PhoneticInput";
import { useI18n } from "../i18n/context";
import {
  ApiError,
  cachedSearch,
  search,
  SEARCH_LIMITS,
  suggest,
  type CatalogKind,
  type SearchHit,
  type SearchMode,
  type SearchRequest,
  type SearchResponse,
  type SnippetPart,
} from "../lib/api";
import { articlePath, decadesWithIssues, editionLabel, issues, readerLink, yearsWithIssues } from "../lib/issues";
import { catalogueVocabulary, loadCatalogue, preferPrinted } from "../lib/catalogue";
import { LATIN_WORD } from "../lib/phonetic";

const EXAMPLES = ["రామాయణం", "భగవద్గీత", "సాయి", "స్వామి కథ", "ప్రార్థన"];
const KINDS: CatalogKind[] = ["heading", "series", "author"];

type Query = Omit<SearchRequest, "page">;

type Loaded = { results: SearchHit[]; page: number; hasMore: boolean; notices: string[] };

type State =
  | { status: "idle" }
  | { status: "loading" }
  | ({ status: "done" } & Loaded)
  | { status: "error"; error: ApiError };

/** History state: how many pages were open, and what the reader typed before it became Telugu. */
type NavState = { pages?: number; typed?: string } | null;

function readQuery(params: URLSearchParams): Query {
  const mode: SearchMode = params.get("mode") === "fulltext" ? "fulltext" : "catalog";
  const kindRaw = params.get("kind");
  const kind = mode === "catalog" && KINDS.includes(kindRaw as CatalogKind) ? (kindRaw as CatalogKind) : null;
  const scopeRaw = params.get("scope") ?? "";
  const scope = /^(\d{4}|\d{3}0s)$/.test(scopeRaw) ? scopeRaw : "all";
  return { q: (params.get("q") ?? "").trim(), mode, kind, scope, exact: params.get("exact") === "1" };
}

function writeQuery(query: Query): URLSearchParams {
  const params = new URLSearchParams();
  if (query.q) params.set("q", query.q);
  if (query.mode !== "catalog") params.set("mode", query.mode);
  if (query.mode === "catalog" && query.kind) params.set("kind", query.kind);
  if (query.scope !== "all") params.set("scope", query.scope);
  if (query.exact) params.set("exact", "1");
  return params;
}

function toApiError(err: unknown): ApiError {
  return err instanceof ApiError ? err : new ApiError(0, "network");
}

function Snippet({ parts }: { parts: SnippetPart[] }) {
  return (
    <>
      {parts.map((part, index) =>
        part.match ? <mark key={index}>{part.text}</mark> : <span key={index}>{part.text}</span>,
      )}
    </>
  );
}

/** A string template with {0} filled by a node (a highlighted snippet). */
function fill(template: string, node: ReactNode): ReactNode {
  const [before, after = ""] = template.split("{0}");
  return (
    <>
      {before}
      {node}
      {after}
    </>
  );
}

function plain(parts: SnippetPart[]): string {
  return parts.map((part) => part.text).join("");
}

export function SearchPage() {
  const { lang, t, fmt } = useI18n();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const navState = (location.state ?? null) as NavState;
  const query = useMemo(() => readQuery(params), [params]);
  const queryKey = writeQuery(query).toString();

  const [draft, setDraft] = useState(query.q);
  const [state, setState] = useState<State>({ status: "idle" });
  const [moreBusy, setMoreBusy] = useState(false);
  const [moreError, setMoreError] = useState<ApiError | null>(null);
  const [retryToken, setRetryToken] = useState(0);
  const [converting, setConverting] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const statusRef = useRef<HTMLParagraphElement>(null);
  const [vocabulary, setVocabulary] = useState<ReadonlyMap<string, string> | null>(null);
  const wantsVocabulary = /[A-Za-z]/.test(draft);

  // Printed spellings for English-letter typing, loaded the first time it is needed.
  useEffect(() => {
    if (!wantsVocabulary || vocabulary) return;
    let cancelled = false;
    loadCatalogue()
      .then((index) => {
        if (!cancelled) setVocabulary(catalogueVocabulary(index));
      })
      .catch(() => {
        /* suggestions still work without it */
      });
    return () => {
      cancelled = true;
    };
  }, [wantsVocabulary, vocabulary]);

  useEffect(() => setDraft(query.q), [query.q]);

  // Run the search the URL describes. Answers already seen this visit (back,
  // forward, a filter set back) come from memory and cost no request.
  useEffect(() => {
    setMoreError(null);
    if (!query.q) {
      setState({ status: "idle" });
      return;
    }
    const pages = Math.max(1, Math.min(navState?.pages ?? 1, SEARCH_LIMITS.maxWindow / SEARCH_LIMITS.pageSize));
    const cached: SearchResponse[] = [];
    for (let page = 1; page <= pages; page++) {
      const hit = cachedSearch({ ...query, page });
      if (!hit) break;
      cached.push(hit);
    }
    if (cached.length > 0) {
      const last = cached[cached.length - 1];
      setState({
        status: "done",
        results: cached.flatMap((r) => r.results),
        page: last.page,
        hasMore: last.hasMore,
        notices: cached[0].notices,
      });
      return;
    }
    setState({ status: "loading" });
    const controller = new AbortController();
    search({ ...query, page: 1 }, controller.signal)
      .then((res) =>
        setState({ status: "done", results: res.results, page: 1, hasMore: res.hasMore, notices: res.notices }),
      )
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ status: "error", error: toApiError(err) });
      });
    return () => controller.abort();
    // navState.pages is read once per search, on purpose.
  }, [queryKey, retryToken]);

  // Count down after a 429 so the reader knows when to try again.
  const rateLimited =
    (state.status === "error" && state.error.code === "rate_limited") || moreError?.code === "rate_limited";
  const retryAfter =
    state.status === "error" ? state.error.retryAfter : moreError ? moreError.retryAfter : null;
  useEffect(() => {
    if (!rateLimited) {
      setCountdown(0);
      return;
    }
    setCountdown(Math.min(retryAfter ?? 30, 120));
    const timer = window.setInterval(() => setCountdown((s) => (s > 0 ? s - 1 : 0)), 1000);
    return () => window.clearInterval(timer);
  }, [rateLimited, retryAfter]);

  function go(next: Query, options: { typed?: string; replace?: boolean } = {}) {
    const search = writeQuery(next).toString();
    const same = search === queryKey;
    navigate(
      { pathname: "/search", search: search ? `?${search}` : "" },
      { replace: options.replace || same, state: options.typed ? { typed: options.typed } : null },
    );
    if (same) setRetryToken((n) => n + 1);
  }

  /** Latin words become their first Telugu spelling (the reader can undo it). */
  async function submit(event?: FormEvent) {
    event?.preventDefault();
    const raw = draft.trim().replace(/\s+/g, " ");
    if (!raw) return;
    const words = raw.split(" ");
    let q = raw;
    if (words.some((w) => LATIN_WORD.test(w))) {
      setConverting(true);
      const converted = await Promise.all(
        words.map(async (word) => {
          if (!LATIN_WORD.test(word)) return word;
          try {
            return preferPrinted(await suggest(word), vocabulary)[0] ?? word;
          } catch {
            return word;
          }
        }),
      );
      setConverting(false);
      q = converted.join(" ");
    }
    go({ ...query, q }, { typed: q !== raw ? raw : undefined });
    statusRef.current?.focus({ preventScroll: true });
  }

  function setFilter(patch: Partial<Query>) {
    go({ ...query, ...patch }, { replace: !query.q });
  }

  async function loadMore() {
    if (state.status !== "done" || moreBusy) return;
    const page = state.page + 1;
    setMoreBusy(true);
    setMoreError(null);
    try {
      const res = await search({ ...query, page });
      setState({
        status: "done",
        results: [...state.results, ...res.results],
        page,
        hasMore: res.hasMore,
        notices: state.notices,
      });
      // Remember how far the reader got, for when they come back from an edition.
      navigate(`${location.pathname}${location.search}`, { replace: true, state: { ...navState, pages: page } });
    } catch (err) {
      setMoreError(toApiError(err));
    } finally {
      setMoreBusy(false);
    }
  }

  const years = yearsWithIssues();
  const decades = decadesWithIssues();
  const backTo = `${location.pathname}${location.search}`;
  const capReached =
    state.status === "done" && !state.hasMore && state.page * SEARCH_LIMITS.pageSize >= SEARCH_LIMITS.maxWindow;

  function errorMessage(error: ApiError) {
    if (error.code === "rate_limited") return t.search.rateLimited;
    if (error.status === 0) return t.search.offline;
    if (error.status === 400) return t.search.tooLong;
    return t.search.unavailable;
  }

  function renderHit(hit: SearchHit, index: number) {
    // The article page when the hit names an article whose text is shown on
    // the site (original one tap away); otherwise the edition at the page.
    const original = readerLink(hit.edition.id, hit.page);
    const asText = !!hit.article?.id && (hit.article.readable !== false || !original);
    const link = asText && hit.article ? articlePath(hit.article.id) : original;
    const edition = editionLabel(hit.edition.id, lang, hit.edition.year);
    const articleTitle = hit.article?.title || "";
    let title: ReactNode = articleTitle;
    let line: ReactNode = null;
    if (hit.kind === "heading") {
      title = <Snippet parts={hit.snippet.length ? hit.snippet : [{ text: hit.text ?? articleTitle, match: false }]} />;
    } else if (hit.kind === "series") {
      title = articleTitle || <Snippet parts={hit.snippet} />;
      if (articleTitle && plain(hit.snippet) !== articleTitle) {
        line = fill(t.search.inSeries, <Snippet parts={hit.snippet} />);
      }
    } else if (hit.kind === "author") {
      title = articleTitle || <Snippet parts={hit.snippet} />;
      line = fill(t.search.by, <Snippet parts={hit.snippet} />);
    } else {
      line = <Snippet parts={hit.snippet} />;
    }
    const credit =
      hit.kind === "author"
        ? null
        : hit.credit?.kind === "serial"
          ? fmt(t.search.by, hit.credit.authors.join(", "))
          : hit.credit?.kind === "individual"
            ? t.search.individual
            : null;
    const pageText = hit.page ? fmt(t.search.page, hit.page) : null;
    const body = (
      <>
        <span className="result-kind">{t.search[`resultKind_${hit.kind}`]}</span>
        <h3 className="result-title" lang="te">
          {title}
        </h3>
        {line ? (
          <p className={hit.kind === "article" ? "result-snippet" : "result-line"} lang="te">
            {line}
          </p>
        ) : null}
        <p className="result-meta">
          <span>{edition}</span>
          {pageText ? <span>{pageText}</span> : null}
          {hit.kind !== "series" && hit.series ? <span lang="te">{fmt(t.search.inSeries, hit.series)}</span> : null}
          {hit.seriesNumber ? <span>{fmt(t.search.part, hit.seriesNumber)}</span> : null}
          {credit ? <span lang={hit.credit?.kind === "serial" ? "te" : undefined}>{credit}</span> : null}
        </p>
      </>
    );
    return (
      <li key={`${hit.edition.id}-${hit.article?.id ?? index}-${hit.kind}-${index}`} className="result">
        {link ? (
          <Link
            className="result-link"
            to={link}
            state={{ back: backTo, from: "search", edition: hit.edition.id, page: hit.page }}
          >
            {body}
          </Link>
        ) : (
          <div className="result-link">{body}</div>
        )}
        {asText && original ? (
          <Link className="result-original" to={original} state={{ back: backTo, from: "search" }}>
            {hit.page ? fmt(t.search.originalPage, hit.page) : t.search.original}
          </Link>
        ) : null}
      </li>
    );
  }

  const typed = navState?.typed && state.status !== "idle" ? navState.typed : null;

  return (
    <article className="search-page">
      <p className="page-kicker">{t.nav.search}</p>
      <h2 className="page-title">{t.search.title}</h2>
      <p className="lede">{fmt(t.search.lede, issues.length)}</p>

      <form className="search-form" role="search" onSubmit={submit}>
        <PhoneticInput
          value={draft}
          onChange={setDraft}
          onEnter={() => void submit()}
          label={t.search.label}
          placeholder={t.search.placeholder}
          className="search-box"
          vocabulary={vocabulary}
        >
          <button type="submit" className="btn solid search-submit" disabled={converting}>
            {t.search.submit}
          </button>
        </PhoneticInput>

        <fieldset className="search-options">
          <legend className="sr-only">{t.search.filters}</legend>
          <div className="option-group" role="radiogroup" aria-label={t.search.where}>
            <span className="option-label" aria-hidden="true">
              {t.search.where}
            </span>
            <div className="segmented">
              {(["catalog", "fulltext"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  role="radio"
                  aria-checked={query.mode === mode}
                  className="segment"
                  onClick={() => setFilter({ mode, kind: mode === "catalog" ? query.kind : null })}
                >
                  {mode === "catalog" ? t.search.modeCatalog : t.search.modeFulltext}
                </button>
              ))}
            </div>
          </div>

          {query.mode === "catalog" ? (
            <div className="option-group" role="radiogroup" aria-label={t.search.kind}>
              <span className="option-label" aria-hidden="true">
                {t.search.kind}
              </span>
              <div className="chip-row">
                {([null, ...KINDS] as const).map((kind) => (
                  <button
                    key={kind ?? "all"}
                    type="button"
                    role="radio"
                    aria-checked={query.kind === kind}
                    className="chip"
                    onClick={() => setFilter({ kind })}
                  >
                    {kind === null
                      ? t.search.kindAll
                      : kind === "heading"
                        ? t.search.kindHeading
                        : kind === "series"
                          ? t.search.kindSeries
                          : t.search.kindAuthor}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          <div className="option-row">
            <label className="select-field">
              <span className="option-label">{t.search.scope}</span>
              <select value={query.scope} onChange={(event) => setFilter({ scope: event.target.value })}>
                <option value="all">{t.search.scopeAll}</option>
                {decades.map((decade) => (
                  <option key={decade} value={`${decade}s`}>
                    {fmt(t.archive.decade, decade)}
                  </option>
                ))}
                {years.map((year) => (
                  <option key={year} value={String(year)}>
                    {year}
                  </option>
                ))}
              </select>
            </label>
            <label className="check-field">
              <input
                type="checkbox"
                checked={query.exact}
                onChange={(event) => setFilter({ exact: event.target.checked })}
              />
              <span>{t.search.exact}</span>
            </label>
          </div>
        </fieldset>
      </form>

      <section className="search-results" aria-labelledby="search-status">
        <p id="search-status" className="search-status" ref={statusRef} tabIndex={-1} aria-live="polite">
          {state.status === "loading" || converting
            ? t.search.searching
            : state.status === "done" && state.results.length > 0
              ? fmt(state.hasMore ? t.search.countFirst : t.search.countSome, state.results.length)
              : ""}
        </p>

        {typed ? (
          <p className="search-notice">
            {fmt(t.search.convertedFrom, query.q)}{" "}
            <button
              type="button"
              className="text-btn"
              onClick={() => go({ ...query, q: typed }, { replace: true })}
            >
              {fmt(t.search.searchAsTyped, typed)}
            </button>
          </p>
        ) : null}

        {state.status === "done" && state.notices.includes("short_terms") ? (
          <p className="search-notice">{t.search.noticeShort}</p>
        ) : null}
        {state.status === "done" && state.notices.includes("substring_unavailable") ? (
          <p className="search-notice">{t.search.noticeSubstring}</p>
        ) : null}

        {state.status === "idle" ? (
          <div className="search-empty">
            <h3 className="panel-subhead">{t.search.examples}</h3>
            <div className="chip-row">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  className="chip example-chip"
                  lang="te"
                  onClick={() => go({ ...query, q: example })}
                >
                  {example}
                </button>
              ))}
            </div>
            <ul className="search-tips">
              <li>{t.search.tipPhonetic}</li>
              <li>{t.search.tipModes}</li>
              <li>{t.search.tipArchive}</li>
            </ul>
            <p>
              <Link className="inline-link" to="/catalogue">
                {t.search.browseCatalogue} →
              </Link>
            </p>
          </div>
        ) : null}

        {state.status === "error" ? (
          <div className="search-problem" role="alert">
            <p>{errorMessage(state.error)}</p>
            {state.error.status !== 400 ? (
              <button
                type="button"
                className="btn"
                disabled={rateLimited && countdown > 0}
                onClick={() => setRetryToken((n) => n + 1)}
              >
                {rateLimited && countdown > 0 ? fmt(t.search.retryIn, countdown) : t.search.retry}
              </button>
            ) : null}
          </div>
        ) : null}

        {state.status === "done" && state.results.length === 0 ? (
          <div className="search-problem">
            <p>{fmt(t.search.noResults, query.q)}</p>
            <p className="muted">{t.search.noResultsTip}</p>
            <div className="chip-row">
              {query.mode === "catalog" ? (
                <button type="button" className="chip" onClick={() => setFilter({ mode: "fulltext", kind: null })}>
                  {t.search.tryFulltext}
                </button>
              ) : null}
              {query.kind ? (
                <button type="button" className="chip" onClick={() => setFilter({ kind: null })}>
                  {t.search.tryEverything}
                </button>
              ) : null}
              {query.scope !== "all" ? (
                <button type="button" className="chip" onClick={() => setFilter({ scope: "all" })}>
                  {t.search.tryAllYears}
                </button>
              ) : null}
              {query.exact ? (
                <button type="button" className="chip" onClick={() => setFilter({ exact: false })}>
                  {t.search.tryLoose}
                </button>
              ) : null}
            </div>
            <p>
              <Link className="inline-link" to="/catalogue">
                {t.search.browseCatalogue} →
              </Link>
            </p>
          </div>
        ) : null}

        {state.status === "done" && state.results.length > 0 ? (
          <>
            <ol className="result-list">{state.results.map(renderHit)}</ol>
            {moreError ? (
              <p className="search-problem" role="alert">
                {errorMessage(moreError)}
              </p>
            ) : null}
            {state.hasMore ? (
              <button
                type="button"
                className="btn load-more"
                onClick={() => void loadMore()}
                disabled={moreBusy || (rateLimited && countdown > 0)}
              >
                {moreBusy
                  ? t.search.searching
                  : rateLimited && countdown > 0
                    ? fmt(t.search.retryIn, countdown)
                    : t.search.loadMore}
              </button>
            ) : null}
            {capReached ? <p className="muted search-cap">{fmt(t.search.capReached, SEARCH_LIMITS.maxWindow)}</p> : null}
            <p className="search-footer">
              <Link className="inline-link" to="/catalogue">
                {t.search.browseCatalogue} →
              </Link>
            </p>
          </>
        ) : null}
      </section>
    </article>
  );
}
