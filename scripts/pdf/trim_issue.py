#!/usr/bin/env python3
"""Trim outer bleed/margins from magazine PDFs using ink-framed bbox + era profiles.

Masters are never overwritten. Output goes to public/issues-web/ by default.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry import detect_geometry, size_family

ROOT = Path(__file__).resolve().parents[2]
PROFILES = json.loads((Path(__file__).parent / "profiles.json").read_text(encoding="utf-8"))
DEFAULT_IN = ROOT / "public" / "issues"
DEFAULT_OUT = ROOT / "public" / "issues-web"
PREVIEW_DIR = Path(__file__).parent / "output" / "trim_previews"
REVIEW_PATH = Path(__file__).parent / "output" / "review_queue.json"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def compute_trim_pads(
    pads_list: list[dict],
    profile: dict,
) -> tuple[dict[str, float], list[str]]:
    """Median pads across sampled pages, capped by profile."""
    flags: list[str] = []
    if not pads_list:
        return (
            {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0},
            ["no_pads"],
        )

    med = {
        side: statistics.median([p[f"{side}_pt"] for p in pads_list])
        for side in ("left", "top", "right", "bottom")
    }
    max_trim = float(profile["max_trim_side_pt"])
    min_keep = float(profile["min_keep_pad_pt"])
    min_to_trim = float(profile["min_pad_to_trim_pt"])
    asym = float(profile["pad_asymmetry_warn_pt"])

    sides = list(med.values())
    if max(sides) - min(sides) > asym:
        flags.append("asymmetric_pads")

    # Symmetric for screen: use min of opposing sides so we don't cut into content
    # on the tighter edge, then apply min of L/R and of T/B.
    lr = min(med["left"], med["right"])
    tb = min(med["top"], med["bottom"])
    trim_lr = clamp(lr - min_keep, 0.0, max_trim)
    trim_tb = clamp(tb - min_keep, 0.0, max_trim)
    if trim_lr < min_to_trim:
        trim_lr = 0.0
    if trim_tb < min_to_trim:
        trim_tb = 0.0

    return (
        {"left": trim_lr, "top": trim_tb, "right": trim_lr, "bottom": trim_tb},
        flags,
    )


def pick_profile(year: int, family: str, mb: float, override: str | None) -> dict:
    if override:
        return PROFILES[override]
    if family == "canva_frame":
        key = "canva_frame"
    elif family == "letter":
        key = "letter"
    elif family == "custom":
        key = "custom"
    elif year >= 2022 or mb >= 8:
        key = "a4_modern"
    else:
        key = "a4_legacy"
    return PROFILES[key]


def collect_page_pads(doc: fitz.Document, dpi: float, pages: list[int] | None) -> list[dict]:
    indexes = pages if pages is not None else list(range(doc.page_count))
    # For full docs, sample first/mid/last + every 5th for stability
    if pages is None and doc.page_count > 6:
        indexes = sorted(
            {0, doc.page_count // 2, doc.page_count - 1}
            | set(range(0, doc.page_count, max(1, doc.page_count // 6)))
        )
    pads: list[dict] = []
    for idx in indexes:
        geom = detect_geometry(doc[idx], dpi=dpi)
        if geom:
            pads.append(geom["outer_padding"])
    return pads


def trim_document(
    src: Path,
    dest: Path,
    profile: dict,
    dpi: float,
    preview: bool,
    page_filter: list[int] | None,
) -> dict:
    mb_in = src.stat().st_size / (1024 * 1024)
    doc = fitz.open(src)
    try:
        family = size_family(doc[0].rect.width, doc[0].rect.height)
        pads = collect_page_pads(doc, dpi, page_filter)
        trim, flags = compute_trim_pads(pads, profile)

        # Per-page clip rect in source coords
        out = fitz.open()
        removed_ratios: list[float] = []
        for i in range(doc.page_count):
            page = doc[i]
            r = page.rect
            clip = fitz.Rect(
                r.x0 + trim["left"],
                r.y0 + trim["top"],
                r.x1 - trim["right"],
                r.y1 - trim["bottom"],
            )
            if clip.width < 50 or clip.height < 50:
                flags.append(f"tiny_clip_p{i + 1}")
                clip = r
            removed = 1.0 - (clip.width * clip.height) / (r.width * r.height)
            removed_ratios.append(removed)
            if removed > 0.35:
                flags.append(f"aggressive_p{i + 1}")

            # True trim: new MediaBox IS the clipped content. Do not paste back
            # onto the original paper size (that reintroduces the white bleed).
            if profile.get("normalize_to_canonical") and profile.get("canonical_media"):
                cw, ch = profile["canonical_media"]
                # Only normalize when the clipped page is already near the
                # canonical *framed* size (same family). Never expand onto a
                # larger sheet than the clip — that undoes the trim.
                if clip.width >= cw - 2 and clip.height >= ch - 2:
                    scale = min(cw / clip.width, ch / clip.height)
                    tw, th = clip.width * scale, clip.height * scale
                    dest_rect = fitz.Rect(
                        (cw - tw) / 2,
                        (ch - th) / 2,
                        (cw + tw) / 2,
                        (ch + th) / 2,
                    )
                    new_page = out.new_page(width=cw, height=ch)
                    new_page.show_pdf_page(dest_rect, doc, i, clip=clip)
                else:
                    new_page = out.new_page(width=clip.width, height=clip.height)
                    new_page.show_pdf_page(new_page.rect, doc, i, clip=clip)
            else:
                new_page = out.new_page(width=clip.width, height=clip.height)
                new_page.show_pdf_page(new_page.rect, doc, i, clip=clip)

            if preview and i in {0, doc.page_count // 2, doc.page_count - 1}:
                PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
                stem = f"{src.parent.name}_{src.stem}_p{i + 1}"
                # before
                pix_b = page.get_pixmap(matrix=fitz.Matrix(0.35, 0.35), alpha=False)
                pix_b.save(PREVIEW_DIR / f"{stem}_before.png")
                # after (from new page)
                pix_a = new_page.get_pixmap(matrix=fitz.Matrix(0.35, 0.35), alpha=False)
                pix_a.save(PREVIEW_DIR / f"{stem}_after.png")

        dest.parent.mkdir(parents=True, exist_ok=True)
        out.save(dest, garbage=3, deflate=True, clean=True)
        out.close()
        mb_out = dest.stat().st_size / (1024 * 1024)
        hard_flags = [f for f in flags if f.startswith(("tiny_", "aggressive_", "no_"))]
        return {
            "src": str(src),
            "dest": str(dest),
            "profile": profile["id"],
            "size_family": family,
            "trim_pt": {k: round(v, 3) for k, v in trim.items()},
            "mb_in": round(mb_in, 3),
            "mb_out": round(mb_out, 3),
            "avg_area_removed": round(statistics.mean(removed_ratios), 4) if removed_ratios else 0,
            "flags": sorted(set(flags)),
            "needs_review": bool(hard_flags),
        }
    finally:
        doc.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdfs", nargs="*", type=Path, help="PDF paths (default: from --year)")
    ap.add_argument("--issues", type=Path, default=DEFAULT_IN)
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--year", type=int, action="append")
    ap.add_argument("--profile", choices=list(PROFILES.keys()))
    ap.add_argument("--dpi", type=float, default=120.0)
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    paths: list[Path] = list(args.pdfs)
    if not paths:
        for year_dir in sorted(args.issues.iterdir()):
            if not year_dir.is_dir():
                continue
            try:
                year = int(year_dir.name)
            except ValueError:
                continue
            if args.year and year not in args.year:
                continue
            paths.extend(sorted(year_dir.glob("*.pdf")))
    if args.limit:
        paths = paths[: args.limit]

    results = []
    review = []
    for src in paths:
        year = int(src.parent.name) if src.parent.name.isdigit() else 0
        mb = src.stat().st_size / (1024 * 1024)
        doc = fitz.open(src)
        family = size_family(doc[0].rect.width, doc[0].rect.height)
        doc.close()
        profile = pick_profile(year, family, mb, args.profile)
        rel = src.relative_to(args.issues)
        dest = args.out_root / rel
        print(f"trim {rel} [{profile['id']}] …", flush=True)
        info = trim_document(src, dest, profile, args.dpi, args.preview, None)
        results.append(info)
        if info["needs_review"]:
            review.append(info)
        print(
            f"  {info['mb_in']:.2f} -> {info['mb_out']:.2f} MB  "
            f"trim={info['trim_pt']} flags={info['flags']}"
        )

    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    REVIEW_PATH.write_text(json.dumps(review, indent=2), encoding="utf-8")
    summary_path = Path(__file__).parent / "output" / "trim_summary.json"
    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"Done {len(results)} files; review queue {len(review)} → {REVIEW_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
