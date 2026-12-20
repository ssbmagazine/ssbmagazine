"""Front-cover thumbnails for every edition, with a quiet provenance manifest.

For each edition in src/data/issues.json:
  page1    the edition PDF opens with its own cover: cropped to the cover edge.
  original a separate genuine cover of the same month exists (sources.json).
  adapted  no cover of its own: the most likely cover is borrowed and its
           printed month and year are re-set to the edition's, in the spelling
           that edition itself prints. Editor's order: a cover of the same
           design cycle (nearest month); else the design that a genuine cover
           of that cycle (a press copy or a special) shows; else the latest
           design from before the cycle. Never a later design.

Writes public/covers/YYYY/<slug>.jpg (480 px wide, cropped to the trim),
scripts/covers/manifest.json, and QA sheets under scripts/covers/output/qa/.
Source files are only read. Run from anywhere:

    python scripts/covers/build.py              # everything
    python scripts/covers/build.py --only 2002-03,2011-02
    python scripts/covers/build.py --slideshow  # homepage carousel images too
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import statistics
import sys
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyse import (MONTH_RE, MonthLine, PdfFront, apply_shave, edge_seams, find_month_line,  # noqa: E402
                     find_raster_line, live_lines, open_image, open_pdf_front, seam_shave, trim_box, trim_scan)
from config import (COVERS_DIR, ISSUES_JSON, MANIFEST_JSON, MONTH_ANU6, MONTH_VARIANTS, MONTHS_TE, OUTPUT,  # noqa: E402
                    QA_DIR, SITE, SLIDE_QUALITY, SLIDE_WIDTH, SLIDESHOW_DIR, SOURCES_JSON, THUMB_QUALITY,
                    THUMB_WIDTH, cycle_of, month_index, rel)
from edit import line_raw, pdf_adapt, raster_adapt  # noqa: E402
from fonts import FontPool  # noqa: E402

CACHE = OUTPUT / "editions-cache.json"
RENDER_SCALE = 2  # render at 2x the thumbnail width, then downsample
PAGE1_COVER_SATURATION = 12.0  # mean chroma (0-255) of page 1; contents pages are near grey

# Homepage carousel: file name -> source id.
# One slide per cover design (genuine covers only, never adapted ones).
SLIDESHOW = {
    "2002-01.jpg": "2002-01-photo",
    "2002-early.jpg": "2002-11-scan",
    "2002-a.jpg": "2002-04-scan",
    "2005-11.jpg": "2005-11-photo",
    "2006-01.jpg": "2006-01-sheet",
    "2007-12.jpg": "2007-12-sheet",
    "2008-11.jpg": "2008-11-sheet",
    "2011-05.jpg": "2011-05-sheet",
    "2012-05.jpg": "2012-05-sheet",
    "2013-11.jpg": "2013-11-sheet",
    "2014-12.jpg": "2014-12-title",
    "2015-11.jpg": "2015-11-title",
    "2020-01.jpg": "2020-01-title",
    "2020-11.jpg": "2020-11-title",
    "2023-11.jpg": "2023-11-title",
    "2025-11.jpg": "2025-11-title",
}


# ------------------------------------------------------------------ editions


def load_editions() -> list[dict]:
    return json.loads(ISSUES_JSON.read_text(encoding="utf-8"))


def edition_pdf(e: dict) -> Path:
    return SITE / "public" / e["pdf"]


def _chroma(page: pymupdf.Page) -> float:
    zoom = 120 / page.rect.width
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csRGB)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).astype(np.float32)
    return float((a.max(axis=2) - a.min(axis=2)).mean())


def _spelling(doc: pymupdf.Document, e: dict) -> tuple[str | None, str | None, dict | None]:
    """How the edition itself spells its month: (word, where, page-1 cover line)."""
    hits = []  # (page, size, word)
    cover_line = None
    for pno in range(min(6, doc.page_count)):
        page = doc[pno]
        for ln in live_lines(page, page.rect):
            text = ln["decoded"].replace(" ", "")
            for m in MONTH_RE.finditer(text):
                word, year = m.group(1), int(m.group(2))
                if year == e["year"] and MONTH_VARIANTS[word] == e["month"]:
                    hits.append((pno, ln["size"], word))
                    if pno == 0 and cover_line is None:
                        cover_line = {"word": word, "size": ln["size"]}
    if not hits:
        return None, None, None
    first = [h for h in hits if h[0] <= 1]
    if first:
        top = max(h[1] for h in first)
        words = collections.Counter(h[2] for h in first if h[1] == top)
        return words.most_common(1)[0][0], "edition's own title line", cover_line
    words = collections.Counter(h[2] for h in hits)
    return words.most_common(1)[0][0], "edition's running heads", cover_line


# Cache entries are invalidated when the known month spellings change.
SPELLING_KEY = hashlib.md5("|".join(sorted(MONTH_VARIANTS)).encode("utf-8")).hexdigest()[:8]


def edition_facts(editions: list[dict]) -> dict:
    """Page-1 chroma and month spelling per edition (cached by PDF size, mtime and known spellings)."""
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    changed = False
    for e in editions:
        pdf = edition_pdf(e)
        st = pdf.stat()
        key = f"{st.st_size}:{int(st.st_mtime)}:{SPELLING_KEY}"
        if cache.get(e["id"], {}).get("key") == key:
            continue
        doc = pymupdf.open(pdf)
        word, where, cover_line = _spelling(doc, e)
        cache[e["id"]] = {"key": key, "chroma": round(_chroma(doc[0]), 2), "spelling": word,
                          "spelling_from": where, "page1_line": cover_line}
        doc.close()
        changed = True
    if changed:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return cache


# ------------------------------------------------------------------- sources


def source_type(s: dict) -> str:
    if s.get("type"):
        return s["type"]
    if s["kind"] == "image":
        return "photo" if s["file"].startswith("04_") else "scan"
    return {"sheet-front": "printer-sheet", "artwork": "title-artwork", "page": "pdf-page"}[s["region"]]


def source_date(s: dict) -> tuple[int, int] | None:
    if s.get("printed"):
        return s["printed"]["year"], s["printed"]["month"]
    if s.get("date"):
        return tuple(s["date"])
    return None


def load_sources(editions: list[dict], facts: dict) -> tuple[dict, list[dict]]:
    data = json.loads(SOURCES_JSON.read_text(encoding="utf-8"))
    sources = {s["id"]: dict(s) for s in data["sources"]}
    # Editions whose PDF opens with a real cover are sources too.
    for e in editions:
        f = facts[e["id"]]
        if f["chroma"] < PAGE1_COVER_SATURATION:
            continue
        line = f.get("page1_line")
        sid = f"edition-{e['id']}"
        sources[sid] = {
            "id": sid,
            "file": rel(edition_pdf(e)),
            "kind": "pdf",
            "region": "artwork",
            "page": 1,
            "type": "edition-page1",
            "edition": e["id"],
            "printed": ({"year": e["year"], "month": e["month"], "text": f"{line['word']} {e['year']}"}
                        if line and e["month"] else None),
            "date": [e["year"], e["month"]] if e["month"] else None,
            "design": f"page1-cycle{cycle_of(e['year'], e['month'])}" if e["month"] else "special",
            "special_only": e["type"] != "monthly" or e["id"] in data.get("special_editions", []),
        }
    for s in sources.values():
        s["source_type"] = source_type(s)
        d = source_date(s)
        s["ym"] = d
        s["cycle"] = cycle_of(*d) if d else None
    return sources, data.get("references", [])


QUALITY = {"edition-page1": 0, "title-artwork": 0, "printer-sheet": 0, "scan": 1, "photo": 2}


def edition_cycle(e: dict) -> int | None:
    return cycle_of(e["year"], e["month"]) if e["month"] else None


def attested_designs(cyc: int, sources: dict) -> dict[str, list[str]]:
    """Designs that a genuine cover of this cycle shows, also where that cover
    cannot be borrowed itself (black-plate press copies, specials) -> ids."""
    out: dict[str, list[str]] = {}
    for s in sources.values():
        d = s.get("design")
        if s.get("cycle") == cyc and d and not d.startswith("page1-") and d != "special":
            out.setdefault(d, []).append(s["id"])
    return out


def adapt_rule(e: dict, s: dict, sources: dict) -> str:
    """Which step of the editor's order picked an adapted cover."""
    cyc = edition_cycle(e)
    if s["cycle"] == cyc:
        return "same-cycle"
    if s.get("design") in attested_designs(cyc, sources):
        return "attested-design"
    return "earlier-design" if s["cycle"] < cyc else "later-design"


