"""Open a cover source, find its front cover and the printed month line.

PDF sources give either live text (decoded with anu_decoder) or outlined
glyphs. In both cases the month line is located by template-matching the
printed month, set in the Anu font itself, against the text layer of the page
(images removed), which also yields the exact font size and baseline.
Raster sources (scans, photos) are matched the same way against a text mask.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageOps

from config import (BLEED_TB, MONTH_ANU6, MONTH_VARIANTS, SEARCH, SHEET_FRONT_TRIM, SHEET_SIZE,
                    pkg)
from fonts import FontPool

Image.MAX_IMAGE_PIXELS = None

_decoder = None


def decoder():
    """anu_decoder from the search repo (needs its local u2a7mappings.json)."""
    global _decoder
    if _decoder is None:
        sys.path.insert(0, str(SEARCH))
        from anu_decoder import AnuToUnicodeDecoder  # noqa: E402

        _decoder = AnuToUnicodeDecoder()
    return _decoder


MONTH_RE = re.compile("(" + "|".join(sorted(MONTH_VARIANTS, key=len, reverse=True)) + r")\s*((?:19|20)\d\d)")


def decode_best(raw: str) -> tuple[str, str]:
    """Decode with anu6 and anu7 and keep the one that reads as a month line."""
    dec = decoder()
    best = ("", "anu6")
    for layout in ("anu6", "anu7"):
        text = re.sub(r"\s+", " ", dec.decode(raw, layout)).strip()
        if MONTH_RE.search(text.replace(" ", "")) or MONTH_RE.search(text):
            return text, layout
        if not best[0]:
            best = (text, layout)
    return best


# ---------------------------------------------------------------- front covers


def artwork_clip(page: pymupdf.Page) -> pymupdf.Rect:
    """Largest placed image, minus print bleed (8.5 pt top/bottom, 11.5 pt outer edge)."""
    infos = page.get_image_info()
    big = max(infos, key=lambda i: (pymupdf.Rect(i["bbox"]) & page.rect).get_area())
    r = pymupdf.Rect(big["bbox"])
    if abs(r.height - 697.5) < 2.5:
        r.y0 += BLEED_TB
        r.y1 -= BLEED_TB
    if abs(r.width - 521.7) < 2.5:
        r.x1 -= 11.5
    return r & page.rect


@dataclass
class PdfFront:
    doc: pymupdf.Document
    page: pymupdf.Page
    clip: pymupdf.Rect

    def render(self, width_px: int) -> Image.Image:
        zoom = width_px / self.clip.width
        pix = self.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=self.clip, alpha=False,
                                   colorspace=pymupdf.csRGB)
        return Image.frombytes("RGB", (pix.w, pix.h), pix.samples)


def open_pdf_front(path: str, page_no: int, region: str) -> PdfFront:
    doc = pymupdf.open(pkg(path))
    page = doc[page_no - 1]
    if region == "sheet-front":
        if (round(page.rect.width), round(page.rect.height)) != SHEET_SIZE:
            raise ValueError(f"{path}: not a 1080x1440 sheet")
        clip = pymupdf.Rect(*SHEET_FRONT_TRIM)
    elif region == "artwork":
        clip = artwork_clip(page)
    elif region == "page":
        clip = page.rect
    else:
        raise ValueError(region)
    return PdfFront(doc, page, clip)


def open_image(path: str) -> Image.Image:
    """Photo or scan, upright, untrimmed (raster month boxes are in these pixels)."""
    img = Image.open(pkg(path))
    return ImageOps.exif_transpose(img).convert("RGB")


def trim_box(img: Image.Image, inset: float = 0.004) -> tuple[int, int, int, int]:
    """Box inside scanner-bed margins (near-white or near-black uniform strips), less a hair of edge."""
    lum = np.asarray(img).astype(np.int16).mean(2)

    def edge(lines: np.ndarray) -> int:
        n = 0
        for row in lines:
            if (row.mean() > 232 and row.std() < 14) or (row.mean() < 18 and row.std() < 10):
                n += 1
            else:
                break
        return n

    top, bottom = edge(lum), edge(lum[::-1])
    left, right = edge(lum.T), edge(lum.T[::-1])
    h, w = lum.shape
    dx, dy = int(w * inset), int(h * inset)
    return (left + dx, top + dy, w - right - dx, h - bottom - dy)


def trim_scan(img: Image.Image) -> Image.Image:
    return img.crop(trim_box(img))


SIDES = ("top", "bottom", "left", "right")


def _edge_views(img: Image.Image) -> dict[str, np.ndarray]:
    """Rows of the image as seen from each side, outermost first (RGB, float)."""
    a = np.asarray(img.convert("RGB")).astype(np.float32)
    t = a.transpose(1, 0, 2)
    return {"top": a, "bottom": a[::-1], "left": t, "right": t[::-1]}


def _row_diff(a: np.ndarray, b: np.ndarray) -> float:
    """Mean per-pixel colour difference of two rows."""
    return float(np.abs(a - b).mean())


def seam_shave(img: Image.Image, max_px: int | None = None) -> dict[str, int]:
    """Pixels to shave per side where the outermost rows are a stray seam.

    A crop box that ends a hair outside the artwork (fractional coordinates,
    the neighbouring page on a printer sheet, or artwork whose own last row is
    white) leaves a 1-3 px line on the edge. The outermost row is seam when it
    differs from the artwork a few pixels in far more than the artwork differs
    from itself over the same distance further in; the half-blended rows next
    to it then go too. A design that merely changes towards its edge (a
    gradient or a vignette) changes as much inside, so it is kept.
    """
    views = _edge_views(img)
    h, w = views["top"].shape[:2]
    if max_px is None:
        max_px = max(4, round(w / 200))
    ref_at = max_px + 2
    out = {}
    for side in SIDES:
        rows = views[side]
        ref = rows[ref_at]
        level = rows[: max_px + 2].mean(axis=(1, 2))  # mean brightness per row
        n = 0
        while n < max_px:
            step = _row_diff(rows[n], ref)
            inside = _row_diff(ref, rows[ref_at + (ref_at - n)])
            if step > max(12.0, 2.5 * inside):
                n += 1
            elif n and abs(level[n] - level[n + 1]) > max(6.0, 3 * abs(level[n + 1] - level[n + 2])):
                n += 1  # the half-blended row between a seam and the artwork
            else:
                break
        if n:
            out[side] = n
    return out


def apply_shave(img: Image.Image, shave: dict[str, int]) -> Image.Image:
    if not shave:
        return img
    return img.crop((shave.get("left", 0), shave.get("top", 0),
                     img.width - shave.get("right", 0), img.height - shave.get("bottom", 0)))


def edge_seams(img: Image.Image, depth: int = 3) -> dict[str, float]:
    """QA: sides whose outer row differs from the row `depth` px in far more than the artwork varies inside."""
    views = _edge_views(img)
    out = {}
    for side in SIDES:
        rows = views[side]
        step = _row_diff(rows[0], rows[depth])
        inside = _row_diff(rows[depth], rows[2 * depth])
        if step > max(15.0, 2.5 * inside):
            out[side] = round(step, 1)
    return out


# ------------------------------------------------------------------ month line


@dataclass
class MonthLine:
    mode: str  # live | outline | raster
    family: str
    size: float  # pt for PDFs, px-equivalent for raster (font size at scan scale)
    origin: tuple[float, float]  # baseline start, page coords (pt) or image px
    advance: float  # width of the printed line as typeset
    ink: tuple[float, float, float, float]  # ink bbox of the printed line
    color: tuple[float, float, float]  # 0..1 RGB
    sx: float = 1.0  # horizontal scale (raster fits only)
    score: float = 0.0  # template correlation
    raw: str = ""
    decoded: str = ""
    sep: str = " "
    extra: dict = field(default_factory=dict)


def printed_raw(printed: dict) -> tuple[str, str]:
    """anu6 glyph string for a printed month (spelling as read) and its month word."""
    word, year = printed["text"].split()
    return f"{MONTH_ANU6[word]} {year}", word


def live_lines(page: pymupdf.Page, clip: pymupdf.Rect) -> list[dict]:
    """Group live text spans in the clip into lines and decode them."""
    lines: dict[tuple, list] = {}
    for block in page.get_text("rawdict", clip=clip)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                text = "".join(c["c"] for c in span["chars"])
                if not text.strip():
                    continue
                key = (round(span["origin"][1], 0), round(span["size"], 1))
                lines.setdefault(key, []).append(span)
    out = []
    for (_y, size), spans in lines.items():
        raw = "".join("".join(c["c"] for c in s["chars"]) for s in spans)
        decoded, layout = decode_best(raw)
        bbox = pymupdf.Rect(spans[0]["bbox"])
        for s in spans[1:]:
            bbox |= pymupdf.Rect(s["bbox"])
        out.append({"spans": spans, "raw": raw, "decoded": decoded, "layout": layout, "size": size,
                    "bbox": bbox, "origin": spans[0]["origin"], "color": spans[0]["color"],
                    "font": spans[0]["font"]})
    return out


def text_layer(front: PdfFront, zoom: float) -> np.ndarray:
    """Darkness (0..1) of everything except images, inside the clip."""
    tmp = pymupdf.open()
    tmp.insert_pdf(front.doc, from_page=front.page.number, to_page=front.page.number)
    page = tmp[0]
    page.add_redact_annot(page.rect, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                          text=pymupdf.PDF_REDACT_TEXT_NONE)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=front.clip, alpha=False,
                          colorspace=pymupdf.csRGB)
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).astype(np.float32)
    tmp.close()
    # Darkness relative to white, using the darkest channel so coloured text counts.
    return 1.0 - arr.min(axis=2) / 255.0, arr


def match_text(target: np.ndarray, pool: FontPool, family: str, raw: str, zoom: float,
               sizes: np.ndarray, sxs=(1.0,)) -> dict:
    """Best placement of `raw` (set in `family`) in the darkness map `target`."""
    best = {"score": -1.0}
    tgt = target.astype(np.float32)
    for size in sizes:
        cov, ox, base = pool.ink(family, raw, float(size), zoom)
        ys, xs = np.nonzero(cov > 0.05)
        if len(xs) == 0:
            continue
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        tmpl = cov[y0:y1, x0:x1]
        for sx in sxs:
            t = tmpl if sx == 1.0 else cv2.resize(tmpl, (max(1, int(round(tmpl.shape[1] * sx))), tmpl.shape[0]),
                                                  interpolation=cv2.INTER_AREA)
            if t.shape[0] >= tgt.shape[0] or t.shape[1] >= tgt.shape[1]:
                continue
            res = cv2.matchTemplate(tgt, t, cv2.TM_CCOEFF_NORMED)
            _mn, score, _ml, loc = cv2.minMaxLoc(res)
            if score > best["score"]:
                best = {"score": float(score), "size": float(size), "sx": float(sx), "loc": loc,
                        "tmpl_off": (float(x0 - ox) * sx, float(y0 - base)), "tw": t.shape[1], "th": t.shape[0]}
    return best


def find_month_line(front: PdfFront, src: dict, pool: FontPool) -> MonthLine | None:
    printed = src.get("printed")
    if not printed or not printed.get("month"):
        return None
    raw, _word = printed_raw(printed)
    clip = front.clip
    lines = live_lines(front.page, clip)
    live = None
    for ln in lines:
        m = MONTH_RE.search(ln["decoded"].replace(" ", "")) or MONTH_RE.search(ln["decoded"])
        if m and int(m.group(2)) == printed["year"]:
            live = ln
            break
    zoom = 4.0
    dark, rgb = text_layer(front, zoom)
    family = "Kranthi"
    if live is not None:
        fam = live["font"].split("+")[-1]
        family = fam if fam in ("Kranthi", "Priyaanka", "PriyaankaBold") else "Kranthi"
        sizes = np.array([live["size"]])
        # Search only near the live line.
        r = (live["bbox"] + (-20, -10, 20, 10)) & clip
    else:
        sizes = np.arange(14.0, 40.01, 0.5)
        r = clip
    x0 = int((r.x0 - clip.x0) * zoom)
    y0 = int((r.y0 - clip.y0) * zoom)
    x1 = int((r.x1 - clip.x0) * zoom)
    y1 = int((r.y1 - clip.y0) * zoom)
    sub = dark[y0:y1, x0:x1]
    fit = match_text(sub, pool, family, raw, zoom, sizes)
    if live is None and fit["score"] > 0:
        # Refine around the best size.
        fine = np.arange(fit["size"] - 0.5, fit["size"] + 0.51, 0.1)
        fit = match_text(sub, pool, family, raw, zoom, fine)
    if fit["score"] < 0.5:
        return None
    lx, ly = fit["loc"]
    ox_px = x0 + lx - fit["tmpl_off"][0]
    base_px = y0 + ly - fit["tmpl_off"][1]
    origin = (clip.x0 + ox_px / zoom, clip.y0 + base_px / zoom)
    ink = (clip.x0 + (x0 + lx) / zoom, clip.y0 + (y0 + ly) / zoom,
           clip.x0 + (x0 + lx + fit["tw"]) / zoom, clip.y0 + (y0 + ly + fit["th"]) / zoom)
    if live is not None:
        color = tuple(c / 255 for c in pymupdf.sRGB_to_rgb(live["color"]))
        origin = tuple(live["origin"])
        mode = "live"
    else:
        # Colour of the outlined glyphs: darkest pixels inside the matched box.
        iy0, iy1 = y0 + ly, y0 + ly + fit["th"]
        ix0, ix1 = x0 + lx, x0 + lx + fit["tw"]
        box_dark = dark[iy0:iy1, ix0:ix1]
        px = rgb[iy0:iy1, ix0:ix1][box_dark >= 0.8 * box_dark.max()]
        color = tuple(float(v) / 255 for v in np.median(px, axis=0))
        mode = "outline"
    advance = pool.width(family, raw, fit["size"])
    sep = " "
    if live is not None:
        m = re.search(r"(\s+)\d{4}\s*$", live["raw"])
        sep = m.group(1) if m else " "
    return MonthLine(mode=mode, family=family, size=fit["size"], origin=origin, advance=advance, ink=ink,
                     color=color, score=fit["score"], raw=raw, sep=sep,
                     decoded=live["decoded"] if live else printed["text"],
                     extra={"live_raw": live["raw"]} if live else {})


def raster_text_darkness(img: Image.Image, box: tuple[int, int, int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Darkness of text against a smoothly varying background inside box."""
    x0, y0, x1, y1 = box
    m = 40
    a = np.asarray(img).astype(np.float32)
    ex0, ey0 = max(0, x0 - m), max(0, y0 - m)
    ex1, ey1 = min(a.shape[1], x1 + m), min(a.shape[0], y1 + m)
    lum = a[ey0:ey1, ex0:ex1].mean(2)
    # Background: closing removes the darker text strokes, then smooth.
    bg = cv2.morphologyEx(lum, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    bg = cv2.GaussianBlur(bg, (0, 0), 3)
    d = np.clip(bg - lum, 0, None)[y0 - ey0:y1 - ey0, x0 - ex0:x1 - ex0]
    scale = max(np.percentile(d, 99.5), 1.0)
    return np.clip(d / scale, 0, 1), bg[y0 - ey0:y1 - ey0, x0 - ex0:x1 - ex0]


def _fit_one(dark: np.ndarray, pool: FontPool, family: str, raw: str, off: tuple[int, int]) -> dict:
    fit = match_text(dark, pool, family, raw, 1.0, np.arange(14, 72, 1.0), sxs=np.arange(0.8, 1.61, 0.05))
    fit = match_text(dark, pool, family, raw, 1.0, np.arange(fit["size"] - 1, fit["size"] + 1.01, 0.25),
                     sxs=np.arange(fit["sx"] - 0.06, fit["sx"] + 0.061, 0.02))
    lx, ly = fit["loc"]
    return {
        "family": family, "raw": raw, "size": fit["size"], "sx": fit["sx"], "score": fit["score"],
        "origin": (off[0] + lx - fit["tmpl_off"][0], off[1] + ly - fit["tmpl_off"][1]),
        "ink": (off[0] + lx, off[1] + ly, off[0] + lx + fit["tw"], off[1] + ly + fit["th"]),
    }


def find_raster_line(img: Image.Image, src: dict, pool: FontPool) -> MonthLine | None:
    """Fit the printed month word and year on a scan (each in its own font)."""
    spec = src.get("month_line") or {}
    printed = src.get("printed")
    if spec.get("mode") != "raster" or not printed:
        return None
    word, year = printed["text"].split()
    box = tuple(spec["box_px"])
    dark, _bg = raster_text_darkness(img, box)
    # The year digits fit well and anchor the search; the word sits left of them.
    yfit = _fit_one(dark, pool, spec["digit_family"], year, box[:2])
    wx1 = int(yfit["ink"][0] - box[0]) - 2
    wfit = _fit_one(dark[:, :wx1], pool, spec["word_family"], MONTH_ANU6[word], box[:2])
    a = np.asarray(img).astype(np.float32)[box[1]:box[3], box[0]:box[2]]
    core = a[dark > 0.85]
    if len(core):
        lum = core.mean(axis=1)
        core = core[lum <= np.median(lum)]  # the solid middle of the strokes
    color = tuple(float(v) / 255 for v in np.median(core, axis=0)) if len(core) else (0.0, 0.0, 0.0)
    ink = (wfit["ink"][0], min(wfit["ink"][1], yfit["ink"][1]), yfit["ink"][2], max(wfit["ink"][3], yfit["ink"][3]))
    return MonthLine(mode="raster", family=spec["word_family"], size=wfit["size"], origin=wfit["origin"],
                     advance=yfit["ink"][2] - wfit["origin"][0], ink=ink, color=color, sx=wfit["sx"],
                     score=min(wfit["score"], yfit["score"]), raw=printed_raw(printed)[0], decoded=printed["text"],
                     extra={"box_px": list(box), "word": wfit, "year": yfit, "anchor": spec.get("anchor", "left")})
