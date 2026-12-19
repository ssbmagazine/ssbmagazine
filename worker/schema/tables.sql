-- Search tables for D1 (public site). Only what /api/search needs: no page
-- layouts, images, file paths or QA data, and no author names except
-- serial authors from the allowlist (decision D).
-- Rendered into 01_tables.sql by scripts/export_d1.py; re-running it
-- replaces the previous import.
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
  credit_names TEXT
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