def choose(e: dict, sources: dict, cycle_sources: dict | None = None) -> tuple[str, dict, list[dict]]:
    """Status and source for an edition: page1, original or adapted.

    The editor's order for an edition without a genuine colour cover of its own:
    1. a cover of the same design cycle (Nov-Oct), nearest month;
    2. otherwise, if a genuine cover of that cycle survives only as a black-plate
       press copy or a special, the same design from the nearest cycle that has it
       in colour (the design is attested for the cycle);
    3. otherwise the latest design from before the cycle. A later design is never
       used, and a design is not assumed to have run on for years beyond that.
    cycle_sources (sources.json) names the source for a cycle where a person
    decided otherwise from the evidence.
    """
    if not e["month"]:
        page1 = [s for s in sources.values() if s.get("edition") == e["id"]]
        if not page1:
            raise SystemExit(f"{e['id']}: special edition without a cover on page 1; add a source for it")
        return "page1", page1[0], []
    ym = (e["year"], e["month"])
    own = [s for s in sources.values() if s.get("ym") == ym and not s.get("greyscale")
           and (s.get("edition") in (None, e["id"]))]
    if e["type"] != "monthly":
        own = [s for s in own if s.get("edition") == e["id"]]
    page1 = [s for s in own if s.get("edition") == e["id"]]
    if page1:
        return "page1", page1[0], [s for s in own if s is not page1[0]]
    if own:
        own.sort(key=lambda s: QUALITY[s["source_type"]])
        return "original", own[0], own[1:]
    cyc = cycle_of(*ym)
    idx = month_index(*ym)
    forced = (cycle_sources or {}).get(str(cyc))
    if forced:
        return "adapted", sources[forced["source"]], []
    bases = [s for s in sources.values() if s.get("ym") and not s.get("special_only") and not s.get("greyscale")]

    def nearest(cands: list[dict]) -> dict:
        return sorted(cands, key=lambda s: (abs(s["cycle"] - cyc), abs(month_index(*s["ym"]) - idx),
                                            s["ym"][0] != e["year"], QUALITY[s["source_type"]], s["id"]))[0]

    same = [s for s in bases if s["cycle"] == cyc]
    if same:
        return "adapted", nearest(same), []
    attested = attested_designs(cyc, sources)
    same_design = [s for s in bases if s.get("design") in attested]
    if same_design:
        return "adapted", nearest(same_design), []
    earlier = [s for s in bases if s["cycle"] < cyc]
    if not earlier:
        raise SystemExit(f"{e['id']}: no cover from its design cycle or before it; add a source "
                         "(a later design is never used)")
    latest = max(month_index(*s["ym"]) for s in earlier)
    return "adapted", nearest([s for s in earlier if month_index(*s["ym"]) == latest]), []


