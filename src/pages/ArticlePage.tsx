import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { pieceLink } from "../components/catalogue/shared";
import { useI18n } from "../i18n/context";
import { ApiError, fetchArticle, type Article } from "../lib/api";
import { loadCatalogue, type CatalogueEntry, type CatalogueIndex, type Series } from "../lib/catalogue";
import { editionLabel, issueById, readerLink } from "../lib/issues";

type State =
  | { status: "loading" }
  | { status: "done"; article: Article }
  | { status: "error"; error: ApiError };

/** What a link into this page may pass along, for when the API cannot answer. */
type NavState = { back?: string; from?: string; edition?: string; page?: number } | null;

/** "2003-05-a07" → "2003-05"; "2020-special-gurutarangini-a03" → "2020-special-gurutarangini". */
function editionOfId(id: string): string | null {
  const edition = id.replace(/-a\d+$/, "");
  return edition !== id && issueById(edition) ? edition : null;
}

type Neighbour = { entry: CatalogueEntry; series: Series } | null;

/**
 * An article as readable text, with the original edition always one tap
 * away. Text that is withheld, unreliable or missing is never shown: the page
 * then points to the original edition instead.
 */
export function ArticlePage() {
  const { id = "" } = useParams();
  const { lang, t, fmt } = useI18n();
  const location = useLocation();
  const nav = (location.state ?? null) as NavState;
  const [state, setState] = useState<State>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [index, setIndex] = useState<CatalogueIndex | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setState({ status: "loading" });
    fetchArticle(id, controller.signal)
      .then((article) => setState({ status: "done", article }))
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ status: "error", error: err instanceof ApiError ? err : new ApiError(0, "network") });
      });
    return () => controller.abort();
  }, [id, attempt]);

  // The catalogue gives the series order (previous / next) and, if the API
  // cannot answer, the edition and page for the "original" button.
  useEffect(() => {
    let cancelled = false;
    loadCatalogue()
      .then((data) => {
        if (!cancelled) setIndex(data);
      })
      .catch(() => {
        /* the page works without it */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const article = state.status === "done" ? state.article : null;

  // This piece in the catalogue: by article id, else by edition and start page.
  const place = useMemo(() => {
    if (!index) return null;
    const match = (e: CatalogueEntry) =>
      e.aid ? e.aid === id : !!article && e.edition === article.edition && e.page === article.page;
    const preferred = article?.series ? index.seriesById.get(article.series.id) : undefined;
    const lists = preferred ? [preferred, ...index.data.series] : index.data.series;
    for (const series of lists) {
      const i = series.entries.findIndex(match);
      if (i >= 0) {
        const prev: Neighbour = i > 0 ? { entry: series.entries[i - 1], series } : null;
        const next: Neighbour = i < series.entries.length - 1 ? { entry: series.entries[i + 1], series } : null;
        return { series, entry: series.entries[i], prev, next };
      }
    }
    const piece = index.pieces.find((p) => p.aid === id);
    return piece ? { series: undefined, entry: piece as CatalogueEntry, prev: null, next: null } : null;
  }, [index, article, id]);

  const edition = article?.edition ?? place?.entry.edition ?? nav?.edition ?? editionOfId(id);
  const page = article?.page ?? place?.entry.page ?? nav?.page ?? null;
  const original = edition ? readerLink(edition, page) : null;
  const here = `${location.pathname}${location.search}`;
  const series = article?.series ?? (place?.series ? { id: place.series.id, name: place.series.name, gloss: place.series.gloss ?? null } : null);
  const title = article ? article.title : place?.entry.title ?? null;

  // No reliable text for this piece: go straight to the original page, keeping
  // the way back to where the reader came from.
  const navigate = useNavigate();
  const forwardTo = article && !article.readable ? original : null;
  useEffect(() => {
    if (forwardTo) navigate(forwardTo, { replace: true, state: { back: nav?.back, from: nav?.from } });
  }, [forwardTo, navigate, nav?.back, nav?.from]);

  const originalButton = original ? (
    <Link className="btn solid article-original" to={original} state={{ back: here, from: "article" }}>
      {page ? fmt(t.article.viewOriginal, page) : t.article.viewOriginalNoPage}
    </Link>
  ) : null;

  function neighbourLink(n: Neighbour, label: string, dir: "prev" | "next") {
    if (!n) return <span />;
    const to = pieceLink(n.entry);
    if (!to) return <span />;
    // Another article keeps the way back to where the reader came from; the
    // reader (no readable text for that piece yet) comes back here.
    const state = to.startsWith("/article/") ? { back: nav?.back, from: nav?.from } : { back: here, from: "article" };
    return (
      <Link className={`article-step is-${dir}`} to={to} state={state}>
        <span className="article-step-label">{label}</span>
        <span className="article-step-title" lang="te">
          {n.entry.title ?? n.series.name}
        </span>
        <span className="article-step-meta">{editionLabel(n.entry.edition, lang)}</span>
      </Link>
    );
  }

  let notice: string | null = null;
  if (article && !article.readable) {
    notice =
      article.reason === "low_quality"
        ? t.article.lowQuality
        : article.reason === "no_text"
          ? t.article.noText
          : t.article.withheld;
  } else if (state.status === "error") {
    notice =
      state.error.status === 404
        ? t.article.notFound
        : state.error.code === "rate_limited"
          ? t.search.rateLimited
          : state.error.status === 0
            ? t.search.offline
            : t.article.unavailable;
  } else if (article && article.paragraphs.length === 0) {
    notice = t.article.noText;
  }

  const showText = !!article && article.readable && article.paragraphs.length > 0;

  return (
    <article className="article-page">
      <header className="article-head">
        {series ? (
          <p className="page-kicker article-series">
            <Link to={`/catalogue?open=${encodeURIComponent(series.id)}`} lang="te">
              {series.name}
            </Link>
            {series.gloss ? <span className="article-gloss"> · {series.gloss}</span> : null}
          </p>
        ) : (
          <p className="page-kicker">{t.article.kicker}</p>
        )}
        <h2 className={`page-title article-title${title ? "" : " is-untitled"}`} lang={title ? "te" : undefined}>
          {state.status === "loading" && !title ? "…" : (title ?? t.article.untitled)}
        </h2>
        <p className="article-meta">
          {edition ? <span>{editionLabel(edition, lang)}</span> : null}
          {page ? (
            <span>
              {article?.pageEnd && article.pageEnd !== page
                ? fmt(t.article.pages, page, article.pageEnd)
                : fmt(t.article.page, page)}
            </span>
          ) : null}
          {article?.author ? <span lang="te">{fmt(t.article.by, article.author)}</span> : null}
        </p>
        {originalButton}
      </header>

      {state.status === "loading" ? <p className="muted">{t.article.loading}</p> : null}

      {notice ? (
        <div className="article-notice" role={state.status === "error" ? "alert" : undefined}>
          <p>{notice}</p>
          {state.status === "error" && state.error.status !== 404 ? (
            <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
              {t.search.retry}
            </button>
          ) : null}
        </div>
      ) : null}

      {showText && article ? (
        <>
          <div className="article-body" lang="te">
            {article.paragraphs.map((paragraph, i) => (
              <p key={i}>{paragraph}</p>
            ))}
          </div>
          <p className="article-source muted">{t.article.textNote}</p>
          {originalButton}
        </>
      ) : null}

      {place && (place.prev || place.next) ? (
        <nav className="article-steps" aria-label={t.article.seriesNav}>
          {neighbourLink(place.prev, t.article.prev, "prev")}
          {neighbourLink(place.next, t.article.next, "next")}
        </nav>
      ) : null}

      <p className="article-foot">
        {series ? (
          <Link className="inline-link" to={`/catalogue?open=${encodeURIComponent(series.id)}`}>
            {fmt(t.article.allInstalments, series.name)}
          </Link>
        ) : null}
        {nav?.back && nav.from === "search" ? (
          <Link className="inline-link" to={nav.back}>
            ← {t.reader.backSearch}
          </Link>
        ) : nav?.back && nav.from === "catalogue" ? (
          <Link className="inline-link" to={nav.back}>
            ← {t.reader.backCatalogue}
          </Link>
        ) : null}
      </p>
    </article>
  );
}
