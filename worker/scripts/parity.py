#!/usr/bin/env python3
"""Compare the Worker's /api/search with the Python search on the same data.

Runs ~20 Telugu queries through SSBMDatabase.search_catalog / search_articles
(ssbm-extraction-index-search/db_manager.py, opened read-only) and through a
local `wrangler dev`, then compares the ordered results.

For a like-for-like comparison the local D1 must hold an export of the same
database made with --unsafe-include-all-authors --keep-bylines
--keep-source-ids (the public export leaves author entries out, removes
bylines and names, and uses opaque article ids, so it differs on purpose).
Such an export contains children's names: load it only into a separate
local state directory, never into a deployed database (load-d1.mjs refuses
it for --remote), and delete it afterwards. This script prints edition ids,
counts and short hashes only: source article ids are built from titles and
catalogue text can hold names, so neither is printed.

  S=/tmp/ssbm-parity
  python scripts/export_d1.py DB --out $S/export --unsafe-include-all-authors --keep-bylines --keep-source-ids
  node scripts/load-d1.mjs --dir $S/export --persist-to $S/state
  npx wrangler dev --port 8788 --persist-to $S/state --var DEBUG_METRICS:true --var SEARCH_CACHE_SECONDS:0
  python scripts/parity.py DB --worker http://127.0.0.1:8788
  rm -rf $S

Intended differences are counted separately, not as failures: a substring
query made only of words under 3 letters finds nothing in Python (the
trigram index cannot match it), while the Worker answers it from the word
index as word beginnings (notice "short_terms"). Exact-word full-text
results are expected to rank differently (the Worker's word index has no
author column, and bm25 depends on row length); they are reported but do
not fail the run. Exit status 1 means a difference anywhere else.

Local wrangler dev passes the CF-Connecting-IP request header through, so the
script sends a different one per request to stay under the local rate limit
(at the Cloudflare edge that header is set by Cloudflare and cannot be forged).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sqlite3
import statistics
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_SEARCH_REPO = Path(__file__).resolve().parents[3] / "ssbm-extraction-index-search"

QUERIES = [
    "స్వామి",
    "ప్రేమ",
    "సాయి",
    "సత్యం",
    "ధర్మం",
    "శాంతి",
    "భక్తి",
    "గురువు",
    "దేవుడు",
    "పిల్లలు",
    "బాలవికాస్",
    "సాయిమాట",
    "ప్రార్థన",
    "శ్లోకం",
    "భగవంతుడు",
    "తల్లి",
    "నీతి",
    "సేవ",
    "కథ",
    "స్వామి సందేశం",
    "సత్యం ధర్మం",
    "బాబా",
]

CASES = [
    {"mode": "catalog"},
    {"mode": "catalog", "exact": "1"},
    {"mode": "fulltext"},
    {"mode": "fulltext", "exact": "1"},
]
EXTRA = [
    ({"mode": "catalog", "scope": "2003"}, "స్వామి"),
    ({"mode": "catalog", "scope": "2000s", "kind": "heading"}, "స్వామి"),
    ({"mode": "catalog", "kind": "series"}, "సాయిమాట"),
    ({"mode": "catalog", "kind": "author"}, "బాబా"),
    ({"mode": "fulltext", "scope": "2004"}, "ప్రేమ"),
    ({"mode": "fulltext", "exact": "1", "scope": "2005"}, "సాయి"),
]


def load_db_class(search_repo: Path):
    spec = importlib.util.spec_from_file_location("_ssbm_db_manager", search_repo / "db_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SSBMDatabase


def python_results(db, q: str, case: dict, limit: int):
    scope = case.get("scope", "all")
    year_from = year_to = None
    if scope.endswith("s"):
        year_from, year_to = int(scope[:4]), int(scope[:4]) + 9
    elif scope != "all":
        year_from = year_to = int(scope)
    exact = case.get("exact") == "1"
    if case["mode"] == "fulltext":
        rows = db.search_articles(query_str=q, limit=limit, exact=exact, year_from=year_from, year_to=year_to)
        return [(r["edition_id"], r["article_id"]) for r in rows]
    rows = db.search_catalog(q, kind=case.get("kind"), exact=exact, limit=limit, year_from=year_from, year_to=year_to)
    return [(r["edition_id"], r["kind"], (r["text"] or "").strip(), r["page"]) for r in rows]


def worker_results(base: str, q: str, case: dict, limit: int, n: int):
    params = {"q": q, "limit": str(limit), **case}
    req = urllib.request.Request(
        f"{base}/api/search?{urllib.parse.urlencode(params)}",
        headers={"CF-Connecting-IP": f"198.18.{n // 250}.{n % 250 + 1}", "Sec-Fetch-Site": "same-origin"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    rows_read = (body.get("debug") or {}).get("rowsRead")
    if case["mode"] == "fulltext":
        return [(h["edition"]["id"], h["article"]["id"]) for h in body["results"]], rows_read, body
    return [(h["edition"]["id"], h["kind"], (h["text"] or "").strip(), h["page"]) for h in body["results"]], rows_read, body


def short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def describe(item) -> str:
    if len(item) == 2:
        return f"{item[0]}/article#{short_hash(item[1])}"
    edition, kind, text, page = item
    return f"{edition}/{kind}/p{page}/#{short_hash(text)}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("database", help="the ssbm_archive.db the parity export was made from")
    ap.add_argument("--worker", default="http://127.0.0.1:8788")
    ap.add_argument("--search-repo", default=str(DEFAULT_SEARCH_REPO))
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()

    SSBMDatabase = load_db_class(Path(args.search_repo))
    db = SSBMDatabase.__new__(SSBMDatabase)  # skip __init__: it would write schema
    db.conn = sqlite3.connect(f"file:{Path(args.database).resolve()}?mode=ro", uri=True)

    cases = [(case, q) for q in QUERIES for case in CASES] + EXTRA
    exact = same_set = differ = intended = ranked = 0
    rows_read: dict[str, list[int]] = {}
    hits = 0
    for n, (case, q) in enumerate(cases):
        py = python_results(db, q, case, args.limit)
        wk, rr, body = worker_results(args.worker, q, case, args.limit, n)
        label = case["mode"] + ("+exact" if case.get("exact") else "")
        if rr is not None:
            rows_read.setdefault(label, []).append(rr)
        hits += len(py)
        if py == wk:
            exact += 1
            status = "same"
        elif not py and "short_terms" in (body.get("notices") or []):
            intended += 1
            print(f"[intended] q={q!r} {case}: python=0 worker={len(wk)} (short words as word beginnings)")
            continue
        elif sorted(py) == sorted(wk):
            same_set += 1
            status = "same set, order differs"
        elif case["mode"] == "fulltext" and case.get("exact") == "1":
            ranked += 1
            status = "different items (exact-word ranking, expected)"
        else:
            differ += 1
            status = "DIFFERENT"
        if status != "same":
            print(f"[{status}] q={q!r} {case}: python={len(py)} worker={len(wk)}")
            only_py = [describe(x) for x in py if x not in wk][:5]
            only_wk = [describe(x) for x in wk if x not in py][:5]
            if only_py:
                print(f"    only python: {only_py}")
            if only_wk:
                print(f"    only worker: {only_wk}")
            if status == "same set, order differs":
                for i, (a, b) in enumerate(zip(py, wk)):
                    if a != b:
                        print(f"    first order difference at #{i + 1}")
                        break
    db.conn.close()

    total = len(cases)
    print(f"\n{total} query/mode combinations, {hits} Python results compared")
    print(f"  identical (same items, same order): {exact}")
    print(f"  same items, different order:        {same_set}")
    print(f"  intended differences (short words): {intended}")
    print(f"  different items, exact-word text:   {ranked} (ranking; expected)")
    print(f"  different items, anything else:     {differ}")
    if rows_read:
        print("D1 rows read per query (local workerd figures):")
        for label, values in rows_read.items():
            print(f"  {label:16} median {statistics.median(values):>6.0f}  max {max(values):>6}  n={len(values)}")
    return 0 if differ == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
