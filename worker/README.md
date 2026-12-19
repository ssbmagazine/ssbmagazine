# Cloudflare Worker: site, edition PDFs and search

One Worker on Cloudflare's free plan serves the whole archive:

| Path | Served by | What it does |
| --- | --- | --- |
| everything else | Workers Static Assets | The built SPA. Unknown paths get `index.html` (SPA fallback). Security headers come from the generated `_headers` file. These requests do not run the Worker and are not counted as Worker requests. |
| `GET/HEAD /pdf/issues/YYYY/<slug>.pdf` | `src/pdf.ts` | Streams an edition PDF from the private R2 bucket. Supports single byte ranges (206/416), `If-None-Match` (304), `If-Range`, HEAD and long caching. Only keys of the form `issues/YYYY/MM.pdf` or `issues/YYYY/special-<name>.pdf` are accepted. Requests from other websites are refused (light hotlink protection). |
| `GET /api/search` | `src/search.ts` | Catalogue and full-text search from D1. A port of `db_manager.py` / `search_ui.py` in `ssbm-extraction-index-search`. |
| `GET /api/article/:id` | `src/article.ts` | One article for the site's article view: its metadata and, only when the text is reliably the piece's own and clean, its paragraphs (see "Article view"). One D1 row per request. |
| `GET /api/suggest` | `src/suggest.ts` | Phonetic typing suggestions (Latin letters to Telugu), from Google Input Tools through the Worker, with a local word list as fallback (see "Phonetic typing"). |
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
    privacy_sweep.py    independent second check of an export (own reference sets; run by export_d1.py)
    load-d1.mjs         runs the export against local (or remote) D1; checks it before a remote load
    seed-local-r2.mjs   copies edition PDFs into the local R2 emulator
    suggest_words.py    builds src/suggest-words.json (local word list for /api/suggest) from the catalogue
    parity.py           compares /api/search with the Python search
    tests/              Python tests for export_d1.py, load-d1.mjs and suggest_words.py (made-up names only)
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

Useful local flags: `npx wrangler dev --var DEBUG_METRICS:true` adds `debug.rowsRead` to search responses. `--var SUGGEST_MODE:local` answers suggestions from the local word list only (nothing is sent to Google).

The GitHub Pages build is unchanged. `vite.config.ts` uses base `/ssbmagazine/` unless `VITE_BASE` is set; `build-site.mjs` sets `VITE_BASE=/` and `VITE_PDF_BASE=/pdf/`.

`build-site.mjs` publishes only files that git tracks under `public/` (it runs `git ls-files`, so git must be installed). Untracked or ignored files there (drafts, exports, `.DS_Store`) are left out and listed in a warning; edition PDFs (`public/issues`, `public/issues-web`, `*.pdf`) are always left out, because they are served from R2.

## Search data: export and import

`scripts/export_d1.py` opens `ssbm_archive.db` read-only and writes these files to `worker/.d1-export/`:

| File | Contents |
| --- | --- |
| `01_tables.sql` | drop and re-create `meta`, `editions`, `articles`, `catalog`, `article_view` |
| `02_data.sql` | rows as multi-row INSERTs, each statement under 90 KB (D1's limit is 100 KB); long bodies are appended in chunks |
| `03_fts.sql` | FTS5 `unicode61` indexes (whole words, Telugu letters kept together), then `rebuild` |
| `04_fts_trigram.sql` | FTS5 `trigram` index over article bodies (substring search), then `rebuild` |
| `manifest.json` | counts, sizes, options, SHA-256 of each SQL file, privacy counts, and `meta.data_version` (a hash of the exported data) |
| `privacy_review.json` | the short list a person confirms before a public load (see "Withheld by default"): edition, article id, page and reason. Never the text or a name. |
| `review.html` | the same list with the source lines, for that person to read (local only: it holds source text; the folder is git-ignored) |
| `sweep.json` | the result of `scripts/privacy_sweep.py`: counts and article ids only |

Only what `/api/search` and `/api/article/:id` need is exported: editions, article titles, series, page ranges, bodies, catalogue entries and the article view (`article_view`: per article its metadata, whether its text is shown, and the paragraphs that are). File paths, page layouts, QA data and author lists are never exported. Editions that are not in the site's catalogue (`src/data/issues.json`) are skipped.

Article ids are opaque (`2003-05-a07`); the source ids are built from titles and are not exported. The rule is `public_article_ids()` in `export_d1.py`, the one place that defines it: per edition, the articles are counted from `01` (at least two digits; `a100` exists) in the order of the source's `articles_body_fts` rowid, then `articles.rowid`. The search repo's catalogue copies the rule for its `aid` field (`catalogue/build_catalogue.py`, `export_article_ids`; its tests check the two agree on the real index), so the site's catalogue page can link to `/api/article/<aid>`. The ids are positional: when the indexer re-indexes an edition (it deletes and re-inserts its articles), that edition's ids can change, so a link to an article holds for one `data_version`; regenerate the catalogue and the export from the same database. Row ids are year-major (`year × 100000 + n`), so the Worker can turn a year or decade scope into a row-id range that FTS5 applies inside the index (see "Free plan limits budget").

**Privacy defaults.** Children's names must not appear in public output, and only **serial authors** are named (editor's decision D): adults who write a recurring column or series. Every other bylined piece is shown without a name, as an individual contribution. When in doubt, nobody is named. The rules below remove names by pattern; they cannot promise that nothing is missed, so whatever stays uncertain is dropped rather than listed (see "Withheld by default"). By default:

