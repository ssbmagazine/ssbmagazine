#!/usr/bin/env python3
"""Audit public/issues PDFs: size family, pads, images, era profile suggestion."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry import detect_geometry, estimate_image_bytes, paper_name, size_family

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ISSUES = ROOT / "public" / "issues"
DEFAULT_OUT = Path(__file__).resolve().parent / "output" / "audit.json"
PROFILES_PATH = Path(__file__).resolve().parent / "profiles.json"


def load_profiles() -> dict:
    return json.loads(PROFILES_PATH.read_text(encoding="utf-8"))


def suggest_profile(year: int, family: str, mb: float) -> str:
    if family == "canva_frame":
        return "canva_frame"
    if family == "letter":
        return "letter"
    if family == "custom":
        return "custom"
    if year >= 2022 or mb >= 8:
        return "a4_modern"
    return "a4_legacy"


def sample_page_indexes(n: int) -> list[int]:
    if n <= 0:
        return []
    if n == 1:
        return [0]
    return sorted({0, n // 2, n - 1})


def audit_pdf(path: Path, year: int, dpi: float) -> dict:
    size_b = path.stat().st_size
    mb = round(size_b / (1024 * 1024), 3)
    doc = fitz.open(path)
    try:
        page0 = doc[0]
        w, h = page0.rect.width, page0.rect.height
        family = size_family(w, h)
        imgs = estimate_image_bytes(doc)
        sample_pads: list[dict] = []
        flags: list[str] = []
        page_samples: list[dict] = []

        for idx in sample_page_indexes(doc.page_count):
            page = doc[idx]
            geom = detect_geometry(page, dpi=dpi)
            entry: dict = {"page": idx + 1}
            if geom is None:
                entry["blank"] = True
                flags.append(f"blank_p{idx + 1}")
            else:
                entry["blank"] = False
                entry["outer_padding"] = geom["outer_padding"]
                entry["framed_bbox_pt"] = geom["framed_page"]["bbox_pt"]
                entry["framed_size_pt"] = [
                    geom["framed_page"]["width_pt"],
                    geom["framed_page"]["height_pt"],
                ]
                entry["border_detected"] = geom["border_detected"]
                sample_pads.append(geom["outer_padding"])
                sides = [
                    geom["outer_padding"]["left_pt"],
                    geom["outer_padding"]["right_pt"],
                    geom["outer_padding"]["top_pt"],
                    geom["outer_padding"]["bottom_pt"],
                ]
                if max(sides) - min(sides) > 18:
                    flags.append(f"asymmetric_p{idx + 1}")
            page_samples.append(entry)

        median_pad = None
        if sample_pads:
            median_pad = {
                side: round(
                    statistics.median([p[f"{side}_pt"] for p in sample_pads]),
                    3,
                )
                for side in ("left", "top", "right", "bottom")
            }

        rel = path.relative_to(ROOT / "public").as_posix()
        return {
            "path": rel,
            "abs_path": str(path),
            "year": year,
            "slug": path.stem,
            "bytes": size_b,
            "mb": mb,
            "page_count": doc.page_count,
            "media_box_pt": [round(w, 2), round(h, 2)],
            "paper_name": paper_name(w, h),
            "size_family": family,
            "profile": suggest_profile(year, family, mb),
            "images": imgs,
            "median_outer_pad_pt": median_pad,
            "page_samples": page_samples,
            "flags": sorted(set(flags)),
        }
    finally:
        doc.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--issues", type=Path, default=DEFAULT_ISSUES)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dpi", type=float, default=120.0)
    ap.add_argument("--year", type=int, action="append", default=None)
    args = ap.parse_args()

    issues_root: Path = args.issues
    if not issues_root.is_dir():
        print(f"Missing issues dir: {issues_root}", file=sys.stderr)
        return 1

    rows: list[dict] = []
    for year_dir in sorted(issues_root.iterdir()):
        if not year_dir.is_dir():
            continue
        try:
            year = int(year_dir.name)
        except ValueError:
            continue
        if args.year and year not in args.year:
            continue
        for pdf in sorted(year_dir.glob("*.pdf")):
            print(f"audit {pdf.relative_to(issues_root)} …", flush=True)
            try:
                rows.append(audit_pdf(pdf, year, args.dpi))
            except Exception as exc:
                rows.append(
                    {
                        "path": pdf.as_posix(),
                        "year": year,
                        "slug": pdf.stem,
                        "error": str(exc),
                    }
                )

    by_profile: dict[str, list[str]] = defaultdict(list)
    by_family: Counter[str] = Counter()
    total_mb = 0.0
    for row in rows:
        if "error" in row:
            continue
        by_profile[row["profile"]].append(row["path"])
        by_family[row["size_family"]] += 1
        total_mb += row["mb"]

    report = {
        "issues_root": str(issues_root),
        "count": len(rows),
        "total_mb": round(total_mb, 1),
        "size_family_counts": dict(by_family),
        "profile_counts": {k: len(v) for k, v in by_profile.items()},
        "profiles": load_profiles(),
        "issues": rows,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote {args.out} ({len(rows)} issues, {report['total_mb']} MB)")
    for prof, paths in sorted(by_profile.items()):
        print(f"  {prof}: {len(paths)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
