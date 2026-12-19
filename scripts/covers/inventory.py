"""Find every file that could hold a front cover, and check sources.json against it.

Looks through the archive sources and the photo/cover folders for images and
short PDFs (title pages, printer sheets), groups byte-identical duplicates,
reads any printed month line from live text, and reports which candidates are
not yet curated in sources.json. Read-only; writes output/inventory.json.

    python scripts/covers/inventory.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyse import MONTH_RE, live_lines  # noqa: E402
from config import DATA, MONTH_VARIANTS, OUTPUT, PACKAGE, SHEET_SIZE, SOURCES_JSON, rel  # noqa: E402

ROOTS = [DATA / "sources", PACKAGE / "04_Photos_Screenshots_and_Covers"]
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
MAX_PAGES = 4  # title pages and printer sheets; full editions are longer


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pdf_facts(path: Path) -> dict | None:
    try:
        doc = pymupdf.open(path)
    except Exception:  # noqa: BLE001 - unreadable files are listed as such
        return {"error": "unreadable"}
    if doc.page_count > MAX_PAGES:
        doc.close()
        return None
    pages = []
    for page in doc:
        size = (round(page.rect.width), round(page.rect.height))
        months = []
        for ln in live_lines(page, page.rect):
            m = MONTH_RE.search(ln["decoded"].replace(" ", ""))
            if m:
                months.append({"text": f"{m.group(1)} {m.group(2)}", "month": MONTH_VARIANTS[m.group(1)],
                               "year": int(m.group(2)), "size": ln["size"]})
        pages.append({"size": list(size), "sheet": size == SHEET_SIZE, "images": len(page.get_image_info()),
                      "months": months})
    doc.close()
    return {"pages": pages}


def main() -> None:
    curated = defaultdict(list)
    data = json.loads(SOURCES_JSON.read_text(encoding="utf-8"))
    for s in data["sources"]:
        for f in [s["file"], *s.get("alt_files", [])]:
            curated[f.split(" (page")[0]].append(s["id"])
    for r in data.get("references", []):
        curated[r["file"]].append("reference")

    files = []
    for root in ROOTS:
        for path in sorted(root.rglob("*")):
            ext = path.suffix.lower()
            if not path.is_file() or path.name.startswith("."):
                continue
            if ext in IMAGE_EXT:
                files.append((path, "image", None))
            elif ext == ".pdf":
                facts = pdf_facts(path)
                if facts is not None:
                    files.append((path, "pdf", facts))

    groups = defaultdict(list)
    for path, kind, facts in files:
        groups[md5(path)].append((path, kind, facts))

    out = []
    for digest, items in sorted(groups.items(), key=lambda kv: rel(kv[1][0][0])):
        paths = [rel(p) for p, _k, _f in items]
        ids = sorted({i for p in paths for i in curated.get(p, [])})
        out.append({"md5": digest, "kind": items[0][1], "files": paths, "curated_as": ids,
                    "pdf": items[0][2]})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "inventory.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    missing = [f for f in curated if not (PACKAGE / f).exists()]
    print(f"{len(files)} candidate files, {len(out)} distinct; {sum(1 for o in out if o['curated_as'])} curated")
    if missing:
        print("sources.json paths that do not exist:", *missing, sep="\n  ")
    print("uncurated PDFs that print a month:")
    for o in out:
        if o["kind"] == "pdf" and not o["curated_as"] and o["pdf"] and o["pdf"].get("pages"):
            months = sorted({m["text"] for p in o["pdf"]["pages"] for m in p["months"] if m["size"] >= 20})
            if months:
                print(f"  {', '.join(months):<32} {o['files'][0]}")


if __name__ == "__main__":
    main()