- catalogue entries of kind `author` are not exported, and no article is credited to a name;
- **pieces withheld by default** are exported without any body text (their pages stay in the edition PDF, and search finds them by title and catalogue entry):
  - protected pieces: children's and readers' sections and protected titles, as the search repo's catalogue defines them (`catalogue/series.json`: series with a protected `audience`, `protected_title_patterns`; read from `<search repo>/catalogue/series.json` or `--catalogue-config`, with a built-in copy as fallback), plus the village-reports column `పల్లెసీమలు - పిల్లగాలులు`, which the export protects itself. Their titles are withheld the way the catalogue's `safe_title` does (the section name stands for the title), else `పాఠకుల రచన`;
  - competition entries: a competition label near the top (the catalogue's `competition_label_patterns`, plus `… బహుమతి పొందిన … కథ` at the end of a line and `… వర్గంలోని … కథ`), shown as `పోటీ రచన`;
  - pieces a child wrote: a child's byline among the first four or last three lines (`<name>, 7వ తరగతి`, `(B.V. student)`, `<name>, గ్రూప్ 3 విద్యార్థిని`, `నా బాలవికాస్` in the title, `నేను 5వ తరగతి …`), or further in on a short line (60 characters at most) where a piece the index merged in ends or starts (a line that closes a paragraph, opens one, or follows a short title that opens one) or that opens with a dash (`- <name>, 6వ తరగతి, <town>.`), shown as `బాలల రచన`. A play's speaker label (`స్టూడెంట్ 1 :`), one's own age remembered (`నా 12వ …`) and a sentence about a class are not bylines;
  - pieces a parent signed: `<name>, పేరెంట్, <town>` (or `బాలవికాస్ పేరెంట్`, `parent`) on a short line among the first ten or last eight lines or in the index's bylines, as the catalogue's `parent_byline` rule reads them, shown as `పాఠకుల రచన`;
- **lines dropped by default** in the other pieces, keeping only the credited serial author's byline:
  - credit lines (`సమర్పణ :`, `రచన :`, `సేకరణ, సమర్పణ …`, `బొమ్మ :`, also `;` or `ః` after the label), and a credit at the end of a long line is cut from its label on;
  - `<initials>. <name>, <place>.` lines (`హెచ్.`, `సిహెచ్.` and Latin initials too), `<name>, <place>.` lines where the place is known (`యు.ఎస్.ఎ.` included), the name is a detected author's, the line names a role (`B.V. Guru`, `కన్వీనర్`) or a signature, and a lone `<name> <name>, <place>.` after a blank line or closing the piece;
  - `శ్రీమతి <name>,` among the first three lines and the role lines under it; sign-offs (`- ఆశీస్సులతో - <name>.`, `ప్రేమతో`); `- <word> - <name>`; `<name> (<role>), <town>.`; a byline at the end of a longer line after a wide gap (six or more spaces) or after ` - ` with a comma or bracket (`tail_byline`);
  - a name from the catalogue's review list (`<search repo>/catalogue/out/authors_review.csv`, `--review-csv`; git-ignored: contributors the catalogue does not name, two or more words, not its committees, trusts or the Guru mantra) on a line of 60 characters at most with at most three other words, unless `గారు` follows it (an adult in running text);
  - winners paragraphs (`బహుమతి పొందినవాళ్ళు :-` and the list after it, `విజేతలకు అభినందనలు`, lotteries), prize results with a quoted title (`మొదటి బహుమతి “<title>” <name>, <town>`, the competition entries' titles too) and the result lines after `పోటీ ఫలితాలు`, lists of children closed by `మొదలైన … పిల్లలు` (`child_list`: the closing line and up to two lines before it in its paragraph, when they hold two or more commas), letter signatures (`ఇట్లు` and the two lines after it), e-mail headers (`From:`), and the two lines either side of a line with a child marker;
  - lines that blanking left as nothing but blanks, initials and punctuation (`… <I>.`, `residue`);
  - the older rules stay: lines that are a detected author name, dash-led lines (`- name, town.`), standalone bylines with a title of address or a role, child-marker lines (a school grade such as `9వ తరగతి` or `7th class`, a Balvikas student or group marker, a child's title `చి॥`/`కుమారి`/`కు.`/`Master`, an age `<name>, 9 సం॥`) with the short line next to them, prize lines and numbered winners;
- **names inside longer lines** are blanked (`…`): after a child's title (`చి॥`, `చిరంజీవి`, `కుమారి` as a title), after `నా పేరు` (also `నా పేరు <I>. <name>` when the name is a common word, and the village after `మా ఊరు`; not a riddle such as `నా పేరు చెప్తారా?`), after `బాలుడు :` / `బాలిక :`, after an illustrator's label, the name lists after `విద్యార్థులు` and `బాలవికాస్ గురువులు`, `విద్యార్థి <name>,`, a name before a child's age in brackets (17 or under) or in brackets after `పాప`/`బాబు`/`మనవడు`, a name before `అనే బాలిక` / `అనే విద్యార్థి`, names with initials on a line about a child, and the names after a winners label on a long line. A blank next to a piece of a name (`… సాయి`, `సాయి…`, `… కుమార్`) takes the piece too, and blanks in a row become one;
- **children's names found anywhere else**: the rare words (in at most 3 articles of the source) of every child's name the rules find, and the name itself as a sequence of words (also glued, `సాయి<name>`, and in either order), are blanked wherever else they occur in the export, also with a case ending (`<name>కి`); within the child's own piece, every word of the name in at most 100 articles. Words of serial authors' names and whole titles of open pieces are never on these lists, and the lists are never written out;
- **children named in running text** are blanked: `<name> అనే అబ్బాయి/అమ్మాయి/పాప/బాబు/విద్యార్థికి …` (any case form, a name over a line break, a list before it; a common word only in a guru's or parent's account), the writer's own children and grandchildren (`మా అమ్మాయి <name>`, `మా పిల్లలు ఇద్దరు (<name>, <name>)`, `మా చెల్లెలు <name>`; someone else's only in brackets or a list of two or more, so a story's `అతని కుమారుడు <name>` stays), `<role> పాత్ర వేస్తున్న <name>` and `ఒక అమ్మాయి పేరు <name>`;
- **uncleared adults** (`<search repo>/catalogue/authors.local.json`, or `--local-authors PATH`; git-ignored, on the editor's machine) are blanked everywhere: every name and alias, `<initial>. <word>`, `<word> గారు`, and a word of the name on its own where it is not a common word, all compared with vowel length, `ఱ`/`ర` and joiners folded; a word one letter off a name word (five letters or more) is blanked after initials or before the person's place. Without that file the export warns and `load-d1.mjs` refuses a remote load;
- **adults named in running text** (`శ్రీమతి <name> గారు చెప్పారు`, judges and organisers in event reports) other than uncleared ones follow **one switch**: the catalogue's `settings.running_text_names` in `<search repo>/catalogue/series.json` (`children_and_uncleared`: they stay, the current setting; `unnamed`: they are blanked too). `--running-text-adults keep|blank` overrides it for a local run; the manifest records the policy and where it came from (`privacy.running_text_policy`), and `load-d1.mjs` refuses a remote load when it differs from `series.json`. `blank` also blanks a name after a title of address (`శ్రీమతి`, `డా॥`, `Dr.`) and the name before `గారు`, unless its words are common;
- the edition's **front matter** (article `00_front_matter`: the contents list and the masthead, which name every contributor, children included, with office-holders' phone numbers) is exported without its text; the contents are in the catalogue;
- detected author names are blanked (`…`) wherever they occur: bodies, titles, series and catalogue text. Initials with a short name (`<initial>. <name>`) are blanked only together; a name that is a whole open title or a common word is not blanked, but its byline-shaped lines are dropped;
- catalogue entries that carry a school grade are dropped;
- each article gets a `credit`: `serial` (named serial authors, see below), `individual` (a byline was found and removed, the piece is withheld, or the catalogue lists the piece as an individual contribution) or none.

**Contact details** are cut whatever the options (also with `--keep-bylines`): e-mail addresses and UPI ids, phone and account numbers (nine or more digits in groups, one of them at least four long, or six or more after a phone label such as `ఫోన్ :` or `Cell:`), bank details (`IFSC`, account number, `Name of the Bank`, `Branch Name`, `Account Holder`, a long number next to `బ్యాంక్`) and house addresses (a flat or house number such as `F 0,`, `ఎఫ్ 0,`, `Flat 0,`, `Z Block`, `జెడ్-బ్లాక్`, `H.No. 0-0`, `ఇంటి నెం.`, with the short address lines after it up to the PIN code line). A line with bank details is dropped, and so is a short line (120 characters at most) with any other detail; in a longer line only the detail is cut. Dates (`15-08-1947`), year ranges and prices stay.

**Serial authors** (`--authors-allowlist PATH`). PATH is either the search repo's `catalogue/out/catalogue.json` (version 3: its `authors` are the named serial authors, chosen by the catalogue's rules; entries with `"author": null` or `"contribution": "individual"` are not credited to anyone) or a text file with one name per line. A serial author's name is not blanked, and their byline lines stay only in the pieces credited to them: elsewhere (contents pages, pieces the catalogue lists as individual contributions, protected pieces) such a line is dropped (`serial_elsewhere`), so a result marked as an individual contribution does not carry a serial author's byline. Everyone else stays scrubbed. With the catalogue, `credit_names` and the catalogue's author entries name an author only for the articles the catalogue credits to them (matched by the catalogue's `ref`); with a text file, wherever the detected byline is one of the listed names. Spellings of one word are ignored, even an exact match, so a child who shares a serial author's first name stays blanked. Child-marker lines and the lines next to them are always dropped, whoever is named on them.

```sh
python3 scripts/export_d1.py ../../ssbm-extraction-index-search/ssbm_archive.db \
  --authors-allowlist ../../ssbm-extraction-index-search/catalogue/out/catalogue.json
```

### Withheld by default

The export resolves what it is unsure about itself, conservatively: an uncertain piece is withheld, an uncertain line is dropped, an uncertain name is blanked. Search loses some text this way (the PDFs stay complete); no one is listed for a person to judge one by one. `privacy_review.json` keeps only a short list, meant for a 30-minute check, of places where dropping may have destroyed clearly valuable non-personal content, and the serial authors named:

- `heavy_drop`: a piece of 200 or more characters that lost more than half of its text;
- `blank_title`: an open piece whose title was blanked entirely;
- `serial_authors`: once, the serial authors this export names (with `--authors-allowlist`).

`review.html` (next to the export, local only) shows each listed piece with its dropped lines struck through, and the list of serial authors. If something of value went, change the rule or the source and export again; then confirm the export with `--reviewed=<data_version>` (see "Checks before a remote load"). The export checks itself afterwards and stops if any contact detail, grade line, blank-able name, child-name word or sequence, uncleared adult's name, child's byline line or withheld body is left; then `scripts/privacy_sweep.py` checks it a second, independent way (below).

**Independent sweep.** `scripts/privacy_sweep.py` shares no code with the exporter. It loads `01_tables.sql` and `02_data.sql` into memory and looks in every exported text for: names the catalogue's review list (`catalogue/out/authors_review.csv`, local only) gives with child markers, outside an adult's context (`child_names`); any two neighbouring words of an uncleared adult's name or alias, with vowel length folded, and a word one letter off after initials or before their place (`local_names`); two rare words that stand before a child marker on a short source line (`marker_pairs`); short lines that still read as a child's byline (`marker_lines`); a word left before `అనే <child>` (`child_named`); a rare word after a writer's own child or relative (`kin_named`); a list closed by `మొదలైన … పిల్లలు` (`child_lists`); a parent-signed piece whose text is exported (`parent_pieces`); a review-list name where a byline stands (`bylines`); a prize line with a quoted title (`prize_titles`); and e-mail addresses, phone and bank numbers, bank labels and long numbers that stand next to a phone or bank label in the source (`contacts`). It writes `sweep.json` (counts and article ids, never text) and exits 1 if it finds anything. `export_d1.py` runs it at the end (`--no-sweep` skips it); `load-d1.mjs` refuses a remote load unless `sweep.json` is for this very `02_data.sql`, was made with the uncleared-adults list, and found nothing. Run it on its own with `python3 scripts/privacy_sweep.py ../../ssbm-extraction-index-search/ssbm_archive.db`.

*Snapshot figures* (search database of 19 December 2026, 156 editions, 3,108 articles; catalogue of that day; they change with every rebuild):

| | Default (nobody named) | With the catalogue allowlist |
| --- | --- | --- |
| Pieces withheld: protected / competition / child's / parent's (their lines) | 309 / 42 / 74 / 3 (20,552) | 309 / 42 / 74 / 3 (20,552) |
| Lines dropped: name / dash / grade / student or group / byline-shaped / next to one / signature or mail header / competition / serial author where not credited | 473 / 280 / 89 / 170 / 873 / 92 / 35 / 17 / 0 | 419 / 280 / 89 / 170 / 832 / 92 / 35 / 17 / 30 |
| Lines dropped by default: byline-shaped / byline at a line's end / credits cut from long lines / around flagged lines / winners and prize results / lists of children / left as blanks only / name lines | 1,079 / 98 / 69 / 1,423 / 144 / 27 / 35 / 68 | 1,034 / 98 / 69 / 1,425 / 144 / 27 / 35 / 39 |
| Front matter (155 pieces): lines not exported | 14,615 | 14,615 |
| Contact details cut: e-mail or UPI / phone or account number / bank detail / house address (lines dropped) | 31 / 73 / 33 / 41 (135) | 31 / 73 / 33 / 41 (135) |
| Names blanked: detected (patterns) / inside lines / child-name words / child-name sequences / uncleared adults | 190 (324) / 1,083 / 765 / 382 / 17 | 190 (305) / 1,078 / 765 / 378 / 17 |
| Review items: heavy drops / blank titles / serial-author list | 10 / 4 / 0 (14) | 10 / 4 / 1 (15) |
| Articles credited: serial / individual / none | 0 / 2,306 / 802 | 278 (18 authors) / 2,106 / 724 |
| Independent sweep findings (11 kinds) | 0 | 0 |

`--unsafe-include-all-authors`, `--keep-bylines` and `--keep-source-ids` exist only for the local parity check; `load-d1.mjs` never loads such an export into a remote database.

**Known gaps** (what the rules do not do):

- adults named in running text are kept while `series.json` says `children_and_uncleared` (only bylines and credits follow decision D; uncleared adults are blanked either way);
- a child named in running text with no marker nearby (no title, class, age, `నా పేరు`, `అనే <child>`, own-kin word, student or winners word) and not found in any child's byline is not found;
- the running-text child rules blank some ordinary words too: after `మా పిల్లలు` / `మా అబ్బాయి` a noun or loanword that is not a name (about 20 places in the archive), and a story character's or a pet's name before `అనే` (`పిల్లి`, a cat, reads as `పిల్ల`);
- the defaults drop more than they need to: prose next to a child marker, story characters after `నా పేరు` or `చిరంజీవి`, verse lines shaped like `<name>, <place>`; search then misses that text, while the PDF keeps it;
- a byline line that equals the title of an open piece is not taken for a child's name;
- the sweep checks names it can derive (pairs of words, review list, uncleared adults); a lone given name is checked only by the exporter's own rules.

Other options: `--check-db FILE` also builds a SQLite copy and runs the FTS integrity check; `--no-trigram` leaves out the trigram index; `--search-repo DIR` sets where `telugu_normalize.py` (page mapping) and `catalogue/series.json` (protected pieces) are found, and `--catalogue-config FILE` names another `series.json`; `--pgsz N` sets the FTS5 page size (default 16000 bytes: D1 bills rows, and each index page is one row, so larger pages mean fewer rows). Run `python3 scripts/export_d1.py --help` for the full list.

Re-run the export whenever the search database is rebuilt. Then:

1. load it (`npm run d1:load:local`; for the deployed database see "Deploying", step 6);
2. set `DATA_VERSION` in `wrangler.jsonc` to the manifest's `meta.data_version`, so cached search responses from the old data are not reused.

While an import runs, the tables are dropped and refilled, so search can return errors or partial results for a minute or two. Load the export before deploying a Worker that expects its tables: this version reads the new `articles.credit` and `articles.credit_names` columns, so with an older export every search fails with 503 until the new one is loaded.

**Checks before a remote load** (`node scripts/load-d1.mjs --check` runs only these):

- an export made with a local-only option is always refused;
- the SQL files must match the SHA-256 sums in the manifest (no edits after the export);
- the manifest must carry the privacy counts, and the self-check must have found nothing left (every residual count is 0, whatever its kind, and no contact detail is left);
- the export must have been made with the uncleared-adults list (`catalogue/authors.local.json`);
- `sweep.json` must be there, made for this export's `02_data.sql` (SHA-256 and data version) with the uncleared-adults list, must check every kind the current sweep checks, and must have found nothing;
- the export's running-text policy must be the one `series.json` sets (`settings.running_text_names`; `--series-json PATH` or `--search-repo PATH` if the search repo is not next to this one);
- `privacy_review.json` must match the SHA-256 in the manifest;
- if it lists items, the load needs proof that a person checked this export's list: `--reviewed=<data_version>` (the manifest's `meta.data_version`; a bare `--reviewed` is refused), or a `reviewed.json` next to the export: `{"data_version": "<data_version>", "privacy_review_sha256": "<privacy_review_sha256 from the manifest>"}`. A review of an older export does not carry over.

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
  - `short_terms`: a substring search with words under 3 letters (too short for the trigram index) was answered from the word index, as word beginnings. That happens when every word is short, or when the longer words match more than 75 articles in the scope. With at most 75, each of them is checked for the short words as plain substrings, and the answer has no notice.
  - `substring_unavailable`: the trigram index is missing (a D1 without the tokenizer, or an import in progress), so the substring search was answered as word beginnings. The Worker looks for the index again after 60 seconds. These answers are not cached.
