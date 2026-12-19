/**
 * Test fixtures: the real D1 schema (schema/*.sql, rendered like
 * scripts/export_d1.py does) with a few synthetic editions, and a small
 * synthetic PDF in R2. No real magazine text or names.
 */
import { createExecutionContext, waitOnExecutionContext } from "cloudflare:test";
import { env, exports } from "cloudflare:workers";
import type { Env } from "../src/env.ts";
import worker from "../src/index.ts";
import ftsSql from "../schema/fts.sql?raw";
import trigramSql from "../schema/fts_trigram.sql?raw";
import tablesSql from "../schema/tables.sql?raw";

export const TELUGU_TOKENCHARS = Array.from({ length: 0x80 }, (_, i) => String.fromCodePoint(0x0c00 + i)).join("");

export function render(sql: string): string {
  return sql.replaceAll("{{TELUGU_TOKENCHARS}}", TELUGU_TOKENCHARS).replaceAll("{{PGSZ}}", "4000");
}

/** Splits the schema templates into statements (no ';' occurs inside their strings). */
export function statements(sql: string): string[] {
  return sql
    .split("\n")
    .filter((line) => !line.trim().startsWith("--"))
    .join("\n")
    .split(/;\s*$/m)
    .map((s) => s.trim())
    .filter(Boolean);
}

async function runAll(db: D1Database, sql: string): Promise<void> {
  for (const s of statements(render(sql))) await db.prepare(s).run();
}

const PAGE3 = "స్వామి ప్రేమ గురించి ఒక చిన్న కథ. ఇది మూడవ పుట.\n\n";
const PAGE4 = "నాల్గవ పుట: సత్యం ధర్మం శాంతి. అందరినీ ప్రేమించండి.";
/** The readable fixture article's paragraphs: prose, then two verse lines. */
export const VIEW_PARAGRAPHS = ["స్వామి ప్రేమ గురించి ఒక చిన్న కథ. ఇది మూడవ పుట.", "సత్యం ధర్మం\nశాంతి ప్రేమ"] as const;

/** Row ids are year-major, as scripts/export_d1.py writes them (YEAR_ID_STRIDE). */
export const rid = (year: number, n: number): number => year * 100_000 + n;

