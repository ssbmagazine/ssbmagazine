#!/usr/bin/env python3
"""Content-aware, edition-consistent page cropping for magazine PDFs.

How it works (per edition):

0. orient_document(): a few masters read mirrored or upside down (film
   output settings). The text layer shows the reading direction; such pages
   get a mirror transform around their content and/or a /Rotate fix, kept
   only if the page's ink footprint and text characters are unchanged.
   Sideways pages are reported, never turned automatically.
1. analyse_page(): render every page at low DPI, build a "non-white" ink
   mask and group nearby ink into blobs. Tiny faint dots are dropped as
   noise. Tiny isolated glyph fragments far from the page content (or
   stuck to the page edge) are dropped as stray marks and recorded for
   review. Everything else, including page frames, headers, footers and
   page numbers, is content.
2. Cover candidates (first two / last two pages) whose artwork is a solid
   full-bleed rectangle are cropped exactly to the artwork (no white border).
   Exception: in editions whose interior pages carry the same decorative
   frame (sampled interior pages show an "artwork" box of the same size),
   a cover candidate whose box matches that frame and is not solidly
   filled is an ordinary framed page and is treated like the interior.
   Covers whose border is patterned or light do not read as solid artwork;
   overrides.json can set them to mode "art", which then crops to the
   content box (solid edges snapped to the artwork, see _snap_to_art_edges).
3. All other pages share one window size: the edition's typical content
   size plus uniform padding. Each window sits where the template content
   sits on that page size, and is shifted (never shrunk) so it always
   contains the page's own content. Content that does not fit with at least
   half the padding on each side gets a larger window and is flagged; for
   those pages a "template" override is proposed when the extra ink looks
   like spill from a neighbouring page (see propose_overrides()).
4. apply_plan() only rewrites each page's /CropBox. Page content, fonts and
   the text layer are untouched (step 0 only adds a wrapping transform).

Manual escape hatch: scripts/pdf/overrides.json (see README.md).
"""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
from scipy import ndimage

PARAMS: dict[str, Any] = {
    "analysis_dpi": 72,
    # A pixel is "ink" when 255 - min(R, G, B) exceeds this.
    "ink_threshold": 22,
    # Ink closer than this (pt) is grouped into one blob.
    "group_gap_pt": 9,
    # Blobs with at most this much ink (pt^2) are noise.
    "noise_max_ink": 3,
    # Faint blobs (darkest pixel below this) of stray size are noise.
    "noise_max_dark": 40,
    # Stray marks: small isolated fragments outside the main content.
    "stray_max_dim_pt": 12,
    "stray_max_ink": 50,
    "stray_min_gap_pt": 10,
    # Blob size that always counts as main content.
    "major_min_area_frac": 0.002,
    "major_min_ink": 150,
    # Content further than this from the main content is reported.
    "detached_gap_pt": 24,
    # Faint backgrounds (textured panels, light frames) below the ink
    # threshold: mean tint over faint_blur_pt above faint_threshold, in
    # regions of at least faint_min_area_frac of the page, are content too.
    "faint_blur_pt": 7,
    "faint_threshold": 6,
    "faint_min_area_frac": 0.02,
    # Uniform padding around interior content, as a fraction of template width.
    "pad_frac": 0.025,
    # A page keeps the edition's window size only while every side still gets
    # at least this share of the padding; otherwise its window grows.
    "min_pad_share": 0.5,
    # Template size = robust upper quantile of interior content sizes.
    "template_quantile": 0.9,
    "template_cluster_tol": 0.06,
    "template_like_tol": 0.03,
    # Full-bleed artwork detection (cover candidates only).
    "art_min_area_frac": 0.40,
    "art_edge_min_solidity": 0.6,
    "art_edge_mean_solidity": 0.8,
    # Any tint (255 - min(R, G, B) above this) counts towards edge solidity.
    "art_tint_threshold": 8,
    "art_max_outside_frac": 0.01,
    "art_refine_dpi": 144,
    "art_inset_pt": 0.5,
    # A page set to mode "art" whose artwork is not detected is cropped to its
    # content box; an edge moves in to the refined artwork edge only when that
    # is at most this far (pt) inside the box, i.e. where the edge is solid.
    "art_snap_max_pt": 1.5,
    # Share of the artwork box that is tinted for it to count as solid
    # artwork (covers measure 0.94-1.0, framed text pages 0.4-0.7).
    "art_solid_fill": 0.9,
    # Interior pages sampled for a recurring decorative frame, and how close
    # (pt) a cover candidate's box must be to that frame to count as one.
    "frame_sample_pages": 6,
    "frame_tol_pt": 8.0,
    # Spill from a neighbouring page (see spill_trim): ink beyond the usual
    # window that comes within spill_edge_pt of the page edge, after a white
    # gap of at least spill_gap_pt.
    "spill_edge_pt": 10.0,
    "spill_gap_pt": 4.0,
    # Windows differing from the edition's usual size by more than this are flagged.
    "size_flag_tol_pt": 2.0,
}


Rect4 = tuple[float, float, float, float]


@dataclass
class PageInfo:
    index: int
    width: float
    height: float
    rotation: int
    content: Rect4 | None = None
    art: Rect4 | None = None
    # Share of the art box that is tinted (solid artwork is close to 1).
    art_fill: float | None = None
    strays: list[Rect4] = field(default_factory=list)
    detached: list[Rect4] = field(default_factory=list)
    noise: int = 0
    touches_edge: bool = False
    # Packed ink mask at analysis_dpi (displayed page space), for spill_trim.
    ink_bits: np.ndarray | None = field(default=None, repr=False)
    ink_shape: tuple[int, int] | None = None


