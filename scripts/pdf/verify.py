"""Page-by-page checks of a web copy.

Two comparisons are made by process_batch.py, both with compare_page():

1. crop check: master page rendered with clip = crop window vs the cropped
   page. Must register exactly (no shift), same size, same text.
2. compression check: cropped page vs compressed page (same geometry, so
   renderer grid-fitting is identical and only compression shows up).

Both renders use the same low DPI. Measured:

- page size (the crop must survive compression),
- mean absolute RGB difference, separately for text areas and for
  everything else. Ghostscript stores glyph positions with different
  rounding, so at low DPI text antialiasing differs everywhere while the
  text looks identical; text areas therefore get a looser limit (the text
  layer itself is compared exactly, below),
- per-channel mean signed difference (colour shift),
- luminance drop and share of pixels that went much darker (blackened
  images, the failure that disabled the old in-place recompression),
- extracted text (the PDF text layer must keep exactly the same characters
  in the same order; whitespace is ignored because MuPDF infers spaces from
  glyph positions, which Ghostscript re-encodes).

Rendering uses ICC colour management, so CMYK masters look the way pdf.js
shows them (pdf.js approximates an ICC CMYK->sRGB conversion).
"""

from __future__ import annotations

import re

import numpy as np
import pymupdf

THRESHOLDS = {
    "dpi": 40,
    "size_tol_pt": 0.75,
    # Whole-page misregistration allowed (pixels at `dpi`).
    "max_shift_px": 1,
    # Mean absolute difference (0..255) of RGB values outside text areas.
    "mad_warn": 4.0,
    "mad_fail": 8.0,
    # Same inside text areas (observed up to ~14 for identical-looking text).
    "text_mad_fail": 25.0,
    # Mean signed difference of any one channel.
    "channel_shift_fail": 6.0,
    # Mean luminance drop.
    "lum_drop_fail": 6.0,
    # Share of pixels whose luminance fell by more than 60.
    "darkened_px_fail": 0.02,
}

_WS = re.compile(r"\s+")


def page_text(page: pymupdf.Page, clip: pymupdf.Rect | None = None) -> str:
    """Text-layer characters of the page (or clip), whitespace removed.

    `clip` is in displayed page space; MuPDF's text extraction works in
    unrotated space, so it is derotated first.
    """
    if clip is not None and page.rotation:
        clip = pymupdf.Rect(clip) * page.derotation_matrix
        clip.normalize()
    return _WS.sub("", page.get_text("text", clip=clip))


def _render(page: pymupdf.Page, dpi: float, clip: pymupdf.Rect | None = None) -> np.ndarray:
    s = dpi / 72.0
    if clip is None:
        mat = pymupdf.Matrix(s, s)
    else:
        # Shift by the clip origin's fractional pixel so the clip starts on a
        # whole pixel, exactly like a page whose CropBox is the clip.
        fx = clip.x0 * s - np.floor(clip.x0 * s)
        fy = clip.y0 * s - np.floor(clip.y0 * s)
        mat = pymupdf.Matrix(s, 0, 0, s, -fx, -fy)
    pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=False, clip=clip)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3).astype(np.int16)


def text_mask(page: pymupdf.Page, dpi: float, shape: tuple[int, ...]) -> np.ndarray:
    """Pixels covered by text spans (>= 4 pt) of the page, at `dpi`, grown by 1 px."""
    s = dpi / 72.0
    mask = np.zeros(shape[:2], dtype=bool)
    h, w = mask.shape
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["size"] < 4 or not span["text"].strip():
                    continue
                r = pymupdf.Rect(span["bbox"]) * page.rotation_matrix
                r.normalize()
                x0 = max(0, int(r.x0 * s) - 1)
                y0 = max(0, int(r.y0 * s) - 1)
                x1 = min(w, int(np.ceil(r.x1 * s)) + 1)
                y1 = min(h, int(np.ceil(r.y1 * s)) + 1)
                if x1 > x0 and y1 > y0:
                    mask[y0:y1, x0:x1] = True
    return mask