export const FIXTURE = {
  editions: [
    ["2002-01", 2002, 1, "01", "SSBM Jan 2002"],
    ["2002-02", 2002, 2, "02", "SSBM Feb 2002"],
    ["2013-05", 2013, 5, "05", "SSBM May 2013"],
    ["2020-special-gurutarangini", 2020, null, "special-gurutarangini", "Special 2020"],
  ],
  // credit / credit_names (decision D): a made-up serial author, an unnamed
  // individual contribution, and two pieces without a byline. The last
  // column is readable (the article view shows the first one as text).
  articles: [
    [rid(2002, 1), "2002-01", "01_prema", "ప్రేమ కథ", "స్వామి కథ", 3, 4, JSON.stringify([[3, 0], [4, PAGE3.length]]), PAGE3 + PAGE4, "serial", JSON.stringify(["రచయిత ఒకరు"]), 1],
    [rid(2002, 2), "2002-02", "02_satyam", "సత్యం", null, 5, 5, JSON.stringify([[5, 0]]), "సత్యమే దైవం. Sai said satyam is god.", "individual", null, 0],
    [rid(2013, 1), "2013-05", "03_dharmam", "ధర్మం", null, 7, 8, JSON.stringify([[7, 0]]), "ధర్మం గురించి. స్వామి మాటలు విందాం.", null, null, 0],
    [rid(2020, 1), "2020-special-gurutarangini", "04_shanti", "శాంతి", null, 2, 2, null, "శాంతి మంత్రం. ప్రేమ ప్రేమ ప్రేమ.", null, null, 0],
  ],
  // article_view (GET /api/article/:id), with public ids as the export makes
  // them: id, edition, page, page_end, title, series id, name, gloss, credit,
  // credit_names, readable, reason, paragraphs (JSON list).
  views: [
    ["2002-01-a01", "2002-01", 3, 4, "ప్రేమ కథ", "swami-katha", "స్వామి కథ", "Stories of Swami", "serial",
      JSON.stringify(["రచయిత ఒకరు"]), 1, null, JSON.stringify([VIEW_PARAGRAPHS[0], VIEW_PARAGRAPHS[1]])],
    ["2002-02-a01", "2002-02", 5, null, null, null, null, null, "individual", null, 0, "withheld", null],
    ["2013-05-a01", "2013-05", 7, 8, "ధర్మం", "swami-sandesam", "స్వామి సందేశం", null, null, null, 0, "low_quality", null],
    ["2013-05-a02", "2013-05", 9, 9, "పాడైన వరుస", null, null, null, null, null, 1, null, "not a list"],
    ["2020-special-gurutarangini-a100", "2020-special-gurutarangini", 2, 2, "శాంతి", null, null, null, null, null, 0,
      "no_text", null],
  ],
  catalog: [
    [rid(2002, 1), "2002-01-cat-0001", "2002-01", rid(2002, 1), "heading", "ప్రేమ కథ", 3, null],
    [rid(2002, 2), "2002-01-cat-0002", "2002-01", rid(2002, 1), "series", "స్వామి కథ", 3, null],
    [rid(2002, 3), "2002-01-cat-0003", "2002-01", rid(2002, 1), "author", "రచయిత ఒకరు", 4, null],
    [rid(2002, 4), "2002-02-cat-0001", "2002-02", rid(2002, 2), "heading", "సత్యం", 5, null],
    [rid(2013, 1), "2013-05-cat-0001", "2013-05", rid(2013, 1), "heading", "ధర్మం", 7, null],
    [rid(2013, 2), "2013-05-cat-0002", "2013-05", rid(2013, 1), "series", "స్వామి సందేశం", 7, 12],
    [rid(2020, 1), "2020-special-gurutarangini-cat-0001", "2020-special-gurutarangini", rid(2020, 1), "heading", "శాంతి", 2, null],
  ],
  page4Offset: PAGE3.length,
} as const;

