/**
 * The series and authors catalogue (public/data/catalogue.json, schema v3),
 * copied from ssbm-extraction-index-search/catalogue/out by
 * `npm run sync-catalogue`; field meanings are in that repo's
 * catalogue/README.md. Only what the file says is shown: the names are the
 * authors the catalogue names (every adult it can tell apart; names shown,
 * 20 Dec 2026), other pieces are "individual contributions" without a name
 * (a child's, or someone hidden), and a children's piece may carry its
 * section's name instead of a title that names the child.
 *
 * `page` is the page of the edition PDF (1-based, the same numbering as the
 * reader), not the number printed on the page.
 */
import { assetUrl, issues, sortedIssues } from "./issues";
import { foldText } from "./phonetic";

export type SeriesKind = "series" | "column" | "serial story";

export type CatalogueEntry = {
  edition: string;
  year: number;
  month?: number;
  ref: string;
  page: number;
  title?: string;
  part?: number;
  /** Named authors (ids in Catalogue.authors). */
  authors?: string[];
  author?: null;
  contribution?: "individual";
  /** Series id (author and contribution entries). */
  series?: string;
  role?: string;
  /** Article id in the search data (D1), when the text can be shown on the site. */
  aid?: string;
};

type Span = { count: number; editions: number; first: string; last: string; entries: CatalogueEntry[] };

export type Series = Span & {
  id: string;
  name: string;
  gloss?: string | null;
  kind: SeriesKind;
  audience?: "children" | "readers" | string;
  source?: "auto";
};

export type Author = Span & {
  id: string;
  name: string;
  gloss?: string | null;
  place?: string | null;
  aliases?: string[];
  roles?: string[];
};

export type Catalogue = {
  version: number;
  source: { editions: number; articles: number; first: string; last: string };
  series: Series[];
  authors: Author[];
  contributions: (Span & { id: string })[];
};

/** One catalogued piece, merged from every list it appears in (by ref). */
export type Piece = {
  ref: string;
  edition: string;
  year: number;
  month?: number;
  page: number;
  /** Own title, when published and different from the series name. */
  title?: string;
  series?: string;
  part?: number;
  authors: string[];
  individual: boolean;
  /** Article id for the in-site article page, when known. */
  aid?: string;
  /** In a children's or readers' section: listed by edition and page only. */
  protectedPiece: boolean;
};

export type CatalogueIndex = {
  data: Catalogue;
  seriesById: Map<string, Series>;
  authorById: Map<string, Author>;
  pieces: Piece[];
  piecesByEdition: Map<string, Piece[]>;
  /** Every year from the first edition to the last. */
  years: number[];
  /** Editions in the site archive per year (0: none archived yet). */
  archivedPerYear: Map<number, number>;
  /** Instalments per year, per series id. */
  seriesYears: Map<string, Map<number, number>>;
  authorYears: Map<string, Map<number, number>>;
  latestYear: number;
};

export const PROTECTED_AUDIENCES = new Set(["children", "readers"]);

export function isProtectedSeries(series: Series | undefined): boolean {
  return !!series?.audience && PROTECTED_AUDIENCES.has(series.audience);
}

let pending: Promise<CatalogueIndex> | null = null;

/** Fetches and indexes the catalogue once per visit. */
export function loadCatalogue(): Promise<CatalogueIndex> {
  if (!pending) {
    pending = fetch(assetUrl("data/catalogue.json"), { headers: { Accept: "application/json" } })
      .then((res) => {
        if (!res.ok) throw new Error(`catalogue ${res.status}`);
        return res.json() as Promise<Catalogue>;
      })
      .then(buildIndex)
      .catch((err: unknown) => {
        pending = null;
        throw err;
      });
  }
  return pending;
}

function yearCounts(entries: CatalogueEntry[]): Map<number, number> {
  const out = new Map<number, number>();
  for (const e of entries) out.set(e.year, (out.get(e.year) ?? 0) + 1);
  return out;
}

const editionOrder = new Map(
  [...sortedIssues()].reverse().map((issue, index) => [issue.id, index] as const),
);

/** Chronological order of edition ids (as the site lists them); unknown ids last. */
export function compareEditions(a: string, b: string): number {
  return (editionOrder.get(a) ?? Number.MAX_SAFE_INTEGER) - (editionOrder.get(b) ?? Number.MAX_SAFE_INTEGER) || a.localeCompare(b);
}

