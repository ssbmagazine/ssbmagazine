"""Re-date a cover: swap the printed month line for another month and year.

PDF covers: the old line is removed in a scratch copy of the page (live text
by a thin-band redaction, outlined glyphs by removing the vector paths that
touch the line), the new line is typeset in the same embedded Anu font, size
and colour, and only the pixels of the old and new glyphs are taken from that
render. Everything else comes from an untouched render of the source.

Raster covers (scans, photos): the old glyphs are masked from their fitted
template, the background is rebuilt by inpainting, and the new text is drawn
from the same font fit, softened and grained to sit in the scan.

Source files are opened read-only and never saved.
"""

from __future__ import annotations

import cv2
import numpy as np
import pymupdf
from PIL import Image

from analyse import MonthLine, PdfFront, raster_text_darkness
from config import MONTH_ANU6
from fonts import FontPool


def _render_page(page: pymupdf.Page, clip: pymupdf.Rect, zoom: float) -> np.ndarray:
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).astype(np.float32)


def _scratch_page(front: PdfFront) -> tuple[pymupdf.Document, pymupdf.Page]:
    tmp = pymupdf.open()
    tmp.insert_pdf(front.doc, from_page=front.page.number, to_page=front.page.number)
    return tmp, tmp[0]


def line_raw(month_te: str, year: int, sep: str) -> str:
    return f"{MONTH_ANU6[month_te]}{sep}{year}"


def ink_extent(pool: FontPool, family: str, raw: str, size: float) -> tuple[float, float, float, float]:
    """Ink box of a typeset string relative to its origin (pt): x0, x1, top, bottom."""
    zoom = 8.0
    cov, ox, base = pool.ink(family, raw, size, zoom)
    ys, xs = np.nonzero(cov > 0.1)
    return ((xs.min() - ox) / zoom, (xs.max() + 1 - ox) / zoom, (ys.min() - base) / zoom, (ys.max() + 1 - base) / zoom)


def place(pool: FontPool, ml: MonthLine, new_raw: str, anchor: str) -> tuple[float, float]:
    """Origin for the new line so its ink lines up with the old one (left, centre or right)."""
    ox0, ox1, _t, _b = ink_extent(pool, ml.family, ml.raw.replace(" ", ml.sep), ml.size)
    nx0, nx1, _t, _b = ink_extent(pool, ml.family, new_raw, ml.size)
    old_x0 = ml.ink[0]
    old_x1 = ml.ink[2]
    if anchor == "left":
        x = old_x0 - nx0
    elif anchor == "right":
        x = old_x1 - nx1
    else:
        x = (old_x0 + old_x1) / 2 - (nx0 + nx1) / 2
    return x, ml.origin[1]


def pdf_adapt(front: PdfFront, ml: MonthLine, new_raw: str, anchor: str, pool: FontPool,
              width_px: int) -> tuple[Image.Image, dict]:
    zoom = width_px / front.clip.width
    base = _render_page(front.page, front.clip, zoom)

    # 1. Old line removed.
    tmp, page = _scratch_page(front)
    x0, y0, x1, y1 = ml.ink
    if ml.mode == "live":
        band = pymupdf.Rect(x0 - 1, ml.origin[1] - 0.55 * ml.size, x1 + 1, ml.origin[1] - 0.15 * ml.size)
        page.add_redact_annot(band, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    else:
        page.add_redact_annot(pymupdf.Rect(x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5), fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)
    cleared = _render_page(page, front.clip, zoom)

    # 2. New line typeset on the cleared page.
    origin = place(pool, ml, new_raw, anchor)
    pool.typeset(page, new_raw, origin, ml.size, ml.family, ml.color)
    edited = _render_page(page, front.clip, zoom)
    tmp.close()

    # 3. Take only glyph pixels from the edited render.
    h, w = base.shape[:2]
    old_mask = _glyph_mask(pool, ml.family, ml.raw.replace(" ", ml.sep), ml.size, ml.origin, front.clip, zoom, (h, w))
    new_mask = _glyph_mask(pool, ml.family, new_raw, ml.size, origin, front.clip, zoom, (h, w))
    removed = (np.abs(base - cleared).max(axis=2) > 6).astype(np.uint8)
    pad = max(2, int(round(zoom * 1.2)))
    kernel = np.ones((2 * pad + 1, 2 * pad + 1), np.uint8)
    old_zone = cv2.dilate(old_mask, kernel)
    collateral = int((removed & (1 - old_zone)).sum())
    take = cv2.dilate((removed & old_zone) | new_mask, np.ones((3, 3), np.uint8)).astype(bool)
    out = base.copy()
    out[take] = edited[take]
    info = {
        "method": "pdf-retypeset",
        "removed": ml.mode,
        "font": ml.family,
        "size_pt": round(ml.size, 2),
        "color": "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in ml.color),
        "old_origin_pt": [round(v, 2) for v in ml.origin],
        "new_origin_pt": [round(v, 2) for v in origin],
        "anchor": anchor,
        "collateral_px": collateral,
    }
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), info