def design_anchors(sources: dict, lines: dict) -> dict:
    """left / center / right per design, from the spread of month-line ink across its covers."""
    groups = collections.defaultdict(list)
    for sid, ml in lines.items():
        s = sources[sid]
        if ml is None or ml.mode == "raster" or s.get("special_only"):
            continue
        x0 = ml.ink[0] - ml.extra.get("clip_x0", 0)
        x1 = ml.ink[2] - ml.extra.get("clip_x0", 0)
        groups[s["design"]].append((x0, (x0 + x1) / 2, x1))
    anchors = {}
    for design, xs in groups.items():
        if len(xs) < 2:
            continue
        spreads = {name: statistics.pstdev(v[i] for v in xs) for i, name in enumerate(("left", "center", "right"))}
        anchors[design] = min(spreads, key=spreads.get)
    return anchors


# -------------------------------------------------------------------- render


def _save(img: Image.Image, path: Path, width: int, quality: int) -> None:
    if img.width != width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality, optimize=True)


class Cover:
    """A source opened once: front image at work resolution and its month line."""

    def __init__(self, s: dict, pool: FontPool, width_px: int):
        self.s = s
        self.pool = pool
        self.width_px = width_px
        self.front: PdfFront | None = None
        self.image: Image.Image | None = None
        if s["kind"] == "pdf":
            self.front = open_pdf_front(s["file"], s.get("page", 1), s["region"])
        else:
            self.image = open_image(s["file"])
        self._line: MonthLine | None | bool = False
        self._shave: dict[str, int] | None = None

    @property
    def shave(self) -> dict[str, int]:
        """Light seam to shave off each edge, measured once on the untouched render."""
        if self._shave is None:
            self._shave = seam_shave(self._render_raw())
        return self._shave

    @property
    def crop(self) -> dict:
        sh = self.shave
        if self.front:
            r = self.front.clip
            k = r.width / self.width_px  # pt per work pixel
            box = (r.x0 + sh.get("left", 0) * k, r.y0 + sh.get("top", 0) * k,
                   r.x1 - sh.get("right", 0) * k, r.y1 - sh.get("bottom", 0) * k)
            return {"unit": "pt", "page": self.s.get("page", 1), "box": [round(v, 1) for v in box]}
        x0, y0, x1, y1 = self._trim_box()
        return {"unit": "px", "box": [x0 + sh.get("left", 0), y0 + sh.get("top", 0),
                                      x1 - sh.get("right", 0), y1 - sh.get("bottom", 0)]}

    def _trim_box(self) -> tuple[int, int, int, int]:
        return trim_box(self.image)

    def line(self) -> MonthLine | None:
        if self._line is False:
            try:
                if self.front:
                    ml = find_month_line(self.front, self.s, self.pool)
                    if ml:
                        ml.extra["clip_x0"] = self.front.clip.x0
                else:
                    ml = find_raster_line(self.image, self.s, self.pool)
            except Exception as exc:  # noqa: BLE001 - reported in the manifest
                print(f"  ! month line of {self.s['id']}: {exc}", file=sys.stderr)
                ml = None
            self._line = ml
        return self._line

    def _render_raw(self) -> Image.Image:
        if self.front:
            return self.front.render(self.width_px)
        return trim_scan(self.image)

    def render(self) -> Image.Image:
        return apply_shave(self._render_raw(), self.shave)

    def adapt(self, word: str, year: int, anchor: str) -> tuple[Image.Image, dict]:
        ml = self.line()
        if self.front:
            img, info = pdf_adapt(self.front, ml, line_raw(word, year, ml.sep), anchor, self.pool, self.width_px)
        else:
            img, info = raster_adapt(self.image, ml, MONTH_ANU6[word], str(year), self.pool)
            img = trim_scan(img)
        return apply_shave(img, self.shave), info