export function buildIndex(data: Catalogue): CatalogueIndex {
  const seriesById = new Map(data.series.map((s) => [s.id, s]));
  const authorById = new Map(data.authors.map((a) => [a.id, a]));
  const byRef = new Map<string, Piece>();

  const piece = (e: CatalogueEntry): Piece => {
    let p = byRef.get(e.ref);
    if (!p) {
      p = {
        ref: e.ref,
        edition: e.edition,
        year: e.year,
        month: e.month,
        page: e.page,
        authors: [],
        individual: false,
        protectedPiece: false,
      };
      byRef.set(e.ref, p);
    }
    if (e.title && !p.title) p.title = e.title;
    if (e.aid && !p.aid) p.aid = e.aid;
    if (e.part !== undefined && p.part === undefined) p.part = e.part;
    if (e.contribution === "individual") p.individual = true;
    for (const id of e.authors ?? []) if (!p.authors.includes(id)) p.authors.push(id);
    return p;
  };

  for (const s of data.series) {
    for (const e of s.entries) {
      const p = piece(e);
      p.series ??= s.id;
      if (isProtectedSeries(s)) p.protectedPiece = true;
    }
  }
  for (const a of data.authors) {
    for (const e of a.entries) {
      const p = piece(e);
      if (e.series) p.series ??= e.series;
      if (!p.authors.includes(a.id)) p.authors.push(a.id);
    }
  }
  for (const c of data.contributions) {
    for (const e of c.entries) {
      const p = piece(e);
      if (e.series) p.series ??= e.series;
      p.individual = true;
    }
  }

  const pieces = [...byRef.values()].sort((a, b) => compareEditions(a.edition, b.edition) || a.page - b.page);
  const piecesByEdition = new Map<string, Piece[]>();
  for (const p of pieces) {
    const list = piecesByEdition.get(p.edition);
    if (list) list.push(p);
    else piecesByEdition.set(p.edition, [p]);
  }

  const archivedPerYear = new Map<number, number>();
  for (const issue of issues) archivedPerYear.set(issue.year, (archivedPerYear.get(issue.year) ?? 0) + 1);
  const knownYears = [...archivedPerYear.keys(), ...pieces.map((p) => p.year)];
  const firstYear = Math.min(...knownYears);
  const latestYear = Math.max(...knownYears);
  const years = Array.from({ length: latestYear - firstYear + 1 }, (_, i) => firstYear + i);

  return {
    data,
    seriesById,
    authorById,
    pieces,
    piecesByEdition,
    years,
    archivedPerYear,
    seriesYears: new Map(data.series.map((s) => [s.id, yearCounts(s.entries)])),
    authorYears: new Map(data.authors.map((a) => [a.id, yearCounts(a.entries)])),
    latestYear,
  };
}

let vocabularyCache: { index: CatalogueIndex; words: Map<string, string> } | null = null;

/**
 * Printed spellings of the words in series names, titles and author names,
 * keyed by their folded form (foldText). Transliteration often offers a near
 * spelling (భగవద్గిత); this finds the one the magazine prints (భగవద్గీత).
 */
export function catalogueVocabulary(index: CatalogueIndex): ReadonlyMap<string, string> {
  if (vocabularyCache?.index === index) return vocabularyCache.words;
  const counts = new Map<string, Map<string, number>>();
  const add = (text: string | null | undefined) => {
    for (const word of (text ?? "").split(/[\s\-–—.,;:!?'"“”‘’()[\]/|॥।]+/)) {
      if (word.length < 2 || !/[\u0C00-\u0C7F]/.test(word)) continue;
      const key = foldText(word);
      const byWord = counts.get(key) ?? new Map<string, number>();
      byWord.set(word, (byWord.get(word) ?? 0) + 1);
      counts.set(key, byWord);
    }
  };
  for (const s of index.data.series) {
    add(s.name);
    for (const e of s.entries) add(e.title);
  }
  for (const a of index.data.authors) {
    add(a.name);
    for (const e of a.entries) add(e.title);
  }
  for (const c of index.data.contributions) for (const e of c.entries) add(e.title);
  const words = new Map<string, string>();
  for (const [key, byWord] of counts) {
    words.set(key, [...byWord.entries()].sort((a, b) => b[1] - a[1])[0][0]);
  }
  vocabularyCache = { index, words };
  return words;
}

/** The printed spelling of the first candidate the catalogue knows, else the first candidate. */
export function preferPrinted(candidates: readonly string[], vocabulary: ReadonlyMap<string, string> | null): string[] {
  const out: string[] = [];
  for (const c of candidates) {
    const printed = vocabulary?.get(foldText(c)) ?? c;
    if (!out.includes(printed)) out.push(printed);
  }
  // Spellings the catalogue prints go first, in the order they were offered.
  const known = out.filter((w) => vocabulary?.has(foldText(w)) && vocabulary.get(foldText(w)) === w);
  return [...known, ...out.filter((w) => !known.includes(w))];
}
