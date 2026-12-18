-- Substring index over article bodies (P2 full text). Needs the FTS5
-- trigram tokenizer; without it the Worker falls back to a slower scan.
CREATE VIRTUAL TABLE articles_body_fts USING fts5(
  body,
  content='articles',
  content_rowid='id',
  tokenize='trigram'
);
INSERT INTO articles_body_fts(articles_body_fts, rank) VALUES ('pgsz', {{PGSZ}});
INSERT INTO articles_body_fts(articles_body_fts) VALUES ('rebuild');
