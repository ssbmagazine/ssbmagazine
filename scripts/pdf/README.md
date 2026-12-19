# PDF web copies (orient, crop, compress, verify)

Masters in `public/issues/YYYY/<slug>.pdf` are never modified (they are
gitignored and stay local). `process_batch.py` turns each master into a
**web copy** at `public/issues-web/YYYY/<slug>.pdf` (also gitignored), which
is what readers download. Web copies are uploaded to the private Cloudflare R2
bucket under the key `issues/YYYY/<slug>.pdf`; readers get them only through
the Worker (see "Uploading to R2 and serving").

## Layout

```
scripts/pdf/
  process_batch.py   # the one command: (jacket) -> orient -> crop -> compress -> verify -> QA -> reports
  jackets.py         # cover jackets / trimmed starts and ends, from jackets.json
  jackets.json       # per edition: the four jacket pages and their sources, or master pages left out
  autocrop.py        # orientation fix, content analysis, per-edition crop plan, CropBox writing
  compress_web.py    # Ghostscript screen compression + qpdf linearisation
  verify.py          # page-by-page render and text comparison
  qa_sheets.py       # before/after and per-era contact sheets
  overrides.json     # manual fixes per edition
  upload_r2.sh       # upload web copies to R2 with wrangler (macOS/Linux)
  upload_r2.ps1      # the same for Windows PowerShell
  output/            # reports and QA images (gitignored, local only)
```

## Dependencies

- Python packages: `pip install -r scripts/pdf/requirements.txt`
  (PyMuPDF, NumPy, Pillow, OpenCV headless, SciPy).
- Command-line tools on `PATH`: **Ghostscript** (`gs`, tested with 10.08)
  and **qpdf** (tested with 12.4). On macOS: `brew install ghostscript qpdf`.
  Without `gs` the copies are cropped but not compressed; without `qpdf` they
  are not linearised.

## Commands

```bash
python scripts/pdf/process_batch.py --all                 # every edition in src/data/issues.json
python scripts/pdf/process_batch.py --year 2006 --year 2007
python scripts/pdf/process_batch.py --id 2026-01 --force  # rebuild one edition
python scripts/pdf/process_batch.py --id 2002-01 --dry-run   # print the crop plan, write nothing
```

Options: `--force` (rebuild even if up to date), `--jobs N` (parallel
editions, default up to 6), `--skip-compress` (crop only), `--no-qa` (no QA
images). A `--no-qa` build removes the edition's old QA and review images,
because they no longer match the new copy, and records `"qa": false`; the
next run without `--no-qa` rebuilds that edition so its images exist again.
If `review_pages.pdf` is built while a flagged page has no image, the run
prints a warning naming the page.

The command is idempotent. An edition is skipped when its web copy exists and
nothing that affects it has changed: the master file (size and time), the
pipeline code and settings, the `gs` and `qpdf` versions, the edition title,
its entry in `overrides.json`, or whether it was built with `--skip-compress`
(so a normal run after a crop-only run compresses again). A full run of all
165 editions takes roughly 10 to 15 minutes on a 10-core Mac. A change to the
pipeline code also counts, so after one the next `--all` rebuilds every
edition.

The masters folder may be a symlink to a folder outside the repository;
reports still record `public/issues/...` paths.

## What happens to each edition

0. **Jacket** (only editions listed in `jackets.json`; see "Jackets" below).
   The cover jacket is added, or leading/trailing master pages are left
   out. The result, built in memory, takes the master's place in every step
   below. **Orientation.** Two masters (2011-06, 2012-07) were exported mirrored,
   one of them also upside down. The text layer gives the reading direction,
   so these pages get a mirror transform and/or a `/Rotate` fix. A fix is
   kept only if the page's ink footprint and its set of text characters are
   unchanged. Pages whose text runs sideways (landscape layouts) are flagged,
   never turned automatically.
1. **Content analysis** (`autocrop.analyse_page`). Each page is rendered at
   72 dpi and nearby ink is grouped into blobs. Faint specks are noise. Tiny
   isolated glyph fragments far from the content, or stuck to the page edge,
   are **stray marks**: left outside the crop and flagged. Everything else
   is content, including page frames, headers, footers and page numbers. Ink
   is never cut. Larger content far from the main block is kept and flagged.