- Each result has `kind` (`heading`/`author`/`series`/`article`), `edition {id, year, month, slug, title}`, `article {id, title, readable}` or null (`id` is the public article id for `/api/article/:id`; `readable` is true when the article view shows the piece as text), `page` (the reader page to open, 1-based, when known; for full text, the page of the highlighted passage), and `snippet` (a list of `{text, match}` parts; render `match: true` parts highlighted, and never as HTML).
- Each result also has `credit`: `{"kind": "serial", "authors": [...]}` (named serial authors), `{"kind": "individual"}` (someone wrote it; not named: show the site's label for individual contributions, never a name) or `null` (no byline known, or no article).
- Catalogue results also carry `text`, `series` and `seriesNumber`. Full-text results carry `pages: [first, last]`.

Successful responses are cached at the edge for `SEARCH_CACHE_SECONDS` (Cache API; custom domain only, see "Limits").

### Article view

`GET /api/article/:id` (`src/article.ts`) answers for one article, by its public id (`2003-05-a07`, `2020-special-gurutarangini-a100`):

```json
{"id": "2003-05-a07", "edition": "2003-05", "page": 12, "pageEnd": 13,
 "title": "…", "series": {"id": "…", "name": "…", "gloss": "…"} | null,
 "author": "…" | null, "credit": {"kind": "serial", "authors": ["…"]} | {"kind": "individual"} | null,
 "readable": true, "reason": null, "paragraphs": ["…", "…"]}
```

- `edition` is the `issues.json` id; `page` is the first page of the piece in the master PDF (1-based), `pageEnd` its last page or null; the site opens the reader there ("see the original publication").
- `title` is null when it is withheld. `author` names only a serial author (as in search; several are joined with `, `); `credit` is the same object search results carry.
- `readable: false` comes with `reason` `withheld` (privacy rules), `low_quality` (the text cannot be shown reliably) or `no_text` (too short or empty), and `paragraphs` is `[]`. Only `readable: true` has paragraphs. A `\n` inside a paragraph keeps verse and list lines apart: render paragraphs with `white-space: pre-line`, never as HTML.
- The id must look like one the export makes (edition id, `-a`, two or three digits); anything else gets `404 {"error":"not_found"}` without touching D1, and so does a well-formed id the export does not have. `405` for anything but GET, `429 rate_limited` past the per-client limit (`RL_ARTICLE`, 60 a minute), `503 article_unavailable` when D1 fails (the log gets the error class only), `403` from other sites like every `/api/*` route.
- One primary-key read of `article_view`: **1 D1 row per request** (*measured* on local `wrangler dev` with the full export, readable, withheld, low-quality and no-text ids alike). Answers (404s included) are cached at the edge for `ARTICLE_CACHE_SECONDS` (default 300), keyed on the id and `DATA_VERSION`, and browsers keep them as long.

**When the text is shown.** The index cuts articles by page: a body is every block of the pages from the contents page's start page to the next entry's. So pieces that share a page share a body, a piece that runs on leaves its tail at the top of the next piece's body, and a page can carry other things (a puzzle's answers, a notice, a filler poem). `export_d1.py` therefore shows a piece's text only when every check below passes; each failing check is recorded, and the first reason with a failing check wins (`withheld`, then `no_text`, then `low_quality`). The thresholds come from the distribution over the whole archive, written to `manifest.json` (`article_view.distribution`) at every export.