def best_shift(a: np.ndarray, b: np.ndarray, r: int = 2) -> list[int]:
    """Offset (dx, dy) in pixels, within +-r, that best aligns b onto a.

    A correctly placed crop gives [0, 0]; renderer differences (image
    grid-fitting, JPEG noise) do not move the whole page.
    """
    la = a.mean(axis=2)
    lb = b.mean(axis=2)
    h, w = la.shape
    if h <= 4 * r or w <= 4 * r:
        return [0, 0]
    core = la[r : h - r, r : w - r]
    best = (float("inf"), 0, 0)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            sh = lb[r + dy : h - r + dy, r + dx : w - r + dx]
            m = float(np.abs(sh - core).mean())
            # Prefer no shift on ties.
            if m < best[0] - 1e-6 or (abs(m - best[0]) <= 1e-6 and dx == 0 and dy == 0):
                best = (m, dx, dy)
    return [best[1], best[2]]


def compare_page(
    ref_page: pymupdf.Page,
    window: pymupdf.Rect | None,
    test_page: pymupdf.Page,
    t: dict = THRESHOLDS,
    cache: dict | None = None,
) -> dict:
    """Compare test_page against ref_page clipped to window (None = whole page).

    `cache` keeps the reference render and text per page, so a reference is
    rendered once across several comparisons. Use one cache per reference
    document.
    """
    out: dict = {}
    if window is None:
        window = pymupdf.Rect(0, 0, ref_page.rect.width, ref_page.rect.height)
        clip = None
    else:
        clip = window
    tr = test_page.rect
    size_ok = abs(tr.width - window.width) <= t["size_tol_pt"] and abs(tr.height - window.height) <= t["size_tol_pt"]
    out["size_ok"] = bool(size_ok)
    key = (ref_page.number, tuple(round(v, 2) for v in window))
    if cache is not None and key in cache:
        a, ref_text = cache[key]
    else:
        a = _render(ref_page, t["dpi"], clip=clip)
        ref_text = page_text(ref_page, clip=clip)
        if cache is not None:
            cache[key] = (a, ref_text)
    b = _render(test_page, t["dpi"])
    h = min(a.shape[0], b.shape[0])
    w = min(a.shape[1], b.shape[1])
    if abs(a.shape[0] - b.shape[0]) > 2 or abs(a.shape[1] - b.shape[1]) > 2:
        out["size_ok"] = False
    a = a[:h, :w]
    b = b[:h, :w]
    out["shift_px"] = best_shift(a, b)
    d = b - a
    ad = np.abs(d).mean(axis=2)
    tm = text_mask(test_page, t["dpi"], ad.shape)
    out["mad_nontext"] = round(float(ad[~tm].mean()), 3) if (~tm).any() else 0.0
    out["mad_text"] = round(float(ad[tm].mean()), 3) if tm.any() else 0.0
    out["text_area"] = round(float(tm.mean()), 3)
    lum_a = a @ np.array([0.299, 0.587, 0.114])
    lum_b = b @ np.array([0.299, 0.587, 0.114])
    out["mad"] = round(float(np.abs(d).mean()), 3)
    out["channel_shift"] = [round(float(v), 2) for v in d.reshape(-1, 3).mean(axis=0)]
    out["lum_drop"] = round(float((lum_a - lum_b).mean()), 2)
    out["darkened_px"] = round(float(((lum_a - lum_b) > 60).mean()), 4)
    reasons = []
    if not out["size_ok"]:
        reasons.append("size")
    if max(abs(v) for v in out["shift_px"]) > t["max_shift_px"]:
        reasons.append("shift")
    if out["mad_nontext"] > t["mad_fail"] or out["mad_text"] > t["text_mad_fail"]:
        reasons.append("mad")
    if max(abs(v) for v in out["channel_shift"]) > t["channel_shift_fail"]:
        reasons.append("colour_shift")
    if out["lum_drop"] > t["lum_drop_fail"] or out["darkened_px"] > t["darkened_px_fail"]:
        reasons.append("darkened")
    test_text = page_text(test_page)
    out["text_ok"] = ref_text == test_text
    out["text_chars"] = len(ref_text)
    if not out["text_ok"]:
        reasons.append("text")
        out["text_chars_test"] = len(test_text)
    out["fail"] = reasons
    out["warn"] = (not reasons) and out["mad_nontext"] > t["mad_warn"]
    return out
