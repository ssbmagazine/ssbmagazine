-- Word indexes (unicode61). Every character of the Telugu block is a token
-- character, as in db_manager.py, so vowel signs do not split words.
-- The token-character list (U+0C00..U+0C7F) and page size are filled in
-- by scripts/export_d1.py and by the tests.
-- External content: the text is stored once, in catalog/articles.
-- catalog_fts indexes the text only, so it ranks exactly like the Python
-- search. catalog_kind_fts also indexes the kind and serves searches with a
-- kind filter, which is then applied inside the index ("text : (...) AND
-- kind : author") instead of reading every match. Its rank gives the kind
-- column no weight; only the row length counts one token more, so its order
-- can differ slightly from Python's. The catalogue is small: the second
-- index costs about 3,600 rows on import.
CREATE VIRTUAL TABLE catalog_fts USING fts5(
  text,
  content='catalog',
  content_rowid='id',
  tokenize="unicode61 tokenchars '{{TELUGU_TOKENCHARS}}'"
);
CREATE VIRTUAL TABLE catalog_kind_fts USING fts5(
  text,
  kind,
  content='catalog',
  content_rowid='id',
  tokenize="unicode61 tokenchars '{{TELUGU_TOKENCHARS}}'"
);
CREATE VIRTUAL TABLE articles_fts USING fts5(
  title,
  series,
  body,
  content='articles',
  content_rowid='id',
  tokenize="unicode61 tokenchars '{{TELUGU_TOKENCHARS}}'"
);
INSERT INTO catalog_fts(catalog_fts, rank) VALUES ('pgsz', {{PGSZ}});
INSERT INTO catalog_kind_fts(catalog_kind_fts, rank) VALUES ('pgsz', {{PGSZ}});
INSERT INTO catalog_kind_fts(catalog_kind_fts, rank) VALUES ('rank', 'bm25(1.0, 0.0)');
INSERT INTO articles_fts(articles_fts, rank) VALUES ('pgsz', {{PGSZ}});
INSERT INTO catalog_fts(catalog_fts) VALUES ('rebuild');
INSERT INTO catalog_kind_fts(catalog_kind_fts) VALUES ('rebuild');
INSERT INTO articles_fts(articles_fts) VALUES ('rebuild');