# ------------------------------------------------------------------------ QA


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()


def contact_sheet(entries: list[dict], path: Path) -> None:
    cols, tw, th = 12, 160, 213
    rows = (len(entries) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 8), rows * (th + 34)), "white")
    draw = ImageDraw.Draw(sheet)
    font = _font(13)
    colours = {"page1": (40, 120, 40), "original": (30, 70, 160), "adapted": (190, 90, 0)}
    for i, m in enumerate(entries):
        im = Image.open(SITE / "public" / m["thumbnail"]).convert("RGB")
        im = im.resize((tw, round(im.height * tw / im.width)), Image.LANCZOS)
        x, y = (i % cols) * (tw + 8) + 4, (i // cols) * (th + 34) + 4
        sheet.paste(im.crop((0, 0, tw, min(th, im.height))), (x, y))
        tag = {"page1": "P", "original": "O", "adapted": "A"}[m["status"]]
        conf = m["confidence"][0].upper()
        draw.text((x, y + th + 3), f"{m['id']} {tag}/{conf}", fill=colours[m["status"]], font=font)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, quality=85)


def side_by_side(eid: str, before: Image.Image, after: Image.Image, zoom_box: tuple[float, float, float, float],
                 path: Path) -> None:
    """Source vs adapted, with the month area enlarged under each."""
    h = 640
    b = before.resize((round(before.width * h / before.height), h), Image.LANCZOS)
    a = after.resize((round(after.width * h / after.height), h), Image.LANCZOS)
    x0, y0, x1, y1 = zoom_box  # fractions of the cover
    def zoom(im: Image.Image) -> Image.Image:
        c = im.crop((int(x0 * im.width), int(y0 * im.height), int(x1 * im.width), int(y1 * im.height)))
        f = (b.width - 10) / c.width
        return c.resize((b.width - 10, max(1, round(c.height * f))), Image.LANCZOS)
    zb, za = zoom(before), zoom(after)
    W = b.width + a.width + 30
    H = h + max(zb.height, za.height) + 50
    sheet = Image.new("RGB", (W, H), "white")
    sheet.paste(b, (10, 30))
    sheet.paste(a, (b.width + 20, 30))
    sheet.paste(zb, (10, h + 40))
    sheet.paste(za, (b.width + 20, h + 40))
    d = ImageDraw.Draw(sheet)
    d.text((10, 8), "source", fill="black", font=_font(16))
    d.text((b.width + 20, 8), f"adapted for {eid}", fill="black", font=_font(16))
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, quality=88)