@dataclass
class PagePlan:
    index: int
    mode: str  # interior | art | blank | override
    window: Rect4
    flags: list[str] = field(default_factory=list)
    padding: Rect4 | None = None
    # For pages whose window grew: the edition's usual window on this page
    # and a suggested override (None = keep the larger window).
    template_window: Rect4 | None = None
    proposal: dict | None = None


# ---------------------------------------------------------------- rendering


def render_rgb(page: pymupdf.Page, dpi: float, clip: pymupdf.Rect | None = None) -> np.ndarray:
    mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=False, clip=clip)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)


def ink_mask(img: np.ndarray, threshold: int) -> tuple[np.ndarray, np.ndarray]:
    dark = 255 - img.min(axis=2)
    return dark > threshold, dark


def _union(rects: list[Rect4]) -> Rect4 | None:
    if not rects:
        return None
    return (
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    )


def _gap(a: Rect4, b: Rect4) -> float:
    gx = max(b[0] - a[2], a[0] - b[2], 0.0)
    gy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return max(gx, gy)


# ----------------------------------------------------------------- analysis


def _art_rect(page: pymupdf.Page, ink: np.ndarray, dark: np.ndarray, scale: float, p: dict) -> Rect4 | None:
    """Solid full-bleed artwork rectangle in page coordinates, or None.

    The artwork is the largest blob of any tint. It must cover a good part of
    the page, leave (almost) no ink outside it, and have solid edges (white
    areas inside the art may touch an edge, hence min/mean thresholds).
    """
    h_px, w_px = ink.shape
    tint = dark > p["art_tint_threshold"]
    closed = cv2.morphologyEx(tint.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, _lab, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
    if n <= 1:
        return None
    j = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(v) for v in stats[j, :4])
    if w * h < p["art_min_area_frac"] * w_px * h_px:
        return None
    d = max(2, int(round(0.015 * min(w, h))))
    strips = [
        tint[y : y + d, x : x + w],
        tint[y + h - d : y + h, x : x + w],
        tint[y : y + h, x : x + d],
        tint[y : y + h, x + w - d : x + w],
    ]
    solidity = [float(s.mean()) for s in strips]
    if min(solidity) < p["art_edge_min_solidity"] or sum(solidity) / 4 < p["art_edge_mean_solidity"]:
        return None
    outside = ink.copy()
    outside[y : y + h, x : x + w] = False
    if outside.sum() > p["art_max_outside_frac"] * w_px * h_px:
        return None
    return _refine_art_edges(page, (x * scale, y * scale, (x + w) * scale, (y + h) * scale), p)


