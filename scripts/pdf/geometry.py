"""Shared PDF geometry helpers (ink-based outer pad / framed bbox).

Adapted from ssbm-extraction-index-search/print_merge/measure_pdf_pages.py
so this magazine repo's pipeline stays self-contained.
"""

from __future__ import annotations

from typing import Any

import fitz
import numpy as np

PT_PER_IN = 72.0
MM_PER_IN = 25.4


def pt_to_in(v: float) -> float:
    return v / PT_PER_IN


def pt_to_mm(v: float) -> float:
    return v / PT_PER_IN * MM_PER_IN


def size_triplet(w_pt: float, h_pt: float) -> dict[str, float]:
    return {
        "width_pt": round(w_pt, 3),
        "height_pt": round(h_pt, 3),
        "width_in": round(pt_to_in(w_pt), 4),
        "height_in": round(pt_to_in(h_pt), 4),
        "width_mm": round(pt_to_mm(w_pt), 3),
        "height_mm": round(pt_to_mm(h_pt), 3),
    }


def pad_triplet(left: float, top: float, right: float, bottom: float) -> dict[str, float]:
    out: dict[str, float] = {
        "left_pt": round(left, 3),
        "top_pt": round(top, 3),
        "right_pt": round(right, 3),
        "bottom_pt": round(bottom, 3),
    }
    for side in ("left", "top", "right", "bottom"):
        out[f"{side}_in"] = round(pt_to_in(out[f"{side}_pt"]), 4)
        out[f"{side}_mm"] = round(pt_to_mm(out[f"{side}_pt"]), 3)
    return out


def _first_drop(dens: np.ndarray, start: int, end: int, step: int, high: float, low: float) -> int | None:
    in_high = False
    last_high = None
    for i in range(start, end, step):
        d = float(dens[i])
        if d >= high:
            in_high = True
            last_high = i
        elif in_high and d < low:
            return last_high
    return last_high


def paper_name(w: float, h: float, tol: float = 3.0) -> str:
    candidates = {
        "Letter": (612, 792),
        "A4": (595.28, 841.89),
        "CanvaFrame": (552.8, 708.6),
        "CanvaFrameAlt": (515, 692),
    }
    for name, (cw, ch) in candidates.items():
        if (abs(w - cw) <= tol and abs(h - ch) <= tol) or (
            abs(w - ch) <= tol and abs(h - cw) <= tol
        ):
            return name
    return "Custom"


def size_family(w: float, h: float) -> str:
    name = paper_name(w, h)
    if name == "A4" or (abs(w - 595) < 4 and abs(h - 842) < 4):
        return "a4"
    if name.startswith("Canva") or (520 <= w <= 560 and 680 <= h <= 720):
        return "canva_frame"
    if name == "Letter":
        return "letter"
    return "custom"


def detect_geometry(
    page: fitz.Page,
    dpi: float = 150.0,
    white_thresh: int = 248,
    border_high: float = 0.55,
    border_low: float = 0.35,
) -> dict[str, Any] | None:
    """Detect outer pad and framed (outer ink) bbox. Does not trim past decorative border."""
    mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csGRAY, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w)
    ink = arr < white_thresh
    rows = np.any(ink, axis=1)
    cols = np.any(ink, axis=0)
    if not rows.any() or not cols.any():
        return None

    scale = 72.0 / dpi
    page_w, page_h = page.rect.width, page.rect.height

    y0p, y1p = [int(v) for v in np.where(rows)[0][[0, -1]]]
    x0p, x1p = [int(v) for v in np.where(cols)[0][[0, -1]]]

    col_dens = ink.mean(axis=0)
    row_dens = ink.mean(axis=1)
    dense_cols = np.where(col_dens >= border_high)[0]
    dense_rows = np.where(row_dens >= border_high)[0]
    if len(dense_cols) >= 2:
        near_left = dense_cols[dense_cols <= x0p + int(0.15 * (x1p - x0p))]
        near_right = dense_cols[dense_cols >= x1p - int(0.15 * (x1p - x0p))]
        if len(near_left) and len(near_right):
            x0p = int(near_left[0])
            x1p = int(near_right[-1])
    if len(dense_rows) >= 2:
        near_top = dense_rows[dense_rows <= y0p + int(0.15 * (y1p - y0p))]
        near_bot = dense_rows[dense_rows >= y1p - int(0.15 * (y1p - y0p))]
        if len(near_top) and len(near_bot):
            y0p = int(near_top[0])
            y1p = int(near_bot[-1])

    left_high = _first_drop(col_dens, x0p, x1p, 1, border_high, border_low)
    right_high = _first_drop(col_dens, x1p, x0p, -1, border_high, border_low)
    top_high = _first_drop(row_dens, y0p, y1p, 1, border_high, border_low)
    bot_high = _first_drop(row_dens, y1p, y0p, -1, border_high, border_low)

    border_detected = (
        left_high is not None
        and right_high is not None
        and top_high is not None
        and bot_high is not None
        and left_high < right_high
        and top_high < bot_high
    )

    fx0, fy0 = x0p * scale, y0p * scale
    fx1, fy1 = (x1p + 1) * scale, (y1p + 1) * scale

    outer_pad = pad_triplet(fx0, fy0, page_w - fx1, page_h - fy1)
    framed = size_triplet(fx1 - fx0, fy1 - fy0)
    framed["bbox_pt"] = [round(fx0, 3), round(fy0, 3), round(fx1, 3), round(fy1, 3)]

    return {
        "outer_padding": outer_pad,
        "framed_page": framed,
        "border_detected": border_detected,
        "dpi": dpi,
        "ink_area_ratio": float(ink.mean()),
    }


def estimate_image_bytes(doc: fitz.Document) -> dict[str, int]:
    """Rough image payload from XObject streams (deduped by xref)."""
    seen: set[int] = set()
    total = 0
    count = 0
    for page in doc:
        for img in page.get_images(full=True):
            xref = int(img[0])
            if xref in seen:
                continue
            seen.add(xref)
            count += 1
            try:
                total += len(doc.xref_stream(xref) or b"")
            except Exception:
                pass
    return {"image_xobjects": count, "image_stream_bytes": total}