2. **Crop plan** (`autocrop.plan_document`).
   - Interior pages of an edition share one visible size: the edition's
     typical content size plus uniform padding of 2.5% of the content width
     (about 11 to 13 pt). Each window sits where the typical content sits,
     shifted so it always holds the page's own content. Content that is a
     little larger than usual is centred, as long as every side keeps at
     least half the padding. Otherwise the window grows (to the content plus
     half the padding) and the page is flagged `size_differs`.
   - For each `size_differs` page the pipeline looks for **spill**: ink from
     the neighbouring page on the printed sheet (a few lines of the next
     article, a frame corner). Spill sits beyond the usual window, comes
     within 10 pt of the page edge and is separated from the page's own
     content by a white gap. If it finds spill, it **suggests** the override
     `{"mode": "drop_spill"}` (in `review_queue.json` and
     `proposed_overrides.json`). It never applies it on its own.
   - Cover candidates (the first two and last two pages) with full-bleed
     artwork are cropped exactly to the artwork, so there is no white
     border. In editions where every interior page has the same decorative
     frame (2020 onwards), the frame also looks like artwork. A cover
     candidate whose box has the frame's size and is not solidly coloured
     is therefore treated as an interior page.
   - Artwork is found only when it reads as one solid block. Inner covers
     with a patterned or light border (diamonds, flowers, leaves), and the
     odd solid one, are not detected, so they are kept as interior pages
     with a white margin. `overrides.json` sets `{"mode": "art"}` for the
     ones found so far: 2023-01 p2, and p2 and/or p27 of 2024-10, 2025-06,
     2026-03, 2026-04 and 2026-09. On A4 masters such pages carry only the
     information flag `cover_paper_size`, which is not in the review queue,
     so check the inner covers of each new edition in
     `qa/era_2020-2026.jpg`.
3. **Crop** (`autocrop.apply_plan`). Only `/CropBox` changes. Content,
   fonts and the text layer are untouched.
4. **Crop check.** The master, clipped to each window, must match the
   cropped page: same size, no shift, same text. A failing page is left
   uncropped and flagged.
