# Cloudflare Worker: site, edition PDFs and search

One Worker on Cloudflare's free plan serves the whole archive:

| Path | Served by | What it does |
| --- | --- | --- |
| everything else | Workers Static Assets | The built SPA. Unknown paths get `index.html` (SPA fallback). Security headers come from the generated `_headers` file. These requests do not run the Worker and are not counted as Worker requests. |
| `GET/HEAD /pdf/issues/YYYY/<slug>.pdf` | `src/pdf.ts` | Streams an edition PDF from the private R2 bucket. Supports single byte ranges (206/416), `If-None-Match` (304), `If-Range`, HEAD and long caching. Only keys of the form `issues/YYYY/MM.pdf` or `issues/YYYY/special-<name>.pdf` are accepted. Requests from other websites are refused (light hotlink protection). |
| `GET /api/search` | `src/search.ts` | Catalogue and full-text search from D1. A port of `db_manager.py` / `search_ui.py` in `ssbm-extraction-index-search`. |
| `GET /api/suggest` | `src/suggest.ts` | Phonetic typing suggestions (Latin letters to Telugu). **Off by default** (see "Open decisions"). |
| `GET /api/health` | `src/index.ts` | `{"ok":true,...}`. With `?deep=1` it also queries D1 and returns the data version and the edition, article and catalogue counts (nothing else from the export). |

The `/api/*` routes are same-origin only: a request with a foreign `Origin` or `Referer` gets 403, and no CORS headers are ever sent. PDF and API responses each get their own security headers (`src/security.ts`).

Nothing here needs a Cloudflare account until the deploy steps. Local development runs entirely on your machine (Miniflare).

## Folder layout

```
worker/
  wrangler.jsonc        Worker config: bindings, rate limits, vars
  src/                  Worker code (TypeScript)
  schema/               D1 schema templates (tables, FTS5, trigram FTS5)
  scripts/
    build-site.mjs      builds the SPA into .site-dist/ with base "/" and writes _headers
    export_d1.py        ssbm_archive.db -> D1 SQL files in .d1-export/ (privacy scrub included)
    load-d1.mjs         runs the export against local (or remote) D1; checks it before a remote load
    seed-local-r2.mjs   copies edition PDFs into the local R2 emulator
    parity.py           compares /api/search with the Python search
  test/                 vitest tests (run inside workerd)
```

`.site-dist/`, `.d1-export/`, `.wrangler/` and `node_modules/` are generated and gitignored.

## Local development

Requires Node 22.19 or later (tested on Node 26) and Python 3.9 or later (standard library only).

```sh
cd ssbmagazine && npm ci            # the site's own dependencies (Vite, React)
cd worker && npm ci                 # wrangler, vitest, workers types
export WRANGLER_SEND_METRICS=false  # optional: no wrangler telemetry

# 1. Search data: export from the search repo's database, then load it into local D1.
python3 scripts/export_d1.py ../../ssbm-extraction-index-search/ssbm_archive.db
npm run d1:load:local

# 2. PDFs: copy edition PDFs into the local R2 emulator (reads public/issues-web).
npm run r2:seed:local -- --year 2002    # or no --year for every edition; --masters for public/issues

# 3. Run. The build command (scripts/build-site.mjs) runs first.
npm run dev                            # http://localhost:8787
```

`npm run dev` rebuilds and reloads when `worker/src` or the site's `src` changes. Local state (D1, R2) lives in `worker/.wrangler/state`. To keep it elsewhere, pass the same `--persist-to DIR` to `wrangler dev`, `load-d1.mjs` and `seed-local-r2.mjs`.

Useful local flags: `npx wrangler dev --var DEBUG_METRICS:true` adds `debug.rowsRead` to search responses. `--var SUGGEST_MODE:local` turns on suggestions from the built-in word list.

The GitHub Pages build is unchanged. `vite.config.ts` uses base `/ssbmagazine/` unless `VITE_BASE` is set; `build-site.mjs` sets `VITE_BASE=/` and `VITE_PDF_BASE=/pdf/`.