def _refine_art_edges(page: pymupdf.Page, coarse: Rect4, p: dict) -> Rect4:
    """Artwork edges from a coarse box (pt), found at a higher resolution and
    pulled in by art_inset_pt, so no white hairline is left at the edge."""
    fine_dpi = p["art_refine_dpi"]
    img = render_rgb(page, fine_dpi)
    ftint = (255 - img.min(axis=2)) > p["art_tint_threshold"]
    fs = 72.0 / fine_dpi
    fx0, fy0, fx1, fy1 = (int(round(v / fs)) for v in coarse)
    fh, fw = ftint.shape
    span_x = slice(max(0, fx0 + (fx1 - fx0) // 10), min(fw, fx1 - (fx1 - fx0) // 10))
    span_y = slice(max(0, fy0 + (fy1 - fy0) // 10), min(fh, fy1 - (fy1 - fy0) // 10))
    margin = int(round(6 / fs))
    row_frac = ftint[:, span_x].mean(axis=1)
    col_frac = ftint[span_y, :].mean(axis=0)

    def first(frac: np.ndarray, lo: int, hi: int, step: int, fallback: int) -> int:
        for i in range(lo, hi, step):
            if 0 <= i < len(frac) and frac[i] >= 0.3:
                return i
        return fallback

    top = first(row_frac, fy0 - margin, fy0 + margin, 1, fy0 + 1)
    bot = first(row_frac, fy1 + margin, fy1 - margin, -1, fy1 - 2)
    left = first(col_frac, fx0 - margin, fx0 + margin, 1, fx0 + 1)
    right = first(col_frac, fx1 + margin, fx1 - margin, -1, fx1 - 2)
    inset = p["art_inset_pt"]
    page_r = page.rect
    return (
        max(page_r.x0, left * fs + inset),
        max(page_r.y0, top * fs + inset),
        min(page_r.x1, (right + 1) * fs - inset),
        min(page_r.y1, (bot + 1) * fs - inset),
    )


def _snap_to_art_edges(page: pymupdf.Page, box: Rect4, p: dict) -> Rect4:
    """Artwork box for a page set to mode "art" whose artwork was not
    detected: the content box, with each edge moved in to the refined artwork
    edge where that is close (a solid edge, so no white hairline is left).
    Where the art is sparse at the edge, or fades into a faint background
    beyond it, the content box edge is kept."""
    fine = _refine_art_edges(page, box, p)
    lim = p["art_snap_max_pt"]
    return (
        fine[0] if 0 <= fine[0] - box[0] <= lim else box[0],
        fine[1] if 0 <= fine[1] - box[1] <= lim else box[1],
        fine[2] if 0 <= box[2] - fine[2] <= lim else box[2],
        fine[3] if 0 <= box[3] - fine[3] <= lim else box[3],
    )


def analyse_page(page: pymupdf.Page, want_art: bool, p: dict = PARAMS, force_art: bool = False) -> PageInfo:
    """force_art: overrides.json sets this page to mode "art". If no solid
    artwork is detected (a patterned or light border, for example), the
    content box, with its solid edges snapped to the artwork, stands in."""
    rect = page.rect
    info = PageInfo(page.number, round(rect.width, 3), round(rect.height, 3), page.rotation)
    dpi = p["analysis_dpi"]
    scale = 72.0 / dpi
    area_unit = scale * scale
    img = render_rgb(page, dpi)
    ink, dark = ink_mask(img, p["ink_threshold"])
    h_px, w_px = ink.shape
    info.ink_bits = np.packbits(ink, axis=None)
    info.ink_shape = (h_px, w_px)
    if not ink.any():
        return info

    k = max(1, int(round(p["group_gap_pt"] / scale)))
    grouped = cv2.dilate(ink.astype(np.uint8), np.ones((k, k), np.uint8))
    n, labels = cv2.connectedComponents(grouped, connectivity=8)
    raw_labels = np.where(ink, labels, 0)
    counts = np.bincount(raw_labels.ravel(), minlength=n)
    slices = ndimage.find_objects(raw_labels)
    max_dark = ndimage.maximum(dark, labels=raw_labels, index=np.arange(n))

    groups = []
    for lab in range(1, n):
        sl = slices[lab - 1] if lab - 1 < len(slices) else None
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        groups.append(
            {
                "px": (x0, y0, x1, y1),
                "pt": (x0 * scale, y0 * scale, x1 * scale, y1 * scale),
                "ink": float(counts[lab]) * area_unit,
                "dark": float(max_dark[lab]),
                "edge": x0 <= 1 or y0 <= 1 or x1 >= w_px - 1 or y1 >= h_px - 1,
            }
        )
    page_area = rect.width * rect.height
    major = [
        g
        for g in groups
        if (g["pt"][2] - g["pt"][0]) * (g["pt"][3] - g["pt"][1]) >= p["major_min_area_frac"] * page_area
        or g["ink"] >= p["major_min_ink"]
    ]
    if not major:
        major = [max(groups, key=lambda g: g["ink"])]
    main = _union([g["pt"] for g in major])
    assert main is not None

    kept: list[Rect4] = []
    for g in groups:
        r = g["pt"]
        if g in major:
            kept.append(r)
            continue
        dim = max(r[2] - r[0], r[3] - r[1])
        small = dim <= p["stray_max_dim_pt"] and g["ink"] <= p["stray_max_ink"]
        gap = _gap(r, main)
        if g["ink"] <= p["noise_max_ink"] or (small and g["dark"] < p["noise_max_dark"]):
            info.noise += 1
        elif small and (gap >= p["stray_min_gap_pt"] or g["edge"]):
            info.strays.append(tuple(round(v, 1) for v in r))  # type: ignore[arg-type]
        else:
            kept.append(r)
            if gap >= p["detached_gap_pt"]:
                info.detached.append(r)

    # Large faint regions (a light textured panel behind the text) count as
    # content, so the crop never slices through them.
    kb = max(1, int(round(p["faint_blur_pt"] / scale)))
    faint = (cv2.blur(dark.astype(np.float32), (kb, kb)) > p["faint_threshold"]).astype(np.uint8)
    nf, _, stats, _ = cv2.connectedComponentsWithStats(faint, connectivity=8)
    min_px = p["faint_min_area_frac"] * h_px * w_px
    g = kb // 2  # the blur grows dense ink by up to this many pixels
    for x, y, w, h, area in stats[1:nf].tolist():
        if area >= min_px and w > 2 * g and h > 2 * g:
            kept.append(((x + g) * scale, (y + g) * scale, (x + w - g) * scale, (y + h - g) * scale))

    # Detached content only matters if it enlarges the content box (by more
    # than the few points the faint-region estimate may be short).
    detached = set(info.detached)
    core = _union([r for r in kept if r not in detached])
    tol = 4.0
    info.detached = [
        tuple(round(v, 1) for v in r)  # type: ignore[misc]
        for r in info.detached
        if core is None
        or r[0] < core[0] - tol
        or r[1] < core[1] - tol
        or r[2] > core[2] + tol
        or r[3] > core[3] + tol
    ]

    content = _union(kept)
    if content is not None:
        info.content = tuple(round(v, 2) for v in content)  # type: ignore[assignment]
        info.touches_edge = (
            content[0] <= 1.5
            or content[1] <= 1.5
            or content[2] >= rect.width - 1.5
            or content[3] >= rect.height - 1.5
        )
    if want_art or force_art:
        info.art = _art_rect(page, ink, dark, scale, p)
        if info.art is None and force_art and content is not None:
            info.art = _snap_to_art_edges(page, content, p)
        if info.art is not None:
            info.art = tuple(round(v, 2) for v in info.art)  # type: ignore[assignment]
            a = info.art
            sub = dark[
                int(round(a[1] / scale)) : int(round(a[3] / scale)),
                int(round(a[0] / scale)) : int(round(a[2] / scale)),
            ]
            info.art_fill = round(float((sub > p["art_tint_threshold"]).mean()), 3) if sub.size else 0.0
    return info


def cover_indices(n: int) -> set[int]:
    return {0, 1, n - 2, n - 1} if n >= 4 else set(range(n))


def frame_sample_indices(n: int, p: dict = PARAMS) -> set[int]:
    """Evenly spaced interior pages checked for a recurring decorative frame."""
    inner = [i for i in range(n) if i not in cover_indices(n)]
    k = min(p["frame_sample_pages"], len(inner))
    if k <= 0:
        return set()
    return {inner[int(j * (len(inner) - 1) / max(1, k - 1))] for j in range(k)}


def forced_art_indices(override: dict | None) -> set[int]:
    """0-based pages that overrides.json sets to mode "art"."""
    pages = (override or {}).get("pages", {})
    return {int(k) - 1 for k, v in pages.items() if v.get("mode") == "art"}


def analyse_document(doc: pymupdf.Document, p: dict = PARAMS, override: dict | None = None) -> list[PageInfo]:
    n = doc.page_count
    want = cover_indices(n) | frame_sample_indices(n, p)
    forced = forced_art_indices(override)
    return [analyse_page(doc[i], i in want, p, force_art=i in forced) for i in range(n)]


# -------------------------------------------------------------- orientation
#
# A few masters were exported with a film-output "mirror" setting (text runs
# right-to-left), one of them with a /Rotate 180 on top, so they read
# mirrored or upside down in every viewer. The text layer tells us: MuPDF
# reports line direction and position in unrotated page space.

ORIENT_MIN_CHARS = 60
ORIENT_MIN_SHARE = 0.8


def _line_stats(page: pymupdf.Page) -> tuple[dict[str, int], dict[str, int]]:
    """Characters per line direction and per glyph flip, in unrotated space.

    Flip: a span's baseline lies below the middle of its box for upright
    glyphs ("down") and above it for vertically flipped glyphs ("up").
    Spans under 4 pt are ignored: some masters carry thousands of 1 pt
    Type3 "glyphs" (bitmap fragments) drawn in a flipped coordinate system.
    """
    dirs: dict[str, int] = {}
    flip: dict[str, int] = {}
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            dx, dy = line["dir"]
            key = "ltr" if dx > 0.9 else "rtl" if dx < -0.9 else "vertical"
            for span in line["spans"]:
                n = len(span["text"].strip())
                if not n or span["size"] < 4:
                    continue
                dirs[key] = dirs.get(key, 0) + n
                if key != "vertical":
                    mid = (span["bbox"][1] + span["bbox"][3]) / 2
                    k = "down" if span["origin"][1] > mid else "up"
                    flip[k] = flip.get(k, 0) + n
    return dirs, flip


def text_orientation(page: pymupdf.Page, stats: tuple | None = None) -> tuple[str, str] | None:
    """(direction, flip) of the page's text in unrotated space.

    direction: 'ltr' | 'rtl' | 'vertical'; flip: 'down' (upright glyphs) |
    'up' (vertically flipped glyphs). None when there is too little text.
    """
    dirs, flip = stats or _line_stats(page)
    chars = sum(dirs.values())
    if chars < ORIENT_MIN_CHARS:
        return None
    direction, dn = max(dirs.items(), key=lambda kv: kv[1])
    if dn < ORIENT_MIN_SHARE * chars:
        return None
    if direction == "vertical":
        return ("vertical", "")
    if not flip:
        return None
    side, fn = max(flip.items(), key=lambda kv: kv[1])
    if fn < ORIENT_MIN_SHARE * sum(flip.values()):
        return None
    return (direction, side)


def _reads_sideways(page: pymupdf.Page, stats: tuple) -> bool:
    """Most of the text runs across the page as displayed (looser than above)."""
    dirs = stats[0]
    vertical = dirs.get("vertical", 0)
    horizontal = dirs.get("ltr", 0) + dirs.get("rtl", 0)
    across = vertical if page.rotation in (0, 180) else horizontal
    return across >= 30 and across >= 0.5 * (vertical + horizontal)


# content orientation -> (mirror axis or None, wanted /Rotate)
_ORIENT_FIX = {
    ("ltr", "down"): (None, 0),
    ("rtl", "down"): ("x", 0),
    ("ltr", "up"): ("y", 0),
    ("rtl", "up"): (None, 180),
}


def plan_orientation(doc: pymupdf.Document) -> tuple[dict[int, dict], list[int]]:
    """Per-page orientation fixes and sideways pages.

    Returns ({page_index: {"mirror": "x"|"y"|None, "rotate": int, "seen": str}},
    [indices of pages whose text reads sideways as displayed]).

    Pages without enough text follow the edition's majority. Pages shown at
    90/270 degrees and sideways-text pages are never changed automatically
    (they may be deliberate landscape layouts); they are only reported.
    """
    stats = {i: _line_stats(doc[i]) for i in range(doc.page_count)}
    seen: dict[int, tuple[str, str] | None] = {i: text_orientation(doc[i], stats[i]) for i in range(doc.page_count)}
    decided = [o for o in seen.values() if o is not None and o in _ORIENT_FIX]
    majority = max(set(decided), key=decided.count) if decided else ("ltr", "down")
    if decided.count(majority) < 0.6 * len(decided):
        majority = ("ltr", "down")
    fixes: dict[int, dict] = {}
    sideways: list[int] = []
    for i in range(doc.page_count):
        page = doc[i]
        o = seen[i]
        if _reads_sideways(page, stats[i]):
            sideways.append(i)
        if page.rotation not in (0, 180):
            continue
        o = o if o in _ORIENT_FIX else (None if o else majority)
        if o is None:
            continue
        mirror, rotate = _ORIENT_FIX[o]
        if mirror or rotate != page.rotation:
            fixes[i] = {"mirror": mirror, "rotate": rotate, "seen": "-".join(o)}
    return fixes, sideways


def _ink_footprint(page: pymupdf.Page) -> tuple[float, float, float]:
    """(ink share, ink bbox width share, ink bbox height share) at low DPI."""
    img = render_rgb(page, 24)
    ink = (255 - img.min(axis=2)) > PARAMS["ink_threshold"]
    if not ink.any():
        return (0.0, 0.0, 0.0)
    rows = np.where(ink.any(axis=1))[0]
    cols = np.where(ink.any(axis=0))[0]
    h, w = ink.shape
    return (float(ink.mean()), (cols[-1] - cols[0] + 1) / w, (rows[-1] - rows[0] + 1) / h)


def _text_chars(page: pymupdf.Page) -> str:
    """Text-layer characters as a sorted multiset (order-free, whitespace-free)."""
    return "".join(sorted("".join(page.get_text("text").split())))


def apply_orientation(doc: pymupdf.Document, fixes: dict[int, dict]) -> list[int]:
    """Apply fixes in memory. Returns pages where a fix was reverted.

    A fix is reverted when the page's ink footprint or its set of text
    characters changes (mirroring/rotating within the visible area keeps both).
    """
    reverted = []
    for i, fx in sorted(fixes.items()):
        page = doc[i]
        before = _ink_footprint(page)
        before_text = _text_chars(page)
        old_rot = page.rotation
        old_contents = doc.xref_get_key(page.xref, "Contents")
        if fx["mirror"]:
            # Visible area in PDF (content stream) coordinates.
            cb = page.rect * ~page.transformation_matrix
            cb.normalize()
            if fx["mirror"] == "x":
                cm = f"q -1 0 0 1 {cb.x0 + cb.x1:.4f} 0 cm\n"
            else:
                cm = f"q 1 0 0 -1 0 {cb.y0 + cb.y1:.4f} cm\n"
            page.wrap_contents()
            xrefs = page.get_contents()
            head = doc.get_new_xref()
            doc.update_object(head, "<<>>")
            doc.update_stream(head, cm.encode())
            tail = doc.get_new_xref()
            doc.update_object(tail, "<<>>")
            doc.update_stream(tail, b"\nQ\n")
            doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in [head, *xrefs, tail]) + "]")
        if fx["rotate"] != page.rotation:
            page.set_rotation(fx["rotate"])
        page = doc.reload_page(page)
        after = _ink_footprint(page)
        # Mirroring/rotating inside the visible area keeps the ink and the
        # size of its bounding box (anti-aliasing of mirrored glyphs varies).
        moved = abs(after[0] - before[0]) > 0.1 * before[0] + 0.001 or any(
            abs(a - b) > 0.04 for a, b in zip(after[1:], before[1:])
        )
        if moved or _text_chars(page) != before_text:
            doc.xref_set_key(page.xref, "Contents", old_contents[1])
            page.set_rotation(old_rot)
            reverted.append(i)
    return reverted


def orient_document(doc: pymupdf.Document, override: dict | None = None) -> dict:
    """Make every page read upright, in memory. Returns what was done.

    overrides: {"orientation": false} disables the automatic fix for the
    edition, {"pages": {"1": {"orientation": false}}} for one page (jacket
    pages get it: they are cut upright from their own source, and with little
    text they would otherwise follow the majority of a mirrored master);
    {"pages": {"7": {"rotate": 90}}} sets a page's /Rotate first (for
    sideways layouts a person decided to turn).
    """
    override = override or {}
    forced = {}
    keep = set()
    for key, po in override.get("pages", {}).items():
        if "rotate" in po:
            i = int(key) - 1
            doc[i].set_rotation(int(po["rotate"]) % 360)
            forced[i] = int(po["rotate"]) % 360
        if po.get("orientation") is False:
            keep.add(int(key) - 1)
    fixes, sideways = plan_orientation(doc)
    if override.get("orientation") is False:
        fixes = {}
    fixes = {i: f for i, f in fixes.items() if i not in forced and i not in keep}
    reverted = apply_orientation(doc, fixes) if fixes else []
    return {
        "fixed": {i: fixes[i] for i in fixes if i not in reverted},
        "reverted": reverted,
        "sideways": [i for i in sideways if i not in forced],
        "rotated_by_override": forced,
    }


# ----------------------------------------------------------------- planning


def _place(
    lo: float, hi: float, size: float, centre: float, page_lo: float, page_hi: float, pad: float, min_pad: float
) -> tuple[float, float]:
    """1-D window placement around content [lo, hi].

    Keeps `size` and the full `pad` when possible (centred on the template
    position); keeps `size` with at least `min_pad` on both sides by centring
    on the content; otherwise grows to the content plus `min_pad`.
    """
    w = hi - lo
    if w + 2 * pad <= size:
        a = centre - size / 2
        a = min(a, lo - pad)
        a = max(a, hi + pad - size)
        b = a + size
    elif w + 2 * min_pad <= size:
        a = (lo + hi) / 2 - size / 2
        b = a + size
    else:
        a, b = lo - min_pad, hi + min_pad
    if b - a >= page_hi - page_lo:
        return page_lo, page_hi
    if a < page_lo:
        b += page_lo - a
        a = page_lo
    if b > page_hi:
        a -= b - page_hi
        b = page_hi
    return a, b


def _quantile(vals: list[float], q: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    pos = q * (len(s) - 1)
    lo = int(np.floor(pos))
    hi = int(np.ceil(pos))
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _template_dim(vals: list[float], p: dict) -> float:
    med = statistics.median(vals)
    cap = med * (1 + p["template_cluster_tol"]) + 6
    clustered = [v for v in vals if v <= cap]
    return float(min(_quantile(vals, p["template_quantile"]), max(clustered) if clustered else med))


def spill_trim(info: PageInfo, tw: Rect4, pad: float, p: dict = PARAMS) -> tuple[Rect4 | None, list[str]]:
    """Content box without imposition spill, and the sides it was found on.

    Spill is ink from a neighbouring page on the same printed sheet: on one
    side of the page, beyond the edition's usual window `tw`, ink that comes
    within spill_edge_pt of the page edge and is separated from the page's
    own content by a white gap of at least spill_gap_pt. Ink before that gap
    (an overflowing caption or rule) stays. Scanning starts at the usual
    content edge (the window minus padding), across the window's span only.
    Only used for suggestions and the "drop_spill" override; a person
    decides.
    """
    if info.content is None or info.ink_bits is None or info.ink_shape is None:
        return info.content, []
    h, w = info.ink_shape
    mask = np.unpackbits(info.ink_bits, count=h * w).reshape(h, w).astype(bool)
    s = 72.0 / p["analysis_dpi"]

    def px(v: float) -> int:
        return int(round(v / s))

    gap = max(1, px(p["spill_gap_pt"]))
    edge = max(1, px(p["spill_edge_pt"]))
    c = list(info.content)
    sides: list[str] = []
    inner = (tw[0] + pad, tw[1] + pad, tw[2] - pad, tw[3] - pad)
    # side: (content index, sign: -1 = towards 0, +1 = towards the far edge)
    layout = {"top": (1, -1), "bottom": (3, +1), "left": (0, -1), "right": (2, +1)}
    for _round in range(2):
        found = False
        # Across the usual window's span, clipped to what is still content.
        span_x = slice(max(0, px(max(tw[0], c[0]))), min(w, px(min(tw[2], c[2]))))
        span_y = slice(max(0, px(max(tw[1], c[1]))), min(h, px(min(tw[3], c[3]))))
        rows = mask[:, span_x].any(axis=1)
        cols = mask[span_y, :].any(axis=0)
        for side, (k, sign) in layout.items():
            if side in sides:
                continue
            beyond = c[k] < tw[k] - 0.5 if sign < 0 else c[k] > tw[k] + 0.5
            if not beyond:
                continue
            prof = rows if k in (1, 3) else cols
            n = len(prof)
            lo_k = max(0, min(n, px(c[k]))) if sign < 0 else 0
            hi_k = min(n, max(0, px(c[k]))) if sign > 0 else n
            prof = prof.copy()
            prof[:lo_k] = False  # ignore what is already outside the content
            prof[hi_k:] = False
            outer = prof[:edge] if sign < 0 else prof[n - edge :]
            if not outer.any():
                continue  # nothing near the page edge: not spill
            i = min(max(px(inner[k]), 0), n - 1)
            run, boundary = 0, None
            while 0 <= i < n:
                if prof[i]:
                    run = 0
                else:
                    run += 1
                    if run >= gap:
                        boundary = i - sign * (run - 1)  # first empty line of the gap
                        break
                i += sign
            if boundary is None:
                continue  # the edge ink is attached to the page content
            c[k] = boundary * s if sign > 0 else (boundary + 1) * s
            sides.append(side)
            found = True
        if not sides:
            break
        # A side that reached out only because of the spill (e.g. a spilled
        # line running to the left edge) shrinks to the ink that remains.
        y0, y1 = max(0, px(c[1])), min(h, px(c[3]))
        x0, x1 = max(0, px(c[0])), min(w, px(c[2]))
        sub = mask[y0:y1, x0:x1]
        if sub.any():
            ys = np.where(sub.any(axis=1))[0]
            xs = np.where(sub.any(axis=0))[0]
            ink = ((x0 + xs[0]) * s, (y0 + ys[0]) * s, (x0 + xs[-1] + 1) * s, (y0 + ys[-1] + 1) * s)
            for side, (k, sign) in layout.items():
                beyond = c[k] < tw[k] - 0.5 if sign < 0 else c[k] > tw[k] + 0.5
                if side not in sides and beyond:
                    # Never past the usual content edge, so faint panels inside it stay.
                    c[k] = max(c[k], min(ink[k], inner[k])) if sign < 0 else min(c[k], max(ink[k], inner[k]))
        if not found:
            break
    return (tuple(c) if sides else info.content), sides  # type: ignore[return-value]


def plan_document(infos: list[PageInfo], p: dict = PARAMS, override: dict | None = None) -> tuple[list[PagePlan], dict]:
    override = override or {}
    page_over: dict[str, dict] = override.get("pages", {})
    pad_frac = float(override.get("pad_frac", p["pad_frac"]))
    plans: list[PagePlan | None] = [None] * len(infos)

    def forced(i: int) -> str | None:
        o = page_over.get(str(i + 1))
        return o.get("mode") if o else None

    n = len(infos)
    covers = cover_indices(n)

    def size_key(info: PageInfo) -> tuple[int, int]:
        return (round(info.width), round(info.height))

    # The template comes from inner pages (not cover candidates) when possible.
    base = [i for i in infos if i.index not in covers and i.content is not None]
    if not base:
        base = [i for i in infos if i.content is not None]
    summary: dict[str, Any] = {"pad_frac": pad_frac}
    if base:
        ws = [i.content[2] - i.content[0] for i in base]  # type: ignore[index]
        hs = [i.content[3] - i.content[1] for i in base]  # type: ignore[index]
        wt = _template_dim(ws, p)
        ht = _template_dim(hs, p)
        keys = [size_key(i) for i in base]
        main_size = max(set(keys), key=keys.count)
    else:
        wt = ht = 0.0
        main_size = (0, 0)
    tol = p["template_like_tol"]

    def template_like(r: Rect4) -> bool:
        return abs((r[2] - r[0]) - wt) <= tol * wt and abs((r[3] - r[1]) - ht) <= tol * ht

    # A decorative frame shared by the interior pages shows up as an
    # "artwork" box of the same size on most sampled interior pages.
    sampled = [infos[i] for i in frame_sample_indices(n, p) if i < len(infos) and forced(i) != "art"]
    framed = [i.art for i in sampled if i.art is not None]
    frame: tuple[float, float] | None = None
    if sampled and len(framed) >= max(2, 0.5 * len(sampled)):
        frame = (
            statistics.median(a[2] - a[0] for a in framed),
            statistics.median(a[3] - a[1] for a in framed),
        )
        summary["interior_frame_pt"] = [round(frame[0], 1), round(frame[1], 1)]

    def frame_page(info: PageInfo) -> bool:
        """A cover candidate that is just another framed interior page."""
        if frame is None or info.art is None:
            return False
        a = info.art
        ftol = p["frame_tol_pt"]
        same = abs((a[2] - a[0]) - frame[0]) <= ftol and abs((a[3] - a[1]) - frame[1]) <= ftol
        return same and (info.art_fill or 0.0) < p["art_solid_fill"]

    # Cover candidates with full-bleed artwork are cropped exactly to it.
    art_pages = set()
    for info in infos:
        mode = forced(info.index)
        if mode == "art" and (info.art or info.content):
            art_pages.add(info.index)
        elif mode is None and info.index in covers and info.art is not None and not frame_page(info):
            art_pages.add(info.index)

    interior = [i for i in infos if i.index not in art_pages and i.content is not None]
    pad = round(pad_frac * wt, 2)
    min_pad = pad * p["min_pad_share"]
    size_w, size_h = wt + 2 * pad, ht + 2 * pad
    summary.update(
        {
            "template_content_pt": [round(wt, 1), round(ht, 1)],
            "pad_pt": pad,
            "window_pt": [round(size_w, 1), round(size_h, 1)],
        }
    )

    # Anchor (template content centre) per page size.
    anchors: dict[tuple[int, int], tuple[float, float]] = {}
    groups: dict[tuple[int, int], list[PageInfo]] = {}
    for info in interior:
        groups.setdefault((round(info.width), round(info.height)), []).append(info)
    for key, members in groups.items():
        like = [m for m in members if template_like(m.content)]  # type: ignore[arg-type]
        if like:
            anchors[key] = (
                statistics.median([(m.content[0] + m.content[2]) / 2 for m in like]),  # type: ignore[index]
                statistics.median([(m.content[1] + m.content[3]) / 2 for m in like]),  # type: ignore[index]
            )

    def template_window(info: PageInfo) -> Rect4 | None:
        """The edition's usual window on this page (what mode "template" uses)."""
        anchor = anchors.get(size_key(info))
        if anchor is None or size_w <= 0:
            return None
        x0, x1 = _place(anchor[0], anchor[0], size_w, anchor[0], 0.0, info.width, pad, min_pad)
        y0, y1 = _place(anchor[1], anchor[1], size_h, anchor[1], 0.0, info.height, pad, min_pad)
        return (x0, y0, x1, y1)

    for info in infos:
        i = info.index
        flags: list[str] = []
        o = page_over.get(str(i + 1))
        key = size_key(info)
        if info.detached:
            flags.append("detached_content_kept")
        if info.touches_edge:
            flags.append("content_at_page_edge")
        if o and o.get("box"):
            x0, y0, x1, y1 = (float(v) for v in o["box"])
            plans[i] = PagePlan(i, "override", (x0, y0, x1, y1), flags + ["override"])
            continue
        if o and o.get("mode") == "full":
            plans[i] = PagePlan(i, "override", (0.0, 0.0, info.width, info.height), flags + ["override"])
            continue
        if i in art_pages:
            box = info.art if info.art is not None else info.content
            if forced(i) == "art":
                flags.append("override")
            plans[i] = PagePlan(i, "art", box, flags)  # type: ignore[arg-type]
            continue
        anchor = anchors.get(key)
        if info.content is None:
            if anchor is None or size_w <= 0:
                plans[i] = PagePlan(i, "blank", (0.0, 0.0, info.width, info.height), flags + ["blank"])
                continue
            cx, cy = anchor
            lo_x = hi_x = cx
            lo_y = hi_y = cy
            mode = "blank"
            flags.append("blank")
        else:
            lo_x, lo_y, hi_x, hi_y = info.content
            if anchor is None:
                cx, cy = (lo_x + hi_x) / 2, (lo_y + hi_y) / 2
            else:
                cx, cy = anchor
            mode = "interior"
        if o and o.get("mode") == "template" and anchor is not None:
            # Human decision: clip to the template window even if ink is cut.
            lo_x = hi_x = anchor[0]
            lo_y = hi_y = anchor[1]
            flags.append("override")
            mode = "override"
        elif o and o.get("mode") == "drop_spill" and info.content is not None:
            # Human decision: leave ink spilled from a neighbouring page out.
            tw = template_window(info)
            if tw is not None:
                trimmed, _sides = spill_trim(info, tw, pad, p)
                lo_x, lo_y, hi_x, hi_y = trimmed  # type: ignore[misc]
            flags.append("override")
            mode = "override"
        x0, x1 = _place(lo_x, hi_x, size_w, cx, 0.0, info.width, pad, min_pad)
        y0, y1 = _place(lo_y, hi_y, size_h, cy, 0.0, info.height, pad, min_pad)
        plans[i] = PagePlan(i, mode, (x0, y0, x1, y1), flags)

    # Flag interior windows whose size differs from the edition's usual size.
    sizes = [
        (round(pl.window[2] - pl.window[0]), round(pl.window[3] - pl.window[1]))
        for pl in plans
        if pl is not None and pl.mode in ("interior", "blank")
    ]
    if sizes:
        modal = max(set(sizes), key=sizes.count)
        summary["modal_window_pt"] = list(modal)
        ftol = p["size_flag_tol_pt"]
        for info, pl in zip(infos, plans):
            if pl is None or pl.mode != "interior":
                continue
            if info.index in covers and size_key(info) != main_size:
                pl.flags.append("cover_paper_size")
                continue
            w = pl.window[2] - pl.window[0]
            h = pl.window[3] - pl.window[1]
            if abs(w - modal[0]) > ftol or abs(h - modal[1]) > ftol:
                pl.flags.append("size_differs")
                tw = template_window(info)
                if tw is not None:
                    pl.template_window = tuple(round(v, 2) for v in tw)  # type: ignore[assignment]
                    pl.proposal = {"verdict": "likely_page_content", "suggest": None}
                    trimmed, sides = spill_trim(info, tw, pad, p)
                    if sides and trimmed is not None:
                        anchor = anchors[size_key(info)]
                        x0, x1 = _place(trimmed[0], trimmed[2], size_w, anchor[0], 0.0, info.width, pad, min_pad)
                        y0, y1 = _place(trimmed[1], trimmed[3], size_h, anchor[1], 0.0, info.height, pad, min_pad)
                        fits = abs((x1 - x0) - modal[0]) <= ftol and abs((y1 - y0) - modal[1]) <= ftol
                        same = all(abs(a - b) <= ftol for a, b in zip((x0, y0, x1, y1), pl.window))
                        if same:
                            continue  # dropping the spill would not change the crop
                        pl.proposal = {
                            # likely_spill: without the spill the page has the usual size.
                            "verdict": "likely_spill" if fits else "partial_spill",
                            "suggest": {"mode": "drop_spill"},
                            "spill_sides": sides,
                            "window": [round(v, 2) for v in (x0, y0, x1, y1)],
                        }

    out: list[PagePlan] = []
    for info, pl in zip(infos, plans):
        assert pl is not None
        pl.window = tuple(round(v, 2) for v in pl.window)  # type: ignore[assignment]
        # Stray marks that really end up outside the window. Marks stuck to
        # the page edge are bleed or trim leftovers (info); others are
        # worth a look (review).
        w = pl.window
        dropped = [r for r in info.strays if r[0] < w[0] or r[1] < w[1] or r[2] > w[2] or r[3] > w[3]]
        if dropped:
            at_edge = all(
                r[0] <= 1.5 or r[1] <= 1.5 or r[2] >= info.width - 1.5 or r[3] >= info.height - 1.5 for r in dropped
            )
            pl.flags.append("edge_marks_dropped" if at_edge else "stray_marks_dropped")
        if info.content is not None:
            c = info.content
            pl.padding = (
                round(c[0] - pl.window[0], 1),
                round(c[1] - pl.window[1], 1),
                round(pl.window[2] - c[2], 1),
                round(pl.window[3] - c[3], 1),
            )
        out.append(pl)
    summary["art_pages"] = sorted(i + 1 for i in art_pages)
    return out, summary


# ---------------------------------------------------------------- applying


def window_to_cropbox(page: pymupdf.Page, window: Rect4) -> pymupdf.Rect:
    """Page-space (rotated, CropBox-relative) rect -> unrotated MediaBox-relative rect."""
    r = pymupdf.Rect(window) * page.derotation_matrix
    r.normalize()
    cb = page.cropbox
    out = pymupdf.Rect(r.x0 + cb.x0, r.y0 + cb.y0, r.x1 + cb.x0, r.y1 + cb.y0)
    # Rounding can push an edge a hair past the MediaBox; pull it back.
    return out & page.mediabox


def apply_plan(doc: pymupdf.Document, plans: list[PagePlan]) -> None:
    for pl in plans:
        page = doc[pl.index]
        full = page.rect
        w = pl.window
        if abs(w[0]) < 0.01 and abs(w[1]) < 0.01 and abs(w[2] - full.width) < 0.01 and abs(w[3] - full.height) < 0.01:
            continue
        page.set_cropbox(window_to_cropbox(page, w))


# --------------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyse and plan crops for one PDF (debug helper).")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, help="write a cropped copy here")
    args = ap.parse_args()
    pymupdf.TOOLS.set_icc(True)
    doc = pymupdf.open(args.pdf)
    orient = orient_document(doc)
    infos = analyse_document(doc)
    plans, summary = plan_document(infos)
    print(json.dumps(summary))
    print("orientation", json.dumps(orient))
    for info, pl in zip(infos, plans):
        print(info.index + 1, pl.mode, pl.window, pl.padding, pl.flags, info.content, pl.proposal or "")
    if args.out:
        apply_plan(doc, plans)
        doc.save(args.out, garbage=3, deflate=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