5. **Metadata.** The masters' document properties contain PC account names,
   local file paths and similar. The web copy keeps only a title, such as
   "Sathya Sai Balavikas – January 2002 edition", plus the dates. The XMP
   metadata is removed, and so are OPI image links (2011-04 links its
   pictures to files on the designer's PC).
6. **Compression** (`compress_web.py`). Ghostscript `pdfwrite`
   (`-dUseCropBox`, so the crop becomes the page size):
   - colour and grey images above about 190 dpi go down to 150 dpi
     (bicubic) and are stored as high-quality JPEG (QFactor 0.25, no chroma
     subsampling);
   - CMYK becomes RGB;
   - fonts stay embedded and duplicate images are merged.

   Then `qpdf` linearises the file ("fast web view"), drops the XMP that
   Ghostscript writes, and recompresses streams.
7. **Compression check.** Every page of the compressed file is compared with
   its cropped page. The checks are size, registration, mean colour
   difference, per-channel colour shift, darkening (pages turning black) and
   identical text (whitespace ignored). A failing page is replaced by its
   uncompressed cropped page. The compressed file is used only if it is at
   least 3% smaller than the cropped one.
8. **Final check** of exactly the file that is published. Then the file is
   written atomically (temporary name, then rename).

Renders use ICC colour management, so CMYK pages are compared the way pdf.js
shows them.

## Outputs (`scripts/pdf/output/`, gitignored)

| Path | What |
|------|------|
| `web_stats.json` | Totals, sizes per era, methods, largest files, worst visual differences, one row per edition |
| `review_queue.json` | Editions and pages a person should look at, with an explanation of each flag and any suggested fix |
| `proposed_overrides.json` | Suggested page fixes (not applied), in `overrides.json` format |
| `editions/<id>.json` | Full record per edition: crop plan, per-page windows, content boxes, flags, check results |
| `qa/review_pages.pdf` | **Start here.** One page per flagged page at reading resolution (60 dpi). Left: the master with the published crop (red), the usual window (green), the crop with the suggestion (orange, dashed) and the detected content (blue). Right: the published page |
| `qa/review/<id>/p<NNN>.jpg` | The same review images, one file per page |
| `qa/editions/<id>.jpg` | Before/after sheet at 40 dpi for sample pages (first three, middle, last two, and up to six flagged pages) |
| `qa/era_<years>.jpg` | Pages 1, 2, 3, middle and last of every edition in an era, to check consistency |
| `_legacy_windows_run/` | Reports from the earlier trim-only pipeline, kept for reference |

All paths inside the reports are relative to the repository root. The QA
images show real page content, including children's names. They must never be
committed or published.

### Flags

Review flags (in `review_queue.json`):

| Flag | Meaning |
|------|---------|
| `stray_marks_dropped` | tiny isolated glyph fragments away from the page edge were left outside the crop |
| `text_outside_crop` | some text-layer characters lie outside the crop (usually those stray marks; not raised for pages set by an override) |
| `detached_content_kept` | content far from the main block was kept; the window grew to include it |
| `size_differs` | this page's window differs from the edition's usual size |
| `orientation_fixed` | the master page reads mirrored or upside down; the web copy reads normally |
| `orientation_fix_reverted` | an orientation fix was tried but changed the page, so it is as in the master |
| `compress_fallback` | the page failed the compression check; the uncompressed crop is used |
| `visual_diff_warn` | the compressed page differs more than usual (still under the failure limit) |
| `crop_check_failed` | the crop could not be verified; the page is left uncropped |
| `final_check_failed` | the published page failed verification |

Information flags (only in `editions/<id>.json`): `override` (the page was
set by `overrides.json`), `content_at_page_edge` (the content reaches the
page edge, so that side cannot get padding),
`blank`, `cover_paper_size` (a cover on a different paper size from the
interior keeps its own size), `edge_marks_dropped` (tiny marks stuck to the
page edge, usually bleed from a neighbouring page, were left outside the
crop), `sideways_text` (a landscape picture or puzzle printed sideways under
an upright page header; 11 pages in 2011 to 2013, left as printed; a `rotate`
override can turn one).

## Reviewing and overriding

1. Flip through `output/qa/review_pages.pdf` (or `review_queue.json` and the
   `qa` images). Where the page has a suggestion, the orange dashed box
   shows the crop you would get with it.
2. Copy the suggestions you agree with from `output/proposed_overrides.json`
   into `overrides.json`. Add your own fixes for other pages the same way.
   Then rerun those editions with `--id <id>`. Pages are numbered from 1.
   Boxes are `[x0, y0, x1, y1]` in points, in the page as displayed, with
   the origin at the top left.

```json
{
 "editions": {
  "2007-05": {
   "pad_frac": 0.03,
   "pages": {
    "30": {"mode": "template"},
    "18": {"mode": "drop_spill"},
    "1": {"mode": "art"},
    "2": {"mode": "interior"},
    "12": {"mode": "full"},
    "14": {"box": [20, 25, 575, 815]},
    "7": {"rotate": 90}
   }
  }
 }
}
```

| Key | Effect |
|-----|--------|
| `pad_frac` | padding as a share of content width for this edition (default 0.025) |
| `orientation: false` | don't fix mirrored or upside-down pages automatically |
| `skip_crop` / `skip_compress` | keep full pages / skip Ghostscript |
| page `mode: "drop_spill"` | leave out ink spilled in from a neighbouring page at the page edge (what the suggestions use); the page's own content is kept |
| page `mode: "template"` | use the edition's usual window even if that cuts ink (for messy pages where `drop_spill` is not enough) |
| page `mode: "art"` | crop to the full-bleed artwork. If none is detected, crop to the content box; edges where the artwork is solid move in to it, so no white hairline is left |
| page `mode: "interior"` | treat a cover candidate as an ordinary page |
| page `mode: "full"` | no crop |
| page `box` | exact crop window |
| page `rotate` | set the page's displayed rotation (0, 90, 180, 270) before cropping |
| page `orientation: false` | don't fix this page's orientation automatically (`jackets.py` sets it on jacket pages, which are cut upright from their source) |

## Jackets (`jackets.json`)

A printed edition has a jacket: outer front cover, inner front cover, the
contents and body, inner back cover, outer back cover. Most masters hold only
the contents and body. The editor's rule for web copies (revised 19 Dec
2026):

- Add jacket pages only when the **outer front, inner front and inner back**
  of that same edition are all found: genuine, in colour, the right month
  (read from the outer front), legible. The **outer back is optional** (some
  were never kept); it is added when found. Never adapted covers, never
  black-plate press copies.
- Outer front and inner front go before the contents page; the inner back,
  then the outer back if there is one, after the last page.
- Never a page missing in reading order. If a required jacket page is
  missing, add none: a master that carries a partial jacket (for example an
  outer and inner front without the inner back, as 2023-07) gets a web copy
  that starts at the contents page and ends with the last body page. This
  includes the typed "back cover matter" pages (బాక్ కవరు మాటరు: the text
  sent to the cover designer, sometimes with production notes) that many
  2006–2023 masters end with. Unlabelled framed "– బాబా" message pages at
  the end of 2002–2007 masters are kept: they are in the originals.
- A master that already holds its jacket (2013-05, 2020-06, 2022 onwards
  except 2023-07/08, 2024-08, 2025-01, 2025-03) stays as it is and needs no
  entry.

Each entry in `jackets.json` is keyed by edition id:

