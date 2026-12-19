"""Cover jackets and trimmed starts for web copies, driven by jackets.json.

A printed edition has a jacket: outer front cover, inner front cover, the
contents and body, inner back cover, outer back cover. Most masters hold only
the contents and body. The editor's rule for the web copy (revised 19 Dec
2026):

* add jacket pages only when the outer front, the inner front and the inner
  back of that same edition are all found (genuine, in colour, the right
  month, legible); the outer back is added when found, but some were never
  kept, so it is optional; never adapted covers;
* never a page missing in reading order: a copy that shows an outer cover and
  then jumps to the body is missing a page. If a required jacket page is
  missing, add none, and a master that carries such a partial jacket gets a
  web copy that starts at the contents page (and ends with the last body
  page).

``jackets.json`` lists, per edition id, either a full jacket (three or four
pages, each cut from a cover source: a quadrant of a 1080 x 1440 pt printer
sheet or a whole page of a title PDF) or a trim (master pages left out at the
start or end). Masters are never modified: ``assemble`` builds the edition's source
document in memory and ``process_batch.py`` crops, compresses and verifies it
like any master.

The web copy then numbers pages differently from the master. The search
index and the catalogue give master page numbers, so ``page_offset`` (web
page index minus master page index, the same for every master page kept) goes
into ``src/data/issues.json`` as ``pageOffset`` (``scripts/index-issues.mjs``
reads it from here).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
JACKETS = HERE / "jackets.json"
# Paths in jackets.json are relative to the handoff package root (the folder
# holding 06_Repositories/ and 08_Archive_Data/), as in scripts/covers.
PACKAGE = Path(os.environ.get("SSBM_PACKAGE_ROOT", HERE.parents[3])).resolve()

ROLES = ("outer_front", "inner_front", "inner_back", "outer_back")
REQUIRED = ("outer_front", "inner_front", "inner_back")  # outer_back is optional
FRONT = ("outer_front", "inner_front")
BACK = ("inner_back", "outer_back")

# Trim boxes on the 1080 x 1440 pt printer sheets, from the crop marks at
# x 29.8 / 540 / 1050.2 and y 30.9 / 711.5 / 728.5 / 1409.1 (PyMuPDF
# coordinates, origin top left). The front cover is bottom right, the back
# cover bottom left; the top row holds the inner covers (inner front top
# right, inner back top left), on some sheets turned by 180 degrees.
SHEET_REGIONS = {
    "sheet-tl": (29.8, 30.9, 540.0, 711.5),
    "sheet-tr": (540.0, 30.9, 1050.2, 711.5),
    "sheet-bl": (29.8, 728.5, 540.0, 1409.1),
    "sheet-br": (540.0, 728.5, 1050.2, 1409.1),
}


def load() -> dict:
    if not JACKETS.exists():
        return {}
    return json.loads(JACKETS.read_text(encoding="utf-8")).get("editions", {})


def _src_path(spec: dict) -> Path:
    return PACKAGE / spec["file"]


def source_files(entry: dict) -> list[Path]:
    return sorted({_src_path(spec) for spec in (entry.get("pages") or {}).values()})


def fingerprint_payload(entry: dict) -> dict:
    """The entry plus size and time of every source file it cuts from."""
    files = {}
    for f in source_files(entry):
        st = f.stat()
        files[f.relative_to(PACKAGE).as_posix()] = [st.st_size, st.st_mtime_ns]
    return {"entry": entry, "files": files}


def _validate(eid: str, entry: dict, n_master: int) -> tuple[list[str], list[str], int, int]:
    status = entry.get("status")
    pages = entry.get("pages") or {}
    if status == "full":
        missing = [r for r in REQUIRED if r not in pages]
        if missing:
            raise ValueError(f"{eid}: a jacket needs the outer front, inner front and inner back; missing {missing}")
        unknown = [r for r in pages if r not in ROLES]
        if unknown:
            raise ValueError(f"{eid}: unknown jacket roles {unknown}")
        front, back = list(FRONT), [r for r in BACK if r in pages]
    elif status == "trim":
        if pages:
            raise ValueError(f"{eid}: a trim entry adds no jacket pages")
        front, back = [], []
    else:
        raise ValueError(f"{eid}: status must be 'full' or 'trim', not {status!r}")
    drop = entry.get("drop_master") or {}
    lead, trail = int(drop.get("leading", 0)), int(drop.get("trailing", 0))
    if lead < 0 or trail < 0 or lead + trail >= n_master:
        raise ValueError(f"{eid}: drop_master {drop} leaves no master page of {n_master}")
    return front, back, lead, trail


def plan(eid: str, entry: dict, n_master: int) -> dict:
    """Page map of the web copy. Only leading/trailing master pages can be
    left out, so one offset maps every kept master page."""
    front, back, lead, trail = _validate(eid, entry, n_master)
    kept = list(range(lead, n_master - trail))
    page_map = [{"role": r} for r in front]
    page_map += [{"master": i + 1} for i in kept]
    page_map += [{"role": r} for r in back]
    for k, m in enumerate(page_map):
        m["web"] = k + 1
    return {
        "status": entry["status"],
        "master_pages": n_master,
        "web_pages": len(page_map),
        "kept_master": [kept[0] + 1, kept[-1] + 1],
        "page_offset": len(front) - lead,
        "page_map": page_map,
    }


def _add_jacket_page(out: pymupdf.Document, spec: dict, cache: dict) -> None:
    path = _src_path(spec)
    src = cache.get(path)
    if src is None:
        src = cache[path] = pymupdf.open(path)
    pno = int(spec.get("page", 1)) - 1
    region = spec.get("region", "page")
    rotate = int(spec.get("rotate", 0)) % 360
    if region == "page" and rotate == 0 and "clip" not in spec:
        out.insert_pdf(src, from_page=pno, to_page=pno)
        return
    if "clip" in spec:
        clip = pymupdf.Rect(spec["clip"])
    elif region == "page":
        clip = src[pno].rect
    else:
        clip = pymupdf.Rect(SHEET_REGIONS[region])
    w, h = (clip.height, clip.width) if rotate in (90, 270) else (clip.width, clip.height)
    page = out.new_page(width=w, height=h)
    page.show_pdf_page(page.rect, src, pno, clip=clip, rotate=rotate)


def assemble(master: pymupdf.Document, eid: str, entry: dict) -> tuple[bytes, dict]:
    """The edition's source document for the web copy, in memory."""
    info = plan(eid, entry, master.page_count)
    pages = entry.get("pages") or {}
    out = pymupdf.open()
    cache: dict = {}
    # Consecutive master pages go in with ONE insert_pdf call: separate calls
    # copy the shared fonts and images once per page (a 25-page edition went
    # from 12 font objects to 60, and Ghostscript does not merge them again).
    run: list[int] = []

    def flush() -> None:
        if run:
            out.insert_pdf(master, from_page=run[0] - 1, to_page=run[-1] - 1)
            run.clear()

    try:
        for m in info["page_map"]:
            if "role" in m:
                flush()
                _add_jacket_page(out, pages[m["role"]], cache)
            elif run and m["master"] != run[-1] + 1:
                flush()
                run.append(m["master"])
            else:
                run.append(m["master"])
        flush()
        data = out.tobytes(garbage=3, deflate=True)
    finally:
        out.close()
        for d in cache.values():
            d.close()
    return data, info


def translate_override(override: dict, entry: dict, info: dict) -> dict:
    """overrides.json numbers pages as in the master. Renumber them for the
    assembled copy (settings for left-out pages are dropped) and give jacket
    pages their own mode (default: crop to the artwork). Jacket pages are cut
    upright from their source, so the automatic orientation fix leaves them
    alone (a mirrored master would otherwise flip them too)."""
    if not override and not entry.get("pages"):
        return override
    master_to_web = {m["master"]: m["web"] for m in info["page_map"] if "master" in m}
    out = {k: v for k, v in override.items() if k != "pages"}
    pages = {}
    for key, po in (override.get("pages") or {}).items():
        web = master_to_web.get(int(key))
        if web is not None:
            pages[str(web)] = po
    specs = entry.get("pages") or {}
    for m in info["page_map"]:
        if "role" in m:
            spec = specs[m["role"]]
            po = {"mode": spec.get("mode", "art"), "orientation": False}
            if "box" in spec:
                po["box"] = spec["box"]
            pages[str(m["web"])] = po
    if pages:
        out["pages"] = pages
    return out
