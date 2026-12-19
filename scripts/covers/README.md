# Edition cover thumbnails

Makes the front-cover thumbnail of every edition in `src/data/issues.json`
(`public/covers/YYYY/<slug>.jpg`, 480 px wide, cropped exactly to the cover
edge) and the homepage carousel images (`public/brand/cover-slideshow/`).

Many edition PDFs do not open with their cover. For those the most likely
cover is borrowed and its printed month and year are re-set to the edition's.
Where each thumbnail came from is recorded quietly in `manifest.json`. The
site never shows it, and `issues.json` keeps its shape.

## Run

From the repo root, with the package's Python environment (PyMuPDF, Pillow,
numpy, opencv-python):

```sh
python scripts/covers/inventory.py            # optional: look for new cover files
python scripts/covers/build.py --slideshow    # thumbnails, manifest, QA sheets (a few minutes)
node scripts/index-issues.mjs                 # keeps manifest covers, fills in page counts
```

`build.py --only 2002-03,2011-02` rebuilds just those editions, plus any
edition that is not in `manifest.json` yet (it says so). `index-issues.mjs`
never overwrites a thumbnail listed in the manifest. It still renders page 1
for any edition the manifest does not cover.

To add an edition: put its PDF under `public/issues/`, run
`node scripts/index-issues.mjs` (adds it to `issues.json`), then
`build.py` (gives it a proper cover and a manifest entry), then
`index-issues.mjs` once more. Check `output/qa/all_covers.jpg`.

Source files (archive data, edition PDFs) are only read, never written.

## How a cover is chosen

| status | meaning |
| --- | --- |
| `page1` | the edition PDF opens with its own cover; cropped to the artwork, without the white page margin |
| `original` | a separate genuine cover of the same month exists (see `sources.json`) |
| `adapted` | no cover of its own survives: a cover chosen in the order below is used, and its month line is re-set. Thumbnail only: adapted covers are never put into the edition PDFs |

A design cycle runs from November to the next October: covers changed for the
birthday edition in November. For an edition without a genuine colour cover of
its own, the editor's order is:

1. a cover of the **same design cycle**, nearest month (no `rule` in the
   manifest).
   Ties go to the same calendar year, then to the better source (vector PDF
   before scan before photo);
2. if the cycle's own cover survives only as a black-plate press copy or a
   special, the **same design** from the nearest cycle that has it in colour
   (`rule: attested-design`, `confidence: medium`). Example: cycle 2010 (Nov
   2010 to Oct 2011) has the Oct 2011 black plate (`2011-10-grey`), which
   shows the sky design of the 2012 sheets;
3. otherwise the **latest design from before** the cycle (`rule:
   earlier-design`, `confidence: low`). A later design is never used: the build
   stops instead and asks for a source.

`cycle_sources` in `sources.json` overrides that choice where a person decided
otherwise from the evidence; the reason is copied into the manifest notes.
One-off specials (`special_only`) and black-plate press copies (`greyscale`)
are never borrowed as images; they only attest a design.

The new month uses the spelling the edition itself prints on its title line,
for example ఏప్రియల్, జులై, ఆగష్టు, డిశంబర్ or డిసెంబరు (`config.MONTH_VARIANTS`
and their Anu glyph codes in `config.MONTH_ANU6`). If a title line cannot be
read, the build warns and the manifest says "edition spelling not recognised;
standard spelling used"; add the spelling to `config.py` (both
`MONTH_VARIANTS` and its glyph code in `MONTH_ANU6`; `config.py` refuses to
load if a spelling has no code), or, where the decoder misreads the title
line, to `spelling_overrides` in `sources.json` after reading it by eye.
The edit is surgical:

* **PDF covers** (printer sheets, title artwork, edition page 1). The old line
  is found by matching the printed month, set in the embedded Anu Kranthi font,
  against the page's text layer. That match gives the exact size and baseline.
  The line is removed in a scratch copy of the page and re-set in the same
  font, size and colour. It is left-, centre- or right-aligned as that design
  aligns its month (inferred from the design's other covers, or set in
  `anchor_overrides`). Only the glyph pixels change.
* **Scans** (2002). The year is matched in Brahma digits and the month word in
  Kranthi, each with a fitted size and width. The old glyphs are inpainted, with
  the scan's grain added back. The new word is drawn with the scan's blur and
  ink colour. An unchanged year keeps its own scanned pixels.

## Edges

Every cover is cropped to its trim. Where the crop still catches a 1-3 px
stray line (the neighbouring page on a printer sheet, or artwork whose own
last row is white), `analyse.seam_shave` finds it on the untouched render and
the same pixels are shaved from the source and adapted images. The crop box in
the manifest is the final one. A design that merely gets lighter or darker
towards its edge is left alone. The QA step re-checks every thumbnail and
carousel image and lists any remaining seam in `output/qa/edges.txt`.

## Files

* `sources.json`: the curated cover sources (hand-checked; file names in the
  archive are not trusted), design names, overrides and reference files.
* `manifest.json`: generated. For each edition it records the source file
  (relative to the package root), source type, design cycle, status, crop box,
  what was edited, confidence and notes. It also lists the genuine same-month
  covers, for a possible later decision to add covers to the PDFs, and the
  design cycles with no surviving cover.
* `config.py`, `fonts.py`, `analyse.py`, `edit.py`, `build.py`, `inventory.py`: the pipeline.
* `output/` (gitignored): QA sheets (`qa/all_covers.jpg` and
  `qa/adapted/<id>.jpg`), the inventory, caches, and `fontcache/`. The Anu font
  subsets in `fontcache/` are extracted from the archive PDFs and are
  third-party: never commit them.

Decoding live Telugu text uses `anu_decoder.py` from the
`ssbm-extraction-index-search` repo next to this one. That decoder needs its
local, uncommitted `telugu-encoder/u2a7mappings.json`.