# ---------------------------------------------------------------------- main


def design_cycles(design: str | None, sources: dict) -> list[int]:
    """Cycles in which a design is attested by any source (specials and press copies included)."""
    if not design:
        return []
    return sorted({x["cycle"] for x in sources.values() if x.get("design") == design and x.get("cycle") is not None})


def bracketed(e: dict, s: dict, sources: dict) -> tuple[int, int] | None:
    """(before, after) cycles when the borrowed design is attested on both sides of the edition's cycle."""
    ec = edition_cycle(e)
    cycles = design_cycles(s.get("design"), sources)
    before = [c for c in cycles if c < ec]
    after = [c for c in cycles if c > ec]
    return (before[-1], after[0]) if before and after else None


def confidence(e: dict, s: dict, status: str, sources: dict) -> str:
    if status != "adapted":
        return "high"
    dc = abs(s["cycle"] - edition_cycle(e))
    dm = abs(month_index(*s["ym"]) - month_index(e["year"], e["month"]))
    if dc:
        # Another cycle's cover: medium when a genuine cover of the edition's own
        # cycle shows the same design, or the design is known before and after the gap.
        if s.get("design") in attested_designs(edition_cycle(e), sources):
            return "medium"
        return "medium" if bracketed(e, s, sources) else "low"
    return "high" if dm <= 2 else "medium"


