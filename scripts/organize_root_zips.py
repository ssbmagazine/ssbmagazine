#!/usr/bin/env python3
"""
Extract root-level magazine ZIP drops and place PDFs using project conventions:

  public/issues/YYYY/MM.pdf              — masters (raw archive copies)
  public/issues-web/                     — processed web copies (left alone here)
  _mls_duplicates/YYYY-MM/               — alternate / duplicate PDFs
  public/resources/from-mls/title-covers — title / cover-only PDFs
  _mls_extract/<zip-slug>/               — raw unzip staging (gitignored)

Does not overwrite an existing master; extra copies go to duplicates.

Usage:
  python scripts/organize_root_zips.py
  python scripts/organize_root_zips.py --zip bv2008allpdfcopies.zip
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[1]
EXTRACT_ROOT = ROOT / "_mls_extract"
ISSUES_DIR = ROOT / "public" / "issues"
DUPS_DIR = ROOT / "_mls_duplicates"
TITLE_DIR = ROOT / "public" / "resources" / "from-mls" / "title-covers"

MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

DEFAULT_ZIPS = [
    "2006julytodecpdfbvmagazines.zip",
    "2006pdftitlepageofjan2006andjanfebmarchapril.zip",
    "2007 B V ALL PDF  FILEES.zip",
    "bv2008allpdfcopies.zip",
]


@dataclass
class PdfItem:
    src: Path
    name: str
    size: int
    pages: int | None
    year: int | None
    month: int | None
    titleish: bool
    score: float


def slugify_zip(name: str) -> str:
    stem = Path(name).stem
    slug = re.sub(r"[^\w.\-]+", "_", stem).strip("_")
    return slug[:80] or "zip"


def normalize_name(name: str) -> str:
    n = name.lower()
    # Typo in 2007 drop: FEB 20007.pdf
    n = n.replace("20007", "2007")
    return n


def parse_year_month(name: str) -> tuple[int | None, int | None]:
    n = normalize_name(name).replace(".pdf", "")
    year = None
    years = re.findall(r"(20[0-2]\d)", n)
    for y in years:
        yi = int(y)
        if 2002 <= yi <= 2026:
            year = yi
    month = None
    for key, num in sorted(MONTHS.items(), key=lambda x: -len(x[0])):
        if re.search(rf"(?:^|[^a-z]){re.escape(key)}(?:[^a-z]|$)", n):
            month = num
            break
    return year, month


def is_titleish(name: str, pages: int | None) -> bool:
    n = normalize_name(name)
    if re.search(r"\btitle\b|\btitles\b|balavikas_title|cover pages|titlepage", n):
        return True
    if pages is not None and 0 < pages <= 4:
        return True
    return False


def score_item(name: str, size: int, pages: int | None, titleish: bool) -> float:
    n = normalize_name(name)
    s = 0.0
    if "final" in n:
        s += 40
    if "web" in n:
        s += 25
    if "print" in n:
        s += 15
    if "colour" in n or "color" in n:
        s += 20
    if "proof" in n:
        s += 10
    if titleish:
        s -= 80
    if pages is not None:
        s += min(40, pages)
    s += min(20, size / (500 * 1024))
    return s


def page_count(path: Path) -> int | None:
    try:
        doc = fitz.open(path)
        n = doc.page_count
        doc.close()
        return n
    except Exception:
        return None


def safe_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.resolve() == src.resolve():
        return
    shutil.copy2(src, dest)


def extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    marker = dest_dir / ".extracted"
    if marker.is_file() and any(dest_dir.rglob("*.pdf")):
        return dest_dir
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest_dir)
    marker.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    return dest_dir


def collect_pdfs(extract_dirs: list[Path]) -> list[PdfItem]:
    items: list[PdfItem] = []
    for d in extract_dirs:
        for pdf in d.rglob("*.pdf"):
            if pdf.name.startswith("."):
                continue
            pages = page_count(pdf)
            year, month = parse_year_month(pdf.name)
            titleish = is_titleish(pdf.name, pages)
            size = pdf.stat().st_size
            items.append(
                PdfItem(
                    src=pdf,
                    name=pdf.name,
                    size=size,
                    pages=pages,
                    year=year,
                    month=month,
                    titleish=titleish,
                    score=score_item(pdf.name, size, pages, titleish),
                )
            )
    return items


def existing_issue(year: int, month: int) -> bool:
    return (ISSUES_DIR / str(year) / f"{month:02d}.pdf").is_file()


def organize(items: list[PdfItem]) -> dict:
    report: dict = {
        "installed": [],
        "titles": [],
        "duplicates": [],
        "skipped_existing": [],
        "skipped_coverish": [],
        "unparsed": [],
    }

    editions: dict[str, list[PdfItem]] = defaultdict(list)
    titles: list[PdfItem] = []

    for item in items:
        if item.titleish:
            titles.append(item)
            continue
        if not item.year or not item.month:
            report["unparsed"].append(
                {"name": item.name, "pages": item.pages, "year": item.year, "month": item.month}
            )
            continue
        key = f"{item.year}-{item.month:02d}"
        editions[key].append(item)

    for key, group in sorted(editions.items()):
        year_s, month_s = key.split("-")
        year, month = int(year_s), int(month_s)
        ranked = sorted(group, key=lambda x: (-x.score, -(x.pages or 0), -x.size))
        primary = ranked[0]

        if len(ranked) > 1:
            folder = DUPS_DIR / key
            folder.mkdir(parents=True, exist_ok=True)
            for i, item in enumerate(ranked, start=1):
                safe_name = re.sub(r"[^\w.\-]+", "_", item.name)
                dest = folder / f"{key}_{i}__{safe_name}"
                safe_copy(item.src, dest)
            report["duplicates"].append(
                {"key": key, "count": len(ranked), "primary": primary.name}
            )

        dest = ISSUES_DIR / year_s / f"{month_s}.pdf"
        if existing_issue(year, month):
            # Keep master; stash this drop's primary as a duplicate copy for comparison
            folder = DUPS_DIR / key
            folder.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r"[^\w.\-]+", "_", primary.name)
            safe_copy(primary.src, folder / f"{key}_incoming__{safe_name}")
            report["skipped_existing"].append(
                {"key": key, "name": primary.name, "pages": primary.pages}
            )
            continue

        if primary.pages is not None and primary.pages <= 4:
            titles.append(primary)
            report["skipped_coverish"].append(
                {"key": key, "name": primary.name, "pages": primary.pages}
            )
            continue

        safe_copy(primary.src, dest)
        report["installed"].append(
            {
                "key": key,
                "from": primary.name,
                "pages": primary.pages,
                "sizeKB": round(primary.size / 1024),
            }
        )

    # Title / cover PDFs
    TITLE_DIR.mkdir(parents=True, exist_ok=True)
    title_by_key: dict[str, PdfItem] = {}
    for t in titles:
        stem = re.sub(r"[^\w.\-]+", "_", Path(t.name).stem)
        if t.year and t.month:
            key = f"{t.year}-{t.month:02d}"
        elif t.year:
            key = f"misc-{t.year}-{stem[:40]}"
        else:
            key = f"misc-{stem[:50]}"
        prev = title_by_key.get(key)
        if prev is None or t.size > prev.size:
            title_by_key[key] = t

    for key, t in sorted(title_by_key.items()):
        if key.startswith("misc-"):
            dest_name = f"{key}.pdf"
        else:
            dest_name = f"{key}-title.pdf"
        dest = TITLE_DIR / dest_name
        safe_copy(t.src, dest)
        report["titles"].append(
            {"key": key, "dest": dest_name, "from": t.name, "pages": t.pages}
        )

    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--zip",
        action="append",
        dest="zips",
        help="Zip filename in project root (repeatable). Default: known 2006–2008 drops.",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    names = args.zips or DEFAULT_ZIPS
    extract_dirs: list[Path] = []
    for name in names:
        zip_path = ROOT / name
        if not zip_path.is_file():
            print(f"SKIP missing zip: {name}")
            continue
        dest = EXTRACT_ROOT / slugify_zip(name)
        print(f"Extracting {name} -> {dest.relative_to(ROOT)}")
        if not args.dry_run:
            extract_zip(zip_path, dest)
        extract_dirs.append(dest)

    if not extract_dirs:
        print("No zips to process.")
        return 1

    items = collect_pdfs(extract_dirs)
    print(f"Found {len(items)} PDF(s) in extract folders")
    if args.dry_run:
        for it in items:
            print(
                f"  {it.name}: year={it.year} month={it.month} "
                f"pages={it.pages} titleish={it.titleish} score={it.score:.1f}"
            )
        return 0

    report = organize(items)
    out = EXTRACT_ROOT / "_organize-root-zips-report.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "installed": len(report["installed"]),
                "titles": len(report["titles"]),
                "dup_groups": len(report["duplicates"]),
                "skipped_existing": len(report["skipped_existing"]),
                "skipped_coverish": len(report["skipped_coverish"]),
                "unparsed": len(report["unparsed"]),
            },
            indent=2,
        )
    )
    print("--- installed ---")
    for a in report["installed"]:
        print(a["key"], f"{a['pages']}p", f"{a['sizeKB']}KB", a["from"])
    print("--- titles ---")
    for a in report["titles"]:
        print(a["dest"], f"{a['pages']}p", a["from"])
    if report["unparsed"]:
        print("--- unparsed ---")
        for u in report["unparsed"]:
            print(u)
    print(f"Report: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