`build-site.mjs` publishes only files that git tracks under `public/` (it runs `git ls-files`, so git must be installed). Untracked or ignored files there (drafts, exports, `.DS_Store`) are left out and listed in a warning; edition PDFs (`public/issues`, `public/issues-web`, `*.pdf`) are always left out, because they are served from R2.

## Search data: export and import

`scripts/export_d1.py` opens `ssbm_archive.db` read-only and writes these files to `worker/.d1-export/`:

| File | Contents |
| --- | --- |
| `01_tables.sql` | drop and re-create `meta`, `editions`, `articles`, `catalog` |
| `02_data.sql` | rows as multi-row INSERTs, each statement under 90 KB (D1's limit is 100 KB); long bodies are appended in chunks |
| `03_fts.sql` | FTS5 `unicode61` indexes (whole words, Telugu letters kept together), then `rebuild` |
| `04_fts_trigram.sql` | FTS5 `trigram` index over article bodies (substring search), then `rebuild` |
| `manifest.json` | counts, sizes, options, SHA-256 of each SQL file, privacy counts, and `meta.data_version` (a hash of the exported data) |
| `privacy_review.json` | places a person should check before a public load: edition, article id or catalogue kind, page, reason and how often the name occurs. Never the text or the name itself. |

Only what `/api/search` needs is exported: editions, article titles, series, page ranges, bodies and catalogue entries. File paths, page layouts, QA data and author lists are never exported. Editions that are not in the site's catalogue (`src/data/issues.json`) are skipped.

Article ids are opaque (`2003-05-a07`); the source ids are built from titles and are not exported. Row ids are year-major (`year × 100000 + n`), so the Worker can turn a year or decade scope into a row-id range that FTS5 applies inside the index (see "Free plan limits budget").

**Privacy defaults.** Children's names must not appear in public output, and the catalogue cannot yet tell a child's byline from an adult contributor's. So by default:

- catalogue entries of kind `author` are not exported (`--authors-allowlist FILE` exports only the names listed in FILE, one per line);
- byline lines are removed from article bodies: lines that are a detected author name of that article (or a short line that starts with one), dash-led lines (`- name, town.`) anywhere in an article, and lines with a school grade or a Balvikas student/group marker (`9వ తరగతి`, `7th class`, `బాలవికాస్ విద్యార్థి`);
- detected author names are blanked (`…`) wherever they occur: bodies, titles, series and catalogue text;
- catalogue entries that carry a school grade are dropped.

Names that occur in many editions (serial contributors, or a common word that the catalogue tagged as a name) and names that are also section titles are not blanked; they are listed in `privacy_review.json` instead. On the full archive (156 editions) the export drops 4,720 lines (about 1.8% of the body text), blanks 1,481 names and lists 635 review items. It checks itself afterwards and stops if any grade line or blank-able name is left.

This is pattern-based and cannot catch everything, so a person must look at the review list before the first public load (see "Deploying", step 6). `--unsafe-include-all-authors`, `--keep-bylines` and `--keep-source-ids` exist only for the local parity check; `load-d1.mjs` never loads such an export into a remote database.

Other options: `--check-db FILE` also builds a SQLite copy and runs the FTS integrity check; `--no-trigram` leaves out the trigram index; `--search-repo DIR` sets where `telugu_normalize.py` is found (used for page mapping); `--pgsz N` sets the FTS5 page size (default 16000 bytes: D1 bills rows, and each index page is one row, so larger pages mean fewer rows). Run `python3 scripts/export_d1.py --help` for the full list.

Re-run the export whenever the search database is rebuilt. Then:

1. load it (`npm run d1:load:local`; for the deployed database see "Deploying", step 6);
2. set `DATA_VERSION` in `wrangler.jsonc` to the manifest's `meta.data_version`, so cached search responses from the old data are not reused.

While an import runs, the tables are dropped and refilled, so search can return errors or partial results for a minute or two. Load the export before deploying a Worker that expects its tables (this version adds `catalog_kind_fts`).

**Checks before a remote load** (`node scripts/load-d1.mjs --check` runs only these):

- an export made with a local-only option is always refused;
- the SQL files must match the SHA-256 sums in the manifest (no edits after the export);
- the manifest must carry the privacy counts, and the self-check must have found nothing left;
- if `privacy_review.json` lists items, the load needs `--reviewed`, meaning a person has checked them.

### Search API

`GET /api/search?q=...` takes these parameters. Invalid input gets `400 {"error":"<code>","detail":"..."}`.

| Parameter | Values | Default |
| --- | --- | --- |
| `q` | 1 to 8 words, at most 100 characters | required |
| `mode` | `catalog` (titles, series, catalogue entries) or `fulltext` (article bodies) | `catalog` |
| `exact` | `1`: whole words or the exact phrase. `0`: catalogue prefix match, or full-text substring match (trigram). | `0` |
| `kind` | `heading`, `author`, `series` (catalogue only) | all kinds |
| `scope` | `all`, a decade such as `2000s`, or a year such as `2003` | `all` |
| `limit` | 1 to 50 | 20 |
| `page` | 1 to 20, and `page × limit` at most 200 (else `400 page_too_deep`) | 1 |

Response: `{query, page, limit, hasMore, engine, notices, results[]}`. `hasMore` is false on the last page that can be asked for.

- `engine` is `fts5` (word index) or `fts5-trigram` (substring index).
- `notices` may contain:
  - `short_terms`: a substring search made only of words under 3 letters (too short for the trigram index) was answered from the word index, as word beginnings. Short words next to longer ones are checked as plain substrings.
  - `substring_unavailable`: the trigram index is missing (a D1 without the tokenizer, or an import in progress), so the substring search was answered as word beginnings. The Worker looks for the index again after 60 seconds. These answers are not cached.
- Each result has `kind` (`heading`/`author`/`series`/`article`), `edition {id, year, month, slug, title}`, `article {id, title}` or null, `page` (the reader page to open, 1-based, when known; for full text, the page of the highlighted passage), and `snippet` (a list of `{text, match}` parts; render `match: true` parts highlighted, and never as HTML).
- Each result has `kind` (`heading`/`author`/`series`/`article`), `edition {id, year, month, slug, title}`, `article {id, title}` or null, `page` (the reader page to open, 1-based, when known), and `snippet` (a list of `{text, match}` parts; render `match: true` parts highlighted, and never as HTML).
- Catalogue results also carry `text`, `series` and `seriesNumber`. Full-text results carry `pages: [first, last]`.

Successful responses are cached at the edge for `SEARCH_CACHE_SECONDS` (Cache API; custom domain only, see "Limits").

`GET /api/suggest?q=<latin letters>&num=<1-8>` returns `{q, suggestions: [{value, label, kind}], source}` when enabled, and 404 `suggest_disabled` when off.

## Tests and parity check

```sh
npm test            # vitest inside workerd: ranges, keys, hotlinking, rate limits, headers, search modes, injection
npm run typecheck   # tsc --noEmit
```

The tests use synthetic fixtures (no real names) and do not need `.site-dist`, a D1 export or a Cloudflare account. They include D1 rows-read checks for scopes, the catalogue kind filter and deep pages.

`scripts/parity.py` compares `/api/search` with the Python search on the same database (22 Telugu queries in 4 modes, plus extra cases). It needs an export that keeps everything the public export removes, so run it only in a scratch directory and delete that afterwards:

```sh
S=/tmp/ssbm-parity   # any scratch directory outside the repo
python3 scripts/export_d1.py ../../ssbm-extraction-index-search/ssbm_archive.db \
  --out $S/export --unsafe-include-all-authors --keep-bylines --keep-source-ids
node scripts/load-d1.mjs --dir $S/export --persist-to $S/state
npx wrangler dev --port 8788 --persist-to $S/state --var DEBUG_METRICS:true --var SEARCH_CACHE_SECONDS:0 &
npm run parity       # prints ids and counts only
rm -rf $S            # it contains children's names
```

Result on the full archive (156 editions, 94 query/mode combinations): the catalogue (every kind and scope) and substring full-text search match Python exactly. One case differs on purpose: `కథ` as a substring finds nothing in Python and is answered as word beginnings here (`short_terms`). Exact-word full-text search ranks some results differently (of 23 cases, 9 return the same 20 results in another order and 8 swap a few results), because the Worker's word index has no author column and FTS5's bm25 ranking depends on row length. The script reports these as expected and exits with status 1 only for other differences.

## Deploying (first time)

These steps need a Cloudflare account (the free plan is enough). Replace `<ACCOUNT_ID>`, `<DATABASE_ID>` and `<YOUR_DOMAIN>`. Run everything from `ssbmagazine/worker`.

1. **Log in.** `npx wrangler login` opens a browser. If the login can reach several accounts, add `"account_id": "<ACCOUNT_ID>"` to `wrangler.jsonc`, or export `CLOUDFLARE_ACCOUNT_ID=<ACCOUNT_ID>`.
2. **Turn on R2** in the dashboard (Storage & databases → R2). Cloudflare may ask you to subscribe to R2 or add a payment method even for free-tier use; usage within the free allowance below is not charged. Confirm what the screen says.
3. **Create the PDF bucket:** `npx wrangler r2 bucket create ssbmagazine-pdfs`. Leave public access (r2.dev URL and custom domains on the bucket) **off**. The Worker is the only way in.
4. **Upload the PDFs** (web copies from `public/issues-web`, keys `issues/YYYY/<slug>.pdf`):
   ```sh
   R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh          # all years
   YEARS="2002 2003" R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh
   ```
   Run it from `worker/` so `npx` finds this folder's wrangler. Wait until `public/issues-web` has every edition. The Worker sends `Content-Type: application/pdf` whatever content type the stored object has.
5. **Create the search database**, with India-friendly placement:
   ```sh
   npx wrangler d1 create ssbmagazine-search --location apac
   ```
   Copy the printed `database_id` into `wrangler.jsonc`, replacing `00000000-0000-0000-0000-000000000000` with `<DATABASE_ID>`.
6. **Export, review and load the search data:**
   ```sh
   python3 scripts/export_d1.py ../../ssbm-extraction-index-search/ssbm_archive.db
   node scripts/load-d1.mjs --check     # lists what still needs a person's review
   ```
   Open `.d1-export/privacy_review.json` and check each place it lists (edition, article id or catalogue kind, page) in a local copy of the search (`npm run d1:load:local`, `npm run dev`). If a child's name or byline shows, fix the source data (or add the rule to `export_d1.py`) and export again. When the list is checked:
   ```sh
   node scripts/load-d1.mjs --remote --reviewed
   ```
   The remote load prints the rows D1 reports as written. If `03_fts.sql` or `04_fts_trigram.sql` is refused by the remote import, run their statements one at a time with `npx wrangler d1 execute ssbmagazine-search --remote --command "<statement>"` (both files are short).
7. **Check the substring index** on the deployed database:
   ```sh
   npx wrangler d1 execute ssbmagazine-search --remote \
     --command "SELECT count(*) AS n FROM articles_body_fts WHERE articles_body_fts MATCH '\"సాయి\"'"
   ```
   A number (even 0) means it works. If the trigram tokenizer is missing, re-export with `--no-trigram` and load again. Without the index, substring searches are answered as word beginnings (notice `substring_unavailable`).
8. **Set `DATA_VERSION`** in `wrangler.jsonc` to `meta.data_version` from `.d1-export/manifest.json`.
9. **Deploy:** `npx wrangler deploy`. The build command runs first. Wrangler prints the `https://ssbmagazine.<subdomain>.workers.dev` address.
10. **Smoke test:**
    - `https://…/api/health?deep=1` returns `"ok":true`;
    - `https://…/api/search?q=సాయి&mode=fulltext` returns results;
    - opening an edition in the reader loads its PDF.
11. **Custom domain** (when decided): add the domain to Cloudflare (DNS on Cloudflare), then go to Workers & Pages → ssbmagazine → Settings → Domains & Routes → Add → Custom domain. After that you can set `"workers_dev": false`. Under SSL/TLS, turn on Always Use HTTPS. The Worker already sends HSTS (one year, no preload).
12. **If the rate-limit binding is unavailable on your plan** (deploy fails on `ratelimits`, or limits never trigger): remove the `ratelimits` block (the Worker fails open without it). Once a custom domain is set up, add a WAF rate-limiting rule for `/api/` under Security → WAF → Rate limiting rules.

Later updates:

- **New edition:** upload its PDF (step 4 with `YEARS=`), update `public/issues.json` in the site, and deploy (step 9).
- **New search data:** steps 6 to 9.

## Configuration (`vars` in `wrangler.jsonc`)

| Var | Default | Meaning |
| --- | --- | --- |
| `ALLOWED_ORIGINS` | empty | Extra sites (e.g. `https://portal.example.gov.in`) allowed to show this site in a frame and to link to edition PDFs. Same-origin is always allowed. |
| `SUGGEST_MODE` | `off` | `off`, `local` (built-in word list) or `google` (typed letters are sent to Google Input Tools). |
| `PDF_ALLOW_DIRECT` | `true` | Serve PDFs to requests with no `Referer`/`Origin`: typed or bookmarked addresses, links opened from apps. Requests from other websites are refused either way. |
| `PDF_CACHE_SECONDS` | `86400` | Browser cache lifetime for PDFs (`Cache-Control: public, max-age`). The Worker does not keep PDFs in an edge cache: every PDF request that reaches it reads R2. |
| `SEARCH_CACHE_SECONDS` | `300` | Edge cache lifetime for search responses (Cache API; 0 turns caching off). |
| `DATA_VERSION` | `dev` | Part of the search cache key; set it after every import. |
| `DEBUG_METRICS` | `false` | Adds D1 rows-read figures to search responses. Keep it off in production. |

Rate limits per client IP, per 60 seconds: PDFs 300 requests, search 30 units, suggest 120 requests. A search costs one unit per 20 results up to the page asked for (`page × limit`), at least one: page 1 of 20 costs 1, page 4 of 50 costs 10, because deeper pages read more D1 rows. Cloudflare keeps these counters per location, and they are approximate; the call that crosses the limit is still allowed. People behind one shared address (a school network, a mobile carrier) share one budget, so raise the search limit if classrooms are expected.

### Logs

Workers Logs keep only what the Worker writes itself: errors as a class (`schema`, `query`, `limit`, `timeout`, `unavailable`, an error name) and code locations, never the message, the search words or typed text. Invocation logs (one entry per request, with its URL) and traces are off, and `redact_query_string` removes query strings from anything that is kept. Cloudflare keeps Workers Logs for a few days on the free plan; check the current retention in the dashboard. These settings have not been checked on a deployed Worker yet.

## Free plan limits budget

Figures marked *measured* come from local runs (Miniflare/workerd) on a snapshot of the full search database (156 editions). D1 on Cloudflare has not been measured; its row counting may differ somewhat from the local figures.

| Limit (free plan) | Budget here |
| --- | --- |
| Workers: 100,000 requests/day | Only `/api/*` and `/pdf/*` run the Worker; pages, scripts, images and fonts are static assets and do not count. Opening an edition took 2 PDF requests in a headless browser (one 200, one 206 range). One search is one request. |
| Workers: 10 ms CPU per request | The handlers mostly wait on D1/R2 (waiting is not CPU time) and stream PDF bodies without reading them. Not measured on Cloudflare. |
| Workers: 3 MB script (compressed) | about 11 KB gzipped (*measured*, local esbuild bundle, not minified). |
| Static assets: 20,000 files, 25 MiB per file | 258 files, 35.5 MB (*measured*); PDFs are kept out of the asset upload. |
| D1: 500 MB per database | 47.5 MB as a SQLite file (*measured*, `--check-db`). |
| D1: 5 million rows read/day | Per search (*measured*, 770 search shapes): page 1 reads at most 83 rows (catalogue) or 62 (full text); a scope or kind with no matches reads 0; the deepest page allowed (results 181 to 200) reads at most 803. Every query starts from the FTS5 index, a scope is a row-id range inside the index and the kind is an indexed column, so no search reads rows it then throws away. That is at least 60,000 page-1 searches a day. Repeated searches are served from the edge cache on a custom domain. |
| D1: 100,000 rows written/day | One full import writes at least 36,800 rows (*measured*: rows in all tables after the import, FTS5 shadow tables included; FTS5 may write and delete more while it builds). About two full imports a day. Searches write nothing. |
| D1: 100 KB per statement, 50 queries per request | 202 statements, the largest 89,997 bytes (*measured*); a search runs 1 query (2 when the trigram index is missing). |
| R2: 10 GB-month storage | Web copies 488 MB for 127 editions so far; masters 790 MB for 156. |
| R2: 10 million Class B (read) ops/month | A plain PDF download is 1 op; a range or conditional request is 2 (head + get). |
| R2: 1 million Class A (write) ops/month | 1 per uploaded PDF. |
| R2 egress | free |

What one client can use: with the search rate limit (30 units a minute per IP), a client searching non-stop reads at most about 3,200 rows a minute, about 4.6 million a day. So one client alone stays under the daily limit, but several could reach it; the binding cannot set a daily cap.

What happens at a limit: if D1's daily read limit is reached, search returns `503 search_unavailable` until the daily reset, while pages and PDFs keep working. If the Worker request limit is reached, `/pdf/*` and `/api/*` fail until the reset, but the site's pages still load.

The Cache API (search response cache) works on a custom domain. On `*.workers.dev` it may not store anything, which only means more D1 reads.

## Open decisions

- **Phonetic typing suggestions** (`SUGGEST_MODE`). This lets a reader type Telugu with English letters: typing `sai` offers `సాయి` to search for. `google` gives the best suggestions but sends what the reader types to Google. `local` uses a small built-in list. `off` (default) leaves the feature out. The site does not call `/api/suggest` yet.
- **Author entries and children's bylines.** Excluded by default (see "Privacy defaults"). Turning them on needs an approved list of names (`--authors-allowlist`). Someone also has to go through `privacy_review.json` before the first public load.
- **Embedding in another site** (`ALLOWED_ORIGINS`), for example a State IT portal.
- **Direct PDF links** (`PDF_ALLOW_DIRECT`): keep `true` so shared links work, or set `false` so PDFs open only from within the site.
- **Domain:** the `workers.dev` address works until a custom domain is chosen.

## Troubleshooting

- `/api/search` returns `503 search_unavailable`: D1 is empty or unreachable. Load the export (`npm run d1:load:local` locally).
- Results carry the notice `substring_unavailable`: the trigram table is missing (`--no-trigram`, step 7 failed, or an import is running). Search still works, but finds only word beginnings.
- Catalogue searches with a `kind` fail (503) after deploying: the database still holds an older export without `catalog_kind_fts`. Load the current export.
- `load-d1.mjs --remote` refuses the export: read its message. It refuses local-only exports, files changed after the export, and open review items without `--reviewed`.
- `wrangler dev` does not reload after edits: check `build.watch_dir` in `wrangler.jsonc`.
- A PDF returns 404: the key must be `issues/YYYY/MM.pdf` or `issues/YYYY/special-<name>.pdf`, and the object must exist in R2 (locally: `npm run r2:seed:local`).
- A PDF returns 403 `forbidden` (or a navigation is redirected to the edition's reader page): the request came from another website. Add that site to `ALLOWED_ORIGINS` if it should be allowed.