def build(only: set[str] | None, qa: bool) -> dict:
    editions = load_editions()
    facts = edition_facts(editions)
    sources, references = load_sources(editions, facts)
    data = json.loads(SOURCES_JSON.read_text(encoding="utf-8"))
    pool = FontPool()
    work_w = THUMB_WIDTH * RENDER_SCALE
    covers: dict[str, Cover] = {}

    def cover(sid: str) -> Cover:
        if sid not in covers:
            covers[sid] = Cover(sources[sid], pool, work_w)
        return covers[sid]

    cycle_sources = data.get("cycle_sources", {})
    spelling_overrides = data.get("spelling_overrides", {})
    plan = {e["id"]: choose(e, sources, cycle_sources) for e in editions}

    # Month lines of every PDF source of a known design, for alignment rules.
    lines = {}
    for sid, s in sources.items():
        if s["kind"] == "pdf" and s.get("printed") and not s.get("greyscale") and not s.get("special_only"):
            lines[sid] = cover(sid).line()
    anchors = design_anchors(sources, lines)
    anchors.update(data.get("anchor_overrides", {}))
    print("anchors:", anchors)

    old = json.loads(MANIFEST_JSON.read_text(encoding="utf-8")) if MANIFEST_JSON.exists() else {}
    old_entries = {m["id"]: m for m in old.get("editions", [])}
    entries = []
    for e in editions:
        status, s, alts = plan[e["id"]]
        if only and e["id"] not in only:
            if e["id"] in old_entries:
                entries.append(old_entries[e["id"]])
                continue
            # Not in the manifest yet (a new edition): build it too, or it would drop out.
            print(f"  note: {e['id']} is not in manifest.json yet; building it as well", file=sys.stderr)
        c = cover(s["id"])
        f = facts[e["id"]]
        spelled = spelling_overrides.get(e["id"])
        if spelled:
            word = spelled["word"]
            spelling_from = f"edition's own title line, read by eye ({spelled['read_by']})"
        elif f["spelling"]:
            word, spelling_from = f["spelling"], f["spelling_from"]
        else:
            word = MONTHS_TE[e["month"] - 1] if e["month"] else None
            spelling_from = "edition spelling not recognised; standard spelling used"
        entry = {
            "id": e["id"],
            "thumbnail": e["cover"],
            "status": status,
            "source": {
                "id": s["id"],
                "file": s["file"],
                "page": s.get("page", 1) if s["kind"] == "pdf" else None,
                "type": s["source_type"],
                "printed": s["printed"]["text"] if s.get("printed") else None,
                "design": s.get("design"),
            },
            "edition_cycle": edition_cycle(e),
            "source_cycle": s["cycle"],
            "crop": c.crop,
            "edit": None,
            "confidence": confidence(e, s, status, sources),
            "notes": [],
        }
        grey = [g for g in sources.values() if g.get("greyscale") and g.get("ym") == (e["year"], e["month"])]
        alts = alts + grey
        if alts:
            entry["also_genuine"] = [{"file": a["file"], "page": a.get("page", 1) if a["kind"] == "pdf" else None,
                                      "type": a["source_type"], "colour": not a.get("greyscale")} for a in alts]
        if grey and status == "adapted":
            entry["notes"].append("only a black-plate press copy of the real cover survives; it confirms the "
                                  "printed month line but has no colour, so a neighbouring colour cover was used")
        before = c.render()
        img = before
        if status == "adapted":
            target = f"{word} {e['year']}"
            ml = c.line() if s.get("printed") else None
            if not s.get("printed"):
                entry["notes"].append("the borrowed design prints no month, so nothing was re-set")
            elif ml is None:
                entry["notes"].append("month line not found on the source; used without re-setting the month")
                entry["confidence"] = "low"
            elif target == s["printed"]["text"]:
                pass
            else:
                anchor = (ml.extra.get("anchor") if ml.mode == "raster" else anchors.get(s["design"], "center"))
                img, info = c.adapt(word, e["year"], anchor)
                entry["edit"] = {"field": "printed month and year", "from": s["printed"]["text"], "to": target,
                                 "spelling_from": spelling_from, **info}
                if not spelled and not f["spelling"]:
                    print(f"  ! {e['id']}: month spelling on its title line not recognised; used {word}"
                          " (add the spelling to config.MONTH_VARIANTS / MONTH_ANU6, or to"
                          " spelling_overrides in sources.json)", file=sys.stderr)
                if info.get("collateral_px", 0) > 50:
                    entry["notes"].append(f"removal touched {info['collateral_px']} px outside the old glyphs")
                if qa:
                    zb = _zoom_box(c, ml)
                    side_by_side(e["id"], before, img, zb, QA_DIR / "adapted" / f"{e['id']}.jpg")
            if entry["source_cycle"] != entry["edition_cycle"]:
                rule = adapt_rule(e, s, sources)
                entry["rule"] = rule
                if rule == "attested-design":
                    ids = ", ".join(attested_designs(edition_cycle(e), sources)[s["design"]])
                    entry["notes"].append(
                        f"no colour cover survives from design cycle {entry['edition_cycle']} (Nov "
                        f"{entry['edition_cycle']} to Oct {entry['edition_cycle'] + 1}), but {ids} shows the "
                        f"'{s['design']}' design in it; the colour cover of that design comes from cycle "
                        f"{entry['source_cycle']}")
                else:
                    entry["notes"].append(
                        f"no cover survives from design cycle {entry['edition_cycle']} (Nov {entry['edition_cycle']}"
                        f" to Oct {entry['edition_cycle'] + 1}); the latest design before it is used (cycle "
                        f"{entry['source_cycle']})")
                forced = cycle_sources.get(str(entry["edition_cycle"]))
                if forced and forced.get("note"):
                    entry["notes"].append(forced["note"])
                both = bracketed(e, s, sources)
                if both:
                    entry["notes"].append(f"the '{s['design']}' design is attested in cycle {both[0]} and in cycle"
                                          f" {both[1]}, before and after this one")
        _save(img, SITE / "public" / e["cover"], THUMB_WIDTH, THUMB_QUALITY)
        override = data.get("edition_overrides", {}).get(e["id"])
        if override:
            entry["confidence"] = override.get("confidence", entry["confidence"])
            if override.get("note"):
                entry["notes"].append(override["note"])
        if status == "adapted" and s.get("ym") and s["ym"][0] != e["year"]:
            entry["notes"].append(f"other printed details (price, volume) are as on the {s['ym'][0]} source")
        if s.get("notes") and status != "page1":
            entry["source"]["notes"] = s["notes"]
        entries.append(entry)
        edit = entry["edit"]
        print(f"{e['id']:<28} {status:<8} {entry['confidence']:<6} {s['id']:<24}"
              f" {edit['from'] + ' -> ' + edit['to'] if edit else ''}")

    genuine = []
    for e in editions:
        ym = (e["year"], e["month"])
        for s in sources.values():
            if s.get("ym") == ym and s.get("source_type") != "edition-page1":
                if e["type"] != "monthly":
                    continue
                genuine.append({"edition": e["id"], "file": s["file"], "page": s.get("page", 1) if s["kind"] == "pdf" else None,
                                "type": s["source_type"], "colour": not s.get("greyscale"),
                                "in_edition_pdf": facts[e["id"]]["chroma"] >= PAGE1_COVER_SATURATION})
    cycles_with = collections.defaultdict(list)
    for s in sources.values():
        if s.get("cycle") is not None:
            cycles_with[s["cycle"]].append(s)
    gaps = []
    for cyc in sorted({edition_cycle(e) for e in editions if e["month"]}):
        usable = [s for s in cycles_with.get(cyc, []) if not s.get("special_only") and not s.get("greyscale")]
        if not usable:
            eds = [e["id"] for e in editions if edition_cycle(e) == cyc]
            borrowed = sorted({plan[x][1]["id"] for x in eds if plan[x][0] == "adapted"})
            gaps.append({"cycle": cyc, "span": f"Nov {cyc} to Oct {cyc + 1}", "editions": eds,
                         "only_special_or_greyscale": sorted(s["id"] for s in cycles_with.get(cyc, [])),
                         "borrowed_from": borrowed,
                         "why": (cycle_sources.get(str(cyc)) or {}).get("note") or (
                             "design attested in this cycle by " + "; ".join(
                                 f"{d}: {', '.join(i)}" for d, i in attested_designs(cyc, sources).items())
                             if attested_designs(cyc, sources) else "latest design before this cycle")})
    manifest = {
        "_about": ("Provenance of the edition cover thumbnails (public/covers). Internal record: never shown on the "
                   "site. status: page1 = the edition PDF's own first page is its cover; original = a separate "
                   "genuine cover of that month; adapted = no cover of its own survives, so the most likely cover "
                   "was borrowed and its printed month and year re-set: same design cycle (nearest month); else "
                   "the design a genuine press copy or special of that cycle shows; else the latest design from "
                   "before the cycle, never a later one (rule: same-cycle / attested-design / earlier-design). "
                   "Paths are relative to the handoff package root. Rebuild with scripts/covers/build.py."),
        "counts": dict(collections.Counter(m["status"] for m in entries)),
        "anchors": anchors,
        "editions": entries,
        "genuine_same_month_covers": genuine,
        "cycles_without_a_regular_cover": gaps,
        "references": references,
    }
    MANIFEST_JSON.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if qa:
        contact_sheet(entries, QA_DIR / "all_covers.jpg")
        edge_check([SITE / "public" / m["thumbnail"] for m in entries], QA_DIR / "edges.txt")
    return manifest