def _glyph_mask(pool: FontPool, family: str, raw: str, size: float, origin: tuple[float, float],
                clip: pymupdf.Rect, zoom: float, shape: tuple[int, int]) -> np.ndarray:
    """Coverage mask of a typeset string, in the pixel grid of the clip render."""
    doc = pymupdf.open()
    page = doc.new_page(width=clip.x1 + 50, height=clip.y1 + 50)
    pool.typeset(page, raw, origin, size, family, (0, 0, 0))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, colorspace=pymupdf.csGRAY)
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w)
    doc.close()
    mask = (arr < 250).astype(np.uint8)
    out = np.zeros(shape, np.uint8)
    hh, ww = min(shape[0], mask.shape[0]), min(shape[1], mask.shape[1])
    out[:hh, :ww] = mask[:hh, :ww]
    return out


# --------------------------------------------------------------------- raster


def _text_coverage(pool: FontPool, family: str, raw: str, size: float, sx: float,
                   origin: tuple[float, float], shape: tuple[int, int], ss: int = 4) -> np.ndarray:
    """Anti-aliased coverage (0..1) of text in image pixel space, with horizontal scale sx."""
    cov, ox, base = pool.ink(family, raw, size, float(ss))
    # Scale: font units at zoom ss -> image pixels at 1 px per pt, then stretch x by sx.
    hh, ww = cov.shape
    cov = cv2.resize(cov, (max(1, int(round(ww * sx / ss))), max(1, int(round(hh / ss)))), interpolation=cv2.INTER_AREA)
    ox_px = ox * sx / ss
    base_px = base / ss
    out = np.zeros(shape, np.float32)
    x = int(round(origin[0] - ox_px))
    y = int(round(origin[1] - base_px))
    h, w = cov.shape
    ys0, xs0 = max(0, -y), max(0, -x)
    ys1, xs1 = min(h, shape[0] - y), min(w, shape[1] - x)
    out[y + ys0:y + ys1, x + xs0:x + xs1] = cov[ys0:ys1, xs0:xs1]
    return out


def _digit_runs(pool: FontPool, text: str, families: tuple[str, ...], size: float) -> list[tuple[str, str, float]]:
    """(family, char, size) per character: first family that has the glyph, sized to match digit height."""
    def zero_height(fam: str) -> float:
        _x0, _x1, top, bottom = ink_extent(pool, fam, "0", 40.0)
        return bottom - top

    out = []
    for ch in text:
        for fam in families:
            try:
                pool.runs(fam, ch)
            except KeyError:
                continue
            scale = 1.0 if fam == families[0] else zero_height(families[0]) / zero_height(fam)
            out.append((fam, ch, size * scale))
            break
        else:
            raise KeyError(f"no font has {ch!r}")
    return out


def _coverage_runs(pool: FontPool, runs: list[tuple[str, str, float]], sx: float, origin: tuple[float, float],
                   shape: tuple[int, int]) -> np.ndarray:
    cov = np.zeros(shape, np.float32)
    x, y = origin
    for fam, text, size in runs:
        cov = np.maximum(cov, _text_coverage(pool, fam, text, size, sx, (x, y), shape))
        x += pool.width(fam, text, size) * sx
    return cov