| Check | Reason | Rule |
| --- | --- | --- |
| `front_matter`, `withheld_piece` | withheld | the edition's front matter, or a piece the privacy rules withhold (children's, readers', competition and parent-signed pieces) |
| `scrub_dropped` | withheld | the privacy scrub kept less than 80% of the piece's characters (`READ_MIN_KEPT`; archive: 131 pieces below 0.8, 14 below 0.5, a cut-up text) |
| `scrub_blanked` | withheld | more than 3 names blanked (`…`) in the piece (`READ_MAX_BLANKS`; archive: 1,872 pieces with none, 392 with one, 115 two, 54 three, 91 more) |
| `privacy_recheck` | withheld | the export's own privacy checks run again on the shown text (lines joined, words a line break cut rejoined) and find something |
| `short` | no_text | under 200 characters shown, two or three sentences (`READ_MIN_CHARS`; archive: 75 pieces under 100 characters, mostly captions and drawings' labels, 21 from 100 to 199, then 21 from 200 to 249, 24 to 299, 71 to 399) |
| `edition_degraded`, `edition_not_in_report`, `no_quality_report` | low_quality | the edition is not `indexed-good` in the search repo's `archive/quality_report.json` (`--quality-report`; without the report nothing is shown) |
| `needs_review` | low_quality | the indexer flagged the piece's text (`unmapped_glyph`, `glyph_split_matra`, `layout_gap`, `toc_mismatch`) |
| `shared_pages` | low_quality | the piece shares its pages with others and not every heading of them is found on a line of its own (then each piece runs from its heading to the next one's), or its page range overlaps another's |
| `no_heading` | low_quality | the title is not found where the piece starts: within 120 letters of the body's start or opening a heading line (compared on letters only, vowel length, ఱ/ర and థ/ధ folded; a heading line may differ by a letter, difflib ratio 0.8) |
| `runs_on` | low_quality | the next page does not open with the next piece's heading (or a short label over it): this piece's tail is up there, and maybe more |
| `ends_open` | low_quality | the shown text stops mid-sentence (no sentence end, closing bracket or quote, `సమాప్తం`, a short `- sign-off`, verse or list): the rest is printed elsewhere |
| `continued_inside` | low_quality | the piece before (on the previous page) stops mid-sentence, so its tail may sit on this piece's pages |
| `other_answers` | low_quality | a short line about a puzzle's answers (`జవాబులు 13వ పేజిలో`, `... జవాబులు`) in a piece that is not itself a quiz or puzzle |
| `magazine_notice` | low_quality | a subscription or payment notice of the magazine (`చందా`, `subscription`, `money order`) |
| `garbled` | low_quality | more than 1 decoding slip, or more than 0.5 per 1,000 Telugu letters (`READ_MAX_GARBLES`, `READ_MAX_GARBLE_RATE`): a leftover glyph byte, control or private-use character, or Latin letter inside a Telugu word, a ళ-vattu or tripled consonant the font decoder made, a vowel sign without its consonant. Archive: 2,379 pieces with none, 125 with one, 20 with more |

The shown text is the piece's own part of its scrubbed body (the privacy scrub runs first, unchanged; the text is never taken from anywhere else), from its heading to the next piece's heading. Paragraphs are the blank-line blocks; a block's lines are joined with a space, and without one where a line break cut a word (the next line opens with a vowel sign, or the two halves make a word the archive has whole while one half is not a word; a hyphen there goes). Verse and lists keep their lines. Page numbers, month-and-year footers, ornament letters and the edition's running heads (a short line on at least 3 of its page ranges and at least a quarter of them) are left out, and so is a first line that only repeats the title.

Over the full archive (156 editions, 3,108 articles, *measured*): **767 readable**, 794 withheld, 1,464 low quality, 83 no text. The low-quality pieces mostly fail on how the index cut the pages (only check: `runs_on` 524, `no_heading` 245, `continued_inside` 112, `ends_open` 63, `shared_pages` 57, `other_answers` 44, `magazine_notice` 35), rarely on decoding (`garbled` 25, degraded editions 11, review flags 5). The rules are deliberately strict: a piece that is not shown still opens in the PDF, while a wrong text shown as an article would mislead. Better segmentation in the indexer (cutting at headings rather than pages) is what would raise the count.

Options: `--quality-report PATH` (default `<search repo>/archive/quality_report.json`), `--catalogue-json PATH` (the catalogue whose series the view names; default `--authors-allowlist` when it is a `.json`, else `<search repo>/catalogue/out/catalogue.json`). The manifest's `article_view` holds the rules, counts per reason and check, `only_check` (pieces held back by that check alone) and the distributions.

**Deploy order.** The Worker now reads `articles.readable` (search) and `article_view` (article view): load the new export into D1 first, then deploy the Worker. The old Worker works with the new database, the new Worker does not work with the old one (search would answer 503).

`GET /api/suggest?q=<1 to 40 Latin letters>&num=<1-8>` returns `{q, suggestions: [{value, label, kind}], source}`, and 404 `suggest_disabled` when `SUGGEST_MODE` is `off`. `source` is `google`, `local` or `local-fallback` (Google failed; see "Phonetic typing").

### Phonetic typing

Readers can type Telugu with English letters: `swami` offers `స్వామి`. With `SUGGEST_MODE` `google` (the default, editor's decision E) the Worker asks Google Input Tools (`inputtools.google.com`, free, no key, not an official API) for transliterations:

- only Latin letters, 1 to 40 of them, are accepted (400 otherwise); the Worker sends the typed letters and nothing else: no cookies, no client headers, a generic user agent;
- answers are kept in the edge cache for 7 days, keyed on the lower-cased letters (browsers keep them for a day), so a common word goes to Google once a week per location;
- if Google does not answer within 1.2 seconds, answers with a status other than 200, or sends something that is not the expected JSON, the reader gets suggestions from the local word list instead (`source: "local-fallback"`, not cached), and the Worker leaves Google alone for 30 seconds;
- the per-client rate limit (60 a minute) applies before anything is sent.

The local word list is a small hand-made list plus the words of the catalogue's configured series names (`src/suggest-words.json`, 88 words; no personal names). Rebuild it after the catalogue's series change: `npm run suggest:words` (a Python test fails while the committed list differs from what the catalogue gives). `SUGGEST_MODE` `local` uses only this list; `off` turns the route off. The tests never reach the network (Miniflare's outbound service is blocked).

## Tests and parity check

```sh
npm test            # vitest inside workerd: ranges, keys, hotlinking, rate limits, headers, search modes, injection, suggest, article view
npm run typecheck   # tsc --noEmit
npm run test:py     # Python tests: privacy scrub, withheld pieces, serial-author allowlist, credits, the load gates, word list, article view
```

The tests use synthetic fixtures (made-up names, generic places) and do not need `.site-dist`, a D1 export or a Cloudflare account. They include D1 rows-read checks for scopes, the catalogue kind filter, deep pages and short words next to longer ones.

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
   Run it where `catalogue/authors.local.json` is (the editor's machine). To name serial authors, add `--authors-allowlist ../../ssbm-extraction-index-search/catalogue/out/catalogue.json` (see "Privacy defaults"). The export ends with the independent sweep; it must report 0 findings. Open `.d1-export/review.html` in a browser (it is local only: it holds source text) and go through its short list (see "Withheld by default"): the pieces that lost most of their text, titles left blank, and the serial authors named. If something of value went, or a name shows, change the rule in `export_d1.py` (or the source data) and export again. When the list is checked, load with this export's data version (`meta.data_version` in `.d1-export/manifest.json`; the check prints it):
   ```sh
   node scripts/load-d1.mjs --remote --reviewed=<data_version>
   ```
   (or write `.d1-export/reviewed.json` as described under "Checks before a remote load").
   The remote load prints the rows D1 reports as written. If `03_fts.sql` or `04_fts_trigram.sql` is refused by the remote import, run their statements one at a time with `npx wrangler d1 execute ssbmagazine-search --remote --command "<statement>"` (both files are short).
7. **Check the substring index** on the deployed database:
   ```sh
   npx wrangler d1 execute ssbmagazine-search --remote \
     --command "SELECT count(*) AS n FROM articles_body_fts WHERE articles_body_fts MATCH '\"సాయి\"'"
   ```
   A number (even 0) means it works. If the trigram tokenizer is missing, re-export with `--no-trigram` and load again. Without the index, substring searches are answered as word beginnings (notice `substring_unavailable`).
8. **Set `DATA_VERSION`** in `wrangler.jsonc` to `meta.data_version` from `.d1-export/manifest.json`. Load the export (step 6) before deploying a Worker that needs its tables (see "Article view", deploy order).
9. **Deploy:** `npx wrangler deploy`. The build command runs first. Wrangler prints the `https://ssbmagazine.<subdomain>.workers.dev` address.
10. **Smoke test:**
    - `https://…/api/health?deep=1` returns `"ok":true`;
    - `https://…/api/search?q=సాయి&mode=fulltext` returns results;
    - opening an edition in the reader loads its PDF.
11. **Custom domain and WAF rule (needed before the public launch):** add the domain to Cloudflare (DNS on Cloudflare), then go to Workers & Pages → ssbmagazine → Settings → Domains & Routes → Add → Custom domain. Set `"workers_dev": false` so the `workers.dev` address no longer runs the Worker. Under SSL/TLS, turn on Always Use HTTPS. The Worker already sends HSTS (one year, no preload). Then add a rate-limiting rule under Security → WAF → Rate limiting rules (the free plan has one rule, counted per IP over 10 seconds, blocking for 10 seconds): match `starts_with(http.request.uri.path, "/api/") or starts_with(http.request.uri.path, "/pdf/")`, count by IP, **10 requests per 10 seconds**, block. Requests the WAF blocks never reach the Worker, so they do not use the 100,000 Worker requests a day; requests the Worker answers with 429 do. The threshold comes from that budget: one IP held just under it makes at most 10 × 8,640 = 86,400 requests a day, under the 100,000 (at the old suggestion of 100 per 10 seconds one IP could use the day's budget in under two hours). A reader stays well below it: opening an edition took 2 PDF requests, a search is 1, typing with suggestions a few per word. Check the period, threshold and timeout the free plan offers in the dashboard when you set it. A dual-stack household (IPv4 and IPv6) counts as two IPs, so it gets twice the threshold; whether the WAF counts IPv6 per address or per /64 is not verified here (the Worker's own limits count a /64 as one client), so check it in the dashboard too. It does not stop two or more IPs (or a client spread over many addresses) from using up the day's requests together; see "Free plan limits budget".
12. **If the rate-limit binding is unavailable on your plan** (deploy fails on `ratelimits`, or limits never trigger): remove the `ratelimits` block (the Worker fails open without it); the WAF rule of step 11 then is the only limit.

Later updates:

- **New edition:** upload its PDF (step 4 with `YEARS=`), run `npm run index-issues` in the site (it rewrites `src/data/issues.json`), and deploy (step 9).
- **New search data:** steps 6 to 9.

## Configuration (`vars` in `wrangler.jsonc`)

| Var | Default | Meaning |
| --- | --- | --- |
| `ALLOWED_ORIGINS` | empty | Extra sites (e.g. `https://portal.example.gov.in`) allowed to show this site in a frame and to link to edition PDFs. Same-origin is always allowed. |
| `SUGGEST_MODE` | `google` | `google` (typed letters are sent to Google Input Tools through the Worker; local word list as fallback), `local` (local word list only) or `off`. An unknown value means `off`. |
| `PDF_ALLOW_DIRECT` | `true` | Serve PDFs to requests with no `Referer`/`Origin`: typed or bookmarked addresses, links opened from apps. Requests from other websites are refused either way. |
| `PDF_CACHE_SECONDS` | `86400` | Browser cache lifetime for PDFs (`Cache-Control: public, max-age`). The Worker does not keep PDFs in an edge cache: every PDF request that reaches it reads R2. |
| `SEARCH_CACHE_SECONDS` | `300` | Edge cache lifetime for search responses (Cache API; 0 turns caching off). |
| `ARTICLE_CACHE_SECONDS` | `300` | Edge and browser cache lifetime for `/api/article/:id` answers (0 turns caching off). Article ids are positional, so keep it short. |
| `DATA_VERSION` | `dev` | Part of the search and article cache keys; set it after every import. |
| `DEBUG_METRICS` | `false` | Adds D1 rows-read figures to search and article responses (and turns their edge cache off). Keep it off in production. |

Rate limits per client, per 60 seconds: PDFs 60 requests, search 10 units, suggest 60 requests, articles 60 requests (`RL_ARTICLE`; an article is one D1 row, so no shared cap is needed: 60 a minute is at most 86,400 rows a day per client). A client is an IPv4 address or an IPv6 /64 network (one subscriber usually holds a whole /64, so the full IPv6 address would let one client rotate keys). A search costs one unit per 20 results up to the page asked for (`page × limit`), at least one: page 1 of 20 costs 1, page 4 of 50 costs 10, because deeper pages read more D1 rows. A substring search with short words next to longer ones costs 3 more units (up to 75 candidates checked): page 1 of 20 costs 4. On top of that, every search that misses the edge cache spends its units on one key shared by all readers (`RL_SEARCH_ALL`, 25 units a minute): that caps the D1 rows all readers together can read, whatever addresses they use. Cloudflare keeps these counters per location, and they are approximate; the call that crosses the limit is still allowed, so a key can end a minute at its limit − 1 plus the dearest search (13 units: page 10 of 20, plus 3 for short words; `MAX_SEARCH_COST` in `src/search.ts`). The shared key has a price: a few busy clients (two or three at the per-client limit) can spend it, and then every reader's uncached searches get 429 until the minute ends; cached searches, pages and PDFs keep working. That is the trade for a D1 budget no set of addresses can exhaust. People behind one shared address (a school network, a mobile carrier) share one budget, so raise the per-client search limit if classrooms are expected (the shared cap still protects D1).

### Logs

Workers Logs keep only what the Worker writes itself: errors as a class (`schema`, `query`, `limit`, `timeout`, `unavailable`, an error name) and code locations, never the message, the search words or typed text. Invocation logs (one entry per request, with its URL) and traces are off, and `redact_query_string` removes query strings from anything that is kept. Cloudflare keeps Workers Logs for a few days on the free plan; check the current retention in the dashboard. These settings have not been checked on a deployed Worker yet.

## Free plan limits budget

Figures marked *measured* come from local runs (Miniflare/workerd) on a snapshot of the full search database (156 editions). D1 on Cloudflare has not been measured; its row counting may differ somewhat from the local figures.

| Limit (free plan) | Budget here |
| --- | --- |
| Workers: 100,000 requests/day | Only `/api/*` and `/pdf/*` run the Worker; pages, scripts, images and fonts are static assets and do not count. Opening an edition took 2 PDF requests in a headless browser (one 200, one 206 range). One search is one request, and so is one article view. |
| Workers: 10 ms CPU per request | The handlers mostly wait on D1/R2 (waiting is not CPU time) and stream PDF bodies without reading them. Not measured on Cloudflare. |
| Workers: 3 MB script (compressed) | about 11 KB gzipped (*measured*, local esbuild bundle, not minified). |
| Static assets: 20,000 files, 25 MiB per file | 258 files, 35.5 MB (*measured*); PDFs are kept out of the asset upload. |
| D1: 500 MB per database | 45.4 MB as a SQLite file (*measured*, `--check-db`; 40.4 MB before the article view). |
| D1: 5 million rows read/day | Searches without short words (*measured*, 770 search shapes): page 1 reads at most 83 rows (catalogue) or 62 (full text); a scope or kind with no matches reads 0; the deepest page allowed (results 181 to 200) reads at most 803. These queries start from the FTS5 index, a scope is a row-id range inside the index and the kind is an indexed column, so they read no rows they then throw away: at least 60,000 page-1 searches a day. Short words (under 3 letters) next to longer ones (*measured*) cost 4 rate-limit units on page 1: a count of at most 76 rows, then either up to 75 candidates checked for the short words, dropping those without them (page 1 reads about 150 to 250 rows, so about 20,000 such searches a day), or word beginnings (75 to 137 rows on page 1); the worst cases of the previous version (`సాయి zq` 3,478 rows, `ంది zq` 5,482) now read 75. A rate-limit unit is at most about 83 rows (catalogue page 1, the measured worst case per unit). Repeated searches are served from the edge cache on a custom domain. An article view reads 1 row (*measured*), whatever the article. |
| D1: 100,000 rows written/day | One full import writes at least 39,700 rows (*measured*: 39,696 rows in all tables after the import, FTS5 shadow tables included, of which 3,108 are `article_view`, one per article, written by plain INSERTs; FTS5 may write and delete more while it builds). About two full imports a day (2 × 39,700 = 79,400). Searches and article views write nothing. |
| D1: 100 KB per statement, 50 queries per request | 210 statements (17.7 MB of SQL), the largest 89,996 bytes (*measured*); an article view runs 1 query; a search runs 1 query (2 when the trigram index is missing, or for a substring search with short words next to longer ones). |
| R2: 10 GB-month storage | Web copies about 200 MB for all 156 editions (only they are uploaded; the 790 MB of masters stay local). |
| R2: 10 million Class B (read) ops/month | A plain PDF download is 1 op; a range or conditional request is 2 (head + get). |
| R2: 1 million Class A (write) ops/month | 1 per uploaded PDF. |
| R2 egress | free |

What one client can use (a client is an IPv4 address or an IPv6 /64; the counters are per Cloudflare location, so one client spread over several locations gets more):

- **D1 rows:** a unit reads at most about 83 rows (`ROWS_PER_UNIT`). The binding still admits the call that crosses a limit, so a key can spend its limit − 1 plus the dearest search (13 units) in a minute. One key (an IPv4 address or IPv6 /64) at the search limit of 10 units a minute can read at most about (9 + 13) × 83 × 1,440 ≈ 2.63 million rows a day. The shared key `RL_SEARCH_ALL` (25 units a minute) caps all readers together at about (24 + 13) × 83 × 1,440 ≈ 4.42 million rows a day per Cloudflare location, under the 5 million (at the old 40 a minute the crossing call made it about 6.2 million); searches answered from the edge cache spend nothing. A vitest (`sizes the shared budget for the call that crosses the limit`) checks these sums against `wrangler.jsonc`. Because the counters are per location, clients reaching several locations at once can still exceed it; the binding cannot set a daily cap.
- **Worker requests:** every request to `/api/*` or `/pdf/*` counts, also one the Worker answers with 429. Without the WAF rule one client can use up the 100,000 a day alone: at the PDF limit (60 a minute) in about 28 hours, at the suggest limit (60 a minute) in about 28 hours, and with all three limits together (130 a minute) in about 13 hours; requests past a limit still count. On `workers.dev` there is no WAF in front of the Worker. So a custom domain with the WAF rate-limiting rule of "Deploying", step 11 (10 requests per 10 seconds per IP), is a launch prerequisite: one IP then makes at most about 86,400 requests a day. Two or more IPs (a botnet, or one client spread over many addresses) can still use up the day's requests; the free plan offers nothing stronger, and pages and PDFs cached in browsers keep working meanwhile.

What happens at a limit: if D1's daily read limit is reached, search returns `503 search_unavailable` until the daily reset, while pages and PDFs keep working. If the Worker request limit is reached, `/pdf/*` and `/api/*` fail until the reset, but the site's pages still load.

The Cache API (search response cache) works on a custom domain. On `*.workers.dev` it may not store anything, which only means more D1 reads.

## Open decisions

- **Phonetic typing** is decided (`google` with the local fallback, decision E); the site does not call `/api/suggest` yet. Google Input Tools is not an official API and may change or go away; the local list then answers.
- **Serial authors** are decided (decision D): the export names only the catalogue's serial authors when given `--authors-allowlist`. Someone still has to go through the short review list (`review.html`) before the first public load, and the site has to choose the Telugu label for individual contributions.
- **Adults named in running text**: kept for now (`series.json` `settings.running_text_names`: `children_and_uncleared`); the editor decides whether to blank them (`unnamed`), in that one place.
- **Embedding in another site** (`ALLOWED_ORIGINS`), for example a State IT portal.
- **Direct PDF links** (`PDF_ALLOW_DIRECT`): keep `true` so shared links work, or set `false` so PDFs open only from within the site.
- **Domain:** the `workers.dev` address works for testing; the public launch needs a custom domain (for the WAF rule, see "Deploying", step 11).

## Troubleshooting

- `/api/search` returns `503 search_unavailable`: D1 is empty or unreachable. Load the export (`npm run d1:load:local` locally).
- Results carry the notice `substring_unavailable`: the trigram table is missing (`--no-trigram`, step 7 failed, or an import is running). Search still works, but finds only word beginnings.
- Catalogue searches with a `kind` fail (503) after deploying: the database still holds an older export without `catalog_kind_fts`. Load the current export.
- `load-d1.mjs --remote` refuses the export: read its message. It refuses local-only exports, files changed after the export, an export made without `catalogue/authors.local.json`, a missing, stale, older or non-empty `sweep.json`, a running-text policy that differs from `series.json`, and open review items without `--reviewed=<data_version>` of this export (or a matching `reviewed.json`).
- Every search returns 503 after deploying: the database may still hold an export without the `credit` columns or `articles.readable`. Load the current export.
- `/api/article/:id` returns `503 article_unavailable`: the database holds an export without `article_view`. Load the current export. Every article is `readable: false` with `low_quality`: the export was made without `archive/quality_report.json` (see the export's warning).
- `wrangler dev` does not reload after edits: check `build.watch_dir` in `wrangler.jsonc`.
- A PDF returns 404: the key must be `issues/YYYY/MM.pdf` or `issues/YYYY/special-<name>.pdf`, and the object must exist in R2 (locally: `npm run r2:seed:local`).
- A PDF returns 403 `forbidden` (or a navigation is redirected to the edition's reader page): the request came from another website. Add that site to `ALLOWED_ORIGINS` if it should be allowed.
