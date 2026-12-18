#!/usr/bin/env python3
"""Batch: audit → trim → compress for selected years."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PY = sys.executable


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--year", type=int, action="append", required=True)
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--skip-audit", action="store_true")
    ap.add_argument("--skip-trim", action="store_true")
    ap.add_argument("--skip-compress", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    year_args: list[str] = []
    for y in args.year:
        year_args.extend(["--year", str(y)])

    if not args.skip_audit:
        run([PY, str(HERE / "audit_archive.py"), *year_args])

    if not args.skip_trim:
        trim_cmd = [PY, str(HERE / "trim_issue.py"), *year_args]
        if args.preview:
            trim_cmd.append("--preview")
        if args.limit:
            trim_cmd.extend(["--limit", str(args.limit)])
        run(trim_cmd)

    if not args.skip_compress:
        comp = [PY, str(HERE / "compress_web.py"), *year_args]
        if args.limit:
            comp.extend(["--limit", str(args.limit)])
        run(comp)

    # Write batch manifest
    web_root = ROOT / "public" / "issues-web"
    files = []
    for y in args.year:
        ydir = web_root / str(y)
        if not ydir.is_dir():
            continue
        for pdf in sorted(ydir.glob("*.pdf")):
            files.append(
                {
                    "path": f"issues/{y}/{pdf.name}",
                    "mb": round(pdf.stat().st_size / (1024 * 1024), 3),
                }
            )
    manifest = HERE / "output" / "batch_manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps({"years": args.year, "files": files}, indent=2),
        encoding="utf-8",
    )
    print(f"Manifest {manifest} ({len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