def edge_check(paths: list[Path], report: Path) -> list[str]:
    """Flag images whose outermost row or column is a light seam (lighter than 3 px in)."""
    flagged = []
    for path in paths:
        seams = edge_seams(Image.open(path))
        if seams:
            flagged.append(f"{path.relative_to(SITE).as_posix()} " + " ".join(f"{k}:+{v}" for k, v in seams.items()))
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("".join(f"{line}\n" for line in flagged) or "no light seams\n", encoding="utf-8")
    print(f"edge check: {len(flagged)} of {len(paths)} images with an edge seam" + (" (see " + report.name + ")" if flagged else ""))
    for line in flagged:
        print("  ! seam:", line, file=sys.stderr)
    return flagged


def _zoom_box(c: Cover, ml: MonthLine) -> tuple[float, float, float, float]:
    """Month area as fractions of the cover, padded."""
    x0, y0, x1, y1 = ml.ink
    if c.front:
        r = c.front.clip
        fx0, fy0 = (x0 - r.x0) / r.width, (y0 - r.y0) / r.height
        fx1, fy1 = (x1 - r.x0) / r.width, (y1 - r.y0) / r.height
    else:
        box = c._trim_box()
        w, h = box[2] - box[0], box[3] - box[1]
        fx0, fy0 = (x0 - box[0]) / w, (y0 - box[1]) / h
        fx1, fy1 = (x1 - box[0]) / w, (y1 - box[1]) / h
    pw = max(0.12, (fx1 - fx0) * 0.6)
    ph = max(0.035, (fy1 - fy0) * 1.2)
    return max(0, fx0 - pw), max(0, fy0 - ph), min(1, fx1 + pw), min(1, fy1 + ph)


def build_slideshow() -> None:
    editions = load_editions()
    facts = edition_facts(editions)
    sources, _refs = load_sources(editions, facts)
    pool = FontPool()
    for name, sid in SLIDESHOW.items():
        s = sources[sid]
        c = Cover(s, pool, SLIDE_WIDTH)
        img = c.render()
        _save(img, SLIDESHOW_DIR / name, min(SLIDE_WIDTH, img.width), SLIDE_QUALITY)
        print(f"slideshow {name:<16} <- {s['file']} {img.size} shaved {c.shave or 'nothing'}")
    edge_check([SLIDESHOW_DIR / name for name in SLIDESHOW], QA_DIR / "edges-slideshow.txt")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated edition ids")
    ap.add_argument("--no-qa", action="store_true")
    ap.add_argument("--slideshow", action="store_true", help="also rebuild the homepage carousel images")
    args = ap.parse_args()
    only = set(args.only.split(",")) if args.only else None
    m = build(only, qa=not args.no_qa)
    print("counts:", m["counts"])
    if args.slideshow:
        build_slideshow()


if __name__ == "__main__":
    main()