```json
"2012-05": {
 "status": "full",
 "cover_source": "2012-05-sheet",
 "pages": {
  "outer_front": {"file": "08_Archive_Data/.../title.pdf", "page": 1, "region": "sheet-br"},
  "inner_front": {"file": "...", "page": 1, "region": "sheet-tr"},
  "inner_back":  {"file": "...", "page": 1, "region": "sheet-tl", "rotate": 180},
  "outer_back":  {"file": "...", "page": 1, "region": "sheet-bl"}
 },
 "drop_master": {"trailing": 1}
},
"2011-02": {"status": "trim", "drop_master": {"trailing": 1}}
```

| Key | Meaning |
|-----|---------|
| `status` | `full` (jacket pages: `outer_front`, `inner_front`, `inner_back` required, `outer_back` optional) or `trim` (no jacket pages, master pages left out) |
| `pages.<role>.file`, `page` | cover source, relative to the handoff package root (the same files as `scripts/covers/sources.json`) |
| `region` | `sheet-tl` / `sheet-tr` / `sheet-bl` / `sheet-br`: a quadrant of a 1080 x 1440 pt printer sheet, cut exactly at its crop marks; `page`: the whole page (4-page title PDFs: outer front, inner front, inner back, outer back) |
| `rotate` | turns a cut page upright (the inner covers on some sheets are printed upside down) |
| `mode`, `box` | crop treatment of that jacket page (default `art`, as for covers). Jacket pages are never turned by the automatic orientation fix: a mirrored master (2012-07) would otherwise flip its jacket too |
| `drop_master` | `leading` / `trailing`: master pages left out at the start / end |

On the printer sheets the outer front is bottom right, the outer back bottom
left, the inner front top right and the inner back top left. The 2013 sheets
confirm the inner front: it is the page with Swami's picture and one of the
108 names, captioned "meaning and details on page 2". The 2006-01 title PDF
is imposed two-up (page 2: two outer spreads, page 3: two inner spreads);
its inner front is the right-hand page of the inner spread, as on the
sheets.

Page numbers in `overrides.json` stay master page numbers; `jackets.py`
renumbers them for the assembled copy. Jacket pages are cut as vectors
(`show_pdf_page`), so text and artwork keep their quality.

**Page numbers.** The search index and the catalogue give master page
numbers. Where pages are added before master page 1 (or leading master pages
are left out), `scripts/index-issues.mjs` writes `pageOffset` (web page minus
master page, the same for every master page kept) into
`src/data/issues.json`, and the site adds it to every deep link. A full
jacket gives `pageOffset: 2`; a trim that leaves out the two cover pages at
the start gives `pageOffset: -2` (2023-07), so the site must accept negative
offsets. Pages left out at the end need no offset, but a
deep link to such a page (the index has the cover-matter pages) lands past
the end of the web copy. The edition record in `output/editions/<id>.json`
has the page map (`jacket.page_map`).

Add an entry, run `process_batch.py --id <id>`, then `node
scripts/index-issues.mjs`, check `output/qa/editions/<id>.jpg`, and upload
the web copy again.

## Padding compared with the manual crop bench

The editor's manual crop bench (`tools/crop-bench/`) has one non-empty saved
job, `public_issues_2002_01.pdf.json`. It is the "2014 December titles"
preset: one fixed crop for every page, cutting about 36 pt (left), 58 pt
(top), 39 pt (right) and 85 pt (bottom) from the A4 page. On 2002-01 that
leaves a 520 x 699 pt page with about 37/48/32/20 pt of white around the
printed content. The jobs for 2002-02 and 2003-01 are all zeros (no crop).

The pipeline is tighter and even: 2.5% of the content width on every side
(11.25 pt on 2002-01, so a 472 x 654 pt page). To get closer to the manual
look, raise `pad_frac` in `autocrop.PARAMS` for everything, or per edition
in `overrides.json`. For example, 0.06 gives about 27 pt.

## Uploading to R2 and serving

Follow `docs/cloudflare-setup.md` and `worker/README.md`. The bucket stays
private and the Worker is the only way in. Upload from the project Mac with
the `wrangler login` session, not from CI:

```bash
cd worker
R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh            # all years
YEARS="2002 2003" R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh
```

The script uploads every `public/issues-web/YYYY/<slug>.pdf` to
`issues/YYYY/<slug>.pdf`. Upload again after a rebuild; the keys stay the
same. It needs no R2 access keys, and the bucket gets no `r2.dev` address or
custom domain.

Readers fetch a PDF from the Worker at `/pdf/issues/YYYY/<slug>.pdf` on the
site's own address. The Worker build sets `VITE_PDF_BASE=/pdf/`
(`worker/scripts/build-site.mjs`). In local development (`npm run dev`, no
`VITE_PDF_BASE`), the site reads `public/issues-web/` directly
(`src/lib/issues.ts`).
