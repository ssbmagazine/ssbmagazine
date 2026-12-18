#!/usr/bin/env python3
"""Web compression for trimmed magazine PDFs.

Structural cleanup only (deflate / garbage / optional qpdf).

Do NOT rewrite image XObjects in-place — that blackened photo pages
(CMYK / soft-mask / filter mismatch) in early pipeline runs.
True image downsampling needs a safer page-rebuild path later.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IN = ROOT / "public" / "issues-web"
STATS = Path(__file__).parent / "output" / "compress_stats.json"


def run_qpdf(src: Path, dest: Path) -> bool:
    qpdf = shutil.which("qpdf")
    if not qpdf:
        return False
    try:
        subprocess.run(
            [
                qpdf,
                "--object-streams=generate",
                "--compress-streams=y",
                "--recompress-flate",
                str(src),
                str(dest),
            ],
            check=True,
            capture_output=True,
        )
        return True
    except subprocess.CalledProcessError:
        return False


def compress_one(src: Path, dest: Path) -> dict:
    mb_in = src.stat().st_size / (1024 * 1024)
    dest.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        stage = tmp_path / "stage.pdf"
        doc = fitz.open(src)
        doc.save(stage, garbage=4, deflate=True, clean=True)
        doc.close()

        qpdf_out = tmp_path / "qpdf.pdf"
        used_qpdf = run_qpdf(stage, qpdf_out)
        final = qpdf_out if used_qpdf else stage

        if final.stat().st_size <= src.stat().st_size:
            shutil.copy2(final, dest)
            kept_original = False
        else:
            shutil.copy2(src, dest)
            kept_original = True
            used_qpdf = False

    mb_out = dest.stat().st_size / (1024 * 1024)
    return {
        "src": str(src),
        "dest": str(dest),
        "mb_in": round(mb_in, 3),
        "mb_out": round(mb_out, 3),
        "ratio": round(mb_out / mb_in, 3) if mb_in else 0,
        "qpdf": used_qpdf,
        "kept_original": kept_original,
        "images_recompressed": 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in-root", type=Path, default=DEFAULT_IN)
    ap.add_argument("--out-root", type=Path, default=None)
    ap.add_argument("--year", type=int, action="append")
    ap.add_argument("--limit", type=int, default=0)
    # Kept for CLI compatibility with process_batch; ignored.
    ap.add_argument("--jpeg-quality", type=int, default=85)
    ap.add_argument("--max-dpi", type=float, default=180.0)
    ap.add_argument("--only-if-mb-above", type=float, default=2.0)
    args = ap.parse_args()

    out_root = args.out_root or args.in_root
    paths: list[Path] = []
    for year_dir in sorted(args.in_root.iterdir()):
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

    stats = []
    for src in paths:
        rel = src.relative_to(args.in_root)
        print(f"compress {rel} …", flush=True)
        if out_root.resolve() == args.in_root.resolve():
            tmp_dest = src.with_suffix(".web.tmp.pdf")
            info = compress_one(src, tmp_dest)
            tmp_dest.replace(src)
            info["dest"] = str(src)
        else:
            info = compress_one(src, out_root / rel)
        stats.append(info)
        print(
            f"  {info['mb_in']:.2f} -> {info['mb_out']:.2f} MB "
            f"(qpdf={info['qpdf']}, kept_original={info['kept_original']})"
        )

    STATS.parent.mkdir(parents=True, exist_ok=True)
    STATS.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    if stats:
        total_in = sum(s["mb_in"] for s in stats)
        total_out = sum(s["mb_out"] for s in stats)
        pct = (total_out / total_in) if total_in else 0
        print(f"Total {total_in:.1f} -> {total_out:.1f} MB ({pct:.0%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
