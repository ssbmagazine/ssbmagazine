-- Search and article tables for D1 (public site). Only what /api/search and
-- /api/article need: no page layouts, images, file paths or QA data, and no
-- author names except serial authors from the allowlist (decision D).
-- Rendered into 01_tables.sql by scripts/export_d1.py; re-running it
-- replaces the previous import.
DROP TABLE IF EXISTS article_view;
DROP TABLE IF EXISTS articles_body_fts;
DROP TABLE IF EXISTS articles_fts;
DROP TABLE IF EXISTS catalog_kind_fts;
DROP TABLE IF EXISTS catalog_fts;
DROP TABLE IF EXISTS catalog;
DROP TABLE IF EXISTS articles;
DROP TABLE IF EXISTS editions;
DROP TABLE IF EXISTS meta;

CREATE TABLE meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE editions (
  id TEXT PRIMARY KEY,
  year INTEGER NOT NULL,
  month INTEGER,
  slug TEXT NOT NULL,
  title TEXT NOT NULL
) WITHOUT ROWID;

-- page_starts: JSON [[page, character offset in body], ...] so a hit can
-- open the reader on the right page.
-- credit (decision D): 'serial' when a serial author from the allowlist is
-- credited (credit_names: JSON list of their names), 'individual' for any
-- other bylined piece (never a name), NULL when no byline was found.
-- readable: 1 when /api/article shows the piece as text (article_view).
CREATE TABLE articles (
  id INTEGER PRIMARY KEY,
  edition_id TEXT NOT NULL,
  article_id TEXT NOT NULL,
  title TEXT NOT NULL,
  series TEXT,
  start_page INTEGER,
  end_page INTEGER,
  page_starts TEXT,
  body TEXT NOT NULL,
  credit TEXT,
  credit_names TEXT,
  readable INTEGER NOT NULL DEFAULT 0
);

-- kind: heading | author | series. article_ref points at articles.id.
CREATE TABLE catalog (
  id INTEGER PRIMARY KEY,
  entry_id TEXT NOT NULL,
  edition_id TEXT NOT NULL,
  article_ref INTEGER,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  page INTEGER,
  series_number INTEGER
);

-- /api/article/:id: one row per article, read by its public id (a single
-- primary-key lookup). WITHOUT ROWID: the row is stored in the key's b-tree,
-- so the import writes one row per article and no separate index.
-- title NULL: withheld. series_*: the catalogue's series (id, name, gloss).
-- readable 1: paragraphs holds the text as a JSON list of strings (the
-- scrubbed body cut to the piece's own heading; a "\n" inside one keeps
-- verse or list lines); 0: reason is withheld | low_quality | no_text and
-- paragraphs is NULL (scripts/export_d1.py, article_view()).
CREATE TABLE article_view (
  id TEXT PRIMARY KEY,
  edition_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  page_end INTEGER,
  title TEXT,
  series_id TEXT,
  series_name TEXT,
  series_gloss TEXT,
  credit TEXT,
  credit_names TEXT,
  readable INTEGER NOT NULL,
  reason TEXT,
  paragraphs TEXT
) WITHOUT ROWID;