def _bbox(cov: np.ndarray, thr: float = 0.25) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(cov > thr)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def raster_adapt(img: Image.Image, ml: MonthLine, new_word_raw: str, new_year: str, pool: FontPool,
                 digit_fallback: tuple[str, ...] = ("Kranthi",), blur: float | None = None,
                 gain: float = 1.4) -> tuple[Image.Image, dict]:
    """Swap the month word (and the year if it differs) on a scan."""
    a = np.asarray(img).astype(np.float32)
    h, w = a.shape[:2]
    box = ml.extra["box_px"]
    wf, yf = ml.extra["word"], ml.extra["year"]
    old_word = _text_coverage(pool, wf["family"], wf["raw"], wf["size"], wf["sx"], wf["origin"], (h, w))
    old_year = _text_coverage(pool, yf["family"], yf["raw"], yf["size"], yf["sx"], yf["origin"], (h, w))
    dark_box, _bg = raster_text_darkness(img, box)
    dark = np.zeros((h, w), np.float32)
    dark[box[1]:box[3], box[0]:box[2]] = dark_box

    # Old glyphs out: real ink near the fitted templates, grown over the scan blur.
    near = cv2.dilate(((old_word + old_year) > 0.05).astype(np.uint8), np.ones((9, 9), np.uint8))
    mask = cv2.dilate(((dark > 0.15) & (near > 0)).astype(np.uint8), np.ones((5, 5), np.uint8))
    clean = cv2.inpaint(np.clip(a, 0, 255).astype(np.uint8), mask, 9, cv2.INPAINT_TELEA).astype(np.float32)
    clean = _match_grain(clean, a, mask)

    # Softness of the printed text, so new glyphs blur like the old ones.
    # Measured on the year, whose digit font matches the print closely.
    oyb = _bbox(old_year)
    sl = np.s_[oyb[1] - 3:oyb[3] + 3, oyb[0] - 3:oyb[2] + 3]
    if blur is None:
        blur = min((0.3, 0.5, 0.7, 0.9),
                   key=lambda s: float(np.abs(_soften(old_year, s, gain)[sl] - dark[sl]).mean()))
    # Stroke weight: printed ink spreads, so thicken the font outlines to the same ink mass.
    weight = 0
    for k in (0, 1, 2):
        probe = _soften(_thicken(old_year, k), blur, gain)
        if (probe[sl] > 0.5).sum() >= 0.95 * (dark[sl] > 0.5).sum():
            weight = k
            break
        weight = k

    # New word, its ink starting where the old word's did.
    ow = _bbox(old_word)
    word_cov = _text_coverage(pool, wf["family"], new_word_raw, wf["size"], wf["sx"], wf["origin"], (h, w))
    nw = _bbox(word_cov)
    dx_word = ow[0] - nw[0]
    gap = _bbox(old_year)[0] - ow[2]
    oy = _bbox(old_year)
    year_same = new_year == yf["raw"]
    if year_same:
        year_w = oy[2] - oy[0]
    else:
        runs = _digit_runs(pool, new_year, (yf["family"], *digit_fallback), yf["size"])
        year_probe = _coverage_runs(pool, runs, yf["sx"], yf["origin"], (h, w))
        py = _bbox(year_probe)
        year_w = py[2] - py[0]
    line_x1 = nw[2] + dx_word + gap + year_w
    limit = max(oy[2], int(w * 0.96))
    shift = min(0, limit - line_x1)
    dx_word += shift
    word_cov = _shift(word_cov, dx_word)
    year_x0 = nw[2] + dx_word + gap
    if year_same:
        # Keep the printed year: move its own pixels.
        alpha = np.clip((dark - 0.12) / 0.6, 0, 1)
        alpha *= cv2.dilate((old_year > 0.05).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
        year_cov = _shift(alpha, year_x0 - oy[0])
        year_cov = np.clip(year_cov, 0, 1)
    else:
        year_cov = _shift(_soften(_thicken(year_probe, weight), blur, gain), year_x0 - py[0])
    word_cov = _soften(_thicken(word_cov, weight), blur, gain)
    col = np.array(ml.color, np.float32) * 255
    out = clean
    for cov in (word_cov, year_cov):
        out = out * (1 - cov[..., None]) + col * cov[..., None]
    info = {
        "method": "raster-inpaint-redraw",
        "word_font": wf["family"],
        "year_font": "kept from scan" if year_same else yf["family"],
        "size_px": round(wf["size"], 2),
        "scale_x": round(wf["sx"], 3),
        "blur_px": blur,
        "thicken_px": weight,
        "color": "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in ml.color),
        "box_px": box,
        "shifted_px": int(shift),
    }
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), info


def _thicken(cov: np.ndarray, k: int) -> np.ndarray:
    """Grow strokes by k px (grey dilation), for ink that spread on press."""
    return cov if k == 0 else cv2.dilate(cov, np.ones((k + 1, k + 1), np.uint8))


def _soften(cov: np.ndarray, blur: float, gain: float) -> np.ndarray:
    """Blur like the scan, then let solid ink saturate as printed ink does."""
    return np.clip(cv2.GaussianBlur(cov, (0, 0), blur) * gain, 0, 1)


def _shift(arr: np.ndarray, dx: float) -> np.ndarray:
    m = np.float32([[1, 0, dx], [0, 1, 0]])
    return cv2.warpAffine(arr, m, (arr.shape[1], arr.shape[0]), flags=cv2.INTER_LINEAR, borderValue=0)


def _match_grain(clean: np.ndarray, orig: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Add back scan grain inside the inpainted area so it does not look airbrushed."""
    ring = cv2.dilate(mask, np.ones((15, 15), np.uint8)) & (1 - cv2.dilate(mask, np.ones((5, 5), np.uint8)))
    if ring.sum() < 50:
        return clean
    hi = orig - cv2.GaussianBlur(orig, (0, 0), 2.0)
    sd = hi[ring.astype(bool)].std(axis=0)
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 1, clean.shape).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), 0.7)
    noise /= max(noise.std(), 1e-6)
    m = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 1.5)[..., None]
    return clean + noise * sd * m