export async function seedDatabase(db: D1Database = env.DB): Promise<void> {
  await runAll(db, tablesSql);
  const batch: D1PreparedStatement[] = [];
  for (const e of FIXTURE.editions) {
    batch.push(db.prepare("INSERT INTO editions (id, year, month, slug, title) VALUES (?, ?, ?, ?, ?)").bind(...e));
  }
  for (const a of FIXTURE.articles) {
    batch.push(
      db
        .prepare(
          "INSERT INTO articles (id, edition_id, article_id, title, series, start_page, end_page, page_starts, body, credit, credit_names, readable) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        )
        .bind(...a),
    );
  }
  for (const v of FIXTURE.views) {
    batch.push(
      db
        .prepare(
          "INSERT INTO article_view (id, edition_id, page, page_end, title, series_id, series_name, series_gloss, credit, credit_names, readable, reason, paragraphs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        )
        .bind(...v),
    );
  }
  for (const c of FIXTURE.catalog) {
    batch.push(
      db
        .prepare(
          "INSERT INTO catalog (id, entry_id, edition_id, article_ref, kind, text, page, series_number) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        )
        .bind(...c),
    );
  }
  batch.push(
    db.prepare(
      "INSERT INTO meta (key, value) VALUES ('data_version', 'test'), ('editions', '4'), ('articles', '4'), " +
        "('catalog', '7'), ('authors', 'none'), ('source_sha256', 'abc'), ('exported_at', '2026-01-01T00:00:00Z')",
    ),
  );
  await db.batch(batch);
  await runAll(db, ftsSql);
  await runAll(db, trigramSql);
}

/** Adds n articles and n catalogue headings (2002, one edition) that all contain `word`, and re-indexes. */
/**
 * n articles (and catalogue headings) in 2002-09 that contain `word`.
 * extraEvery: [extra word, step] also puts the extra word into every
 * step-th article (rounded), e.g. 40 of 300 with step 7.5.
 */
export async function seedBulk(
  word: string,
  n: number,
  opts: { extraEvery?: [string, number] } = {},
  db: D1Database = env.DB,
): Promise<void> {
  const batch: D1PreparedStatement[] = [
    db.prepare("INSERT INTO editions (id, year, month, slug, title) VALUES ('2002-09', 2002, 9, '09', 'SSBM Sep 2002')"),
  ];
  const [extraWord, step] = opts.extraEvery ?? ["", 0];
  const extra = (i: number): string =>
    step && Math.floor(i / step) !== Math.floor((i + 1) / step) ? ` ${extraWord} వచ్చింది.` : "";
  for (let i = 0; i < n; i++) {
    batch.push(
      db
        .prepare(
          "INSERT INTO articles (id, edition_id, article_id, title, series, start_page, end_page, page_starts, body) VALUES (?, '2002-09', ?, 'బల్క్', NULL, 1, 1, NULL, ?)",
        )
        .bind(rid(2002, 100 + i), `2002-09-a${i}`, `${word} ఒకటి రెండు మూడు ${i}.${extra(i)}`),
      db
        .prepare(
          "INSERT INTO catalog (id, entry_id, edition_id, article_ref, kind, text, page, series_number) VALUES (?, ?, '2002-09', ?, 'heading', ?, 1, NULL)",
        )
        .bind(rid(2002, 100 + i), `2002-09-cat-${i}`, rid(2002, 100 + i), `${word} ${i}`),
    );
  }
  await db.batch(batch);
  for (const table of ["catalog_fts", "catalog_kind_fts", "articles_fts", "articles_body_fts"]) {
    await db.prepare(`INSERT INTO ${table}(${table}) VALUES ('rebuild')`).run();
  }
}

/** A small byte pattern that starts like a PDF; every byte position is distinct mod 251. */
export const PDF_BYTES = (() => {
  const head = new TextEncoder().encode("%PDF-1.4\n");
  const bytes = new Uint8Array(3000);
  bytes.set(head);
  for (let i = head.length; i < bytes.length; i++) bytes[i] = i % 251;
  return bytes;
})();

export const PDF_KEY = "issues/2002/01.pdf";

export async function seedBucket(bucket: R2Bucket = env.PDFS): Promise<void> {
  await bucket.put(PDF_KEY, PDF_BYTES, { httpMetadata: { contentType: "application/pdf" } });
}

let ipCounter = 0;
/** A fresh client IP, so rate-limit counters never leak between test cases. */
export function freshIp(): string {
  ipCounter += 1;
  return `198.51.100.${ipCounter}`;
}

export const ORIGIN = "https://archive.example";

/** Calls the Worker the way a same-site browser page would (unless headers say otherwise). */
export function call(path: string, init: RequestInit & { ip?: string } = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (!headers.has("CF-Connecting-IP")) headers.set("CF-Connecting-IP", init.ip ?? freshIp());
  const main = (exports as unknown as { default: Fetcher }).default;
  return main.fetch(new Request(new URL(path, ORIGIN), { ...init, headers }));
}

/** Calls the Worker's handler directly with a modified environment (vars or bindings). */
export async function callWith(
  overrides: Partial<Record<keyof Env, unknown>>,
  path: string,
  init: RequestInit & { ip?: string } = {},
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (!headers.has("CF-Connecting-IP")) headers.set("CF-Connecting-IP", init.ip ?? freshIp());
  const request = new Request(new URL(path, ORIGIN), { ...init, headers });
  const ctx = createExecutionContext();
  const res = await worker.fetch!(
    request as Request<unknown, IncomingRequestCfProperties>,
    { ...env, ...overrides } as Env,
    ctx,
  );
  await waitOnExecutionContext(ctx);
  return res;
}

export const sameOrigin = { "Sec-Fetch-Site": "same-origin", Referer: `${ORIGIN}/archive/2002/01` };

export async function bodyBytes(res: Response): Promise<Uint8Array> {
  return new Uint8Array(await res.arrayBuffer());
}
