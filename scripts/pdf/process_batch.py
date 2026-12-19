#!/usr/bin/env python3
"""Build web copies of edition PDFs: crop -> compress -> verify -> QA.

Reads the edition list from src/data/issues.json and the masters from
public/issues/ (never modified). Editions listed in jackets.json first get
their cover jacket added, or leading/trailing master pages left out
(jackets.py). Writes public/issues-web/YYYY/<slug>.pdf plus reports under
scripts/pdf/output/. Idempotent: an edition is skipped
when its web copy exists and nothing that affects it has changed (master
file, pipeline settings, its overrides); use --force to rebuild. An edition
last built with --no-qa is rebuilt by the next run without --no-qa, so its
QA and review images exist again.

Examples:
  python scripts/pdf/process_batch.py --all
  python scripts/pdf/process_batch.py --year 2006 --year 2007
  python scripts/pdf/process_batch.py --id 2026-01 --force
  python scripts/pdf/process_batch.py --id 2002-01 --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import autocrop  # noqa: E402
import compress_web  # noqa: E402
import jackets  # noqa: E402
import qa_sheets  # noqa: E402
import verify  # noqa: E402

ROOT = HERE.parents[1]
ISSUES_JSON = ROOT / "src" / "data" / "issues.json"
PUBLIC = ROOT / "public"
WEB_ROOT = PUBLIC / "issues-web"
OUT = HERE / "output"
EDITIONS_OUT = OUT / "editions"
QA_OUT = OUT / "qa"
OVERRIDES = HERE / "overrides.json"

PIPELINE_VERSION = "crop-compress-v2"
# Keep the compressed file only if it saves at least this share.
MIN_SAVING = 0.03
# Cropping must not move or change content: master-clip vs cropped page.
# Exact registration and text are required; the MAD bound is loose because
# MuPDF grid-fits images differently at fractional offsets.
CROP_CHECK_MAD = 12.0
ERAS = [
    ("2002-2005", 2002, 2005),
    ("2006-2008", 2006, 2008),
    ("2011-2014", 2011, 2014),
    ("2016", 2016, 2016),
    ("2020-2026", 2020, 2026),
]
INFO_FLAGS = {"content_at_page_edge", "blank", "cover_paper_size", "edge_marks_dropped", "sideways_text", "override"}
REVIEW_DIR = QA_OUT / "review"


def rel(path: Path) -> str:
    """Repository-relative path. Symlinks are not resolved, so a masters
    folder linked in from outside the repository still reports as
    public/issues/..."""
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return Path(os.path.relpath(path, ROOT)).as_posix()


def edition_title(it: dict) -> str:
    """Document title for the web copy, e.g. 'Sathya Sai Balavikas – January 2002 edition'."""
    name = (it.get("title") or {}).get("en") or it["id"]
    if it.get("type", "monthly") != "monthly" and str(it["year"]) not in name:
        name = f"{name} {it['year']}"
    return f"Sathya Sai Balavikas – {name} edition"


def load_editions() -> list[dict]:
    items = json.loads(ISSUES_JSON.read_text(encoding="utf-8"))
    out = []
    for it in items:
        master = PUBLIC / it["pdf"]
        out.append(
            {
                "id": it["id"],
                "year": int(it["year"]),
                "slug": it["slug"],
                "title": edition_title(it),
                "master": master,
                "web": WEB_ROOT / str(it["year"]) / f"{it['slug']}.pdf",
            }
        )
    return out


def load_overrides() -> dict:
    if not OVERRIDES.exists():
        return {}
    data = json.loads(OVERRIDES.read_text(encoding="utf-8"))
    return data.get("editions", {})


def _code_hash() -> str:
    h = hashlib.sha256()
    for name in ("autocrop.py", "compress_web.py", "verify.py", "process_batch.py", "jackets.py"):
        h.update((HERE / name).read_bytes())
    return h.hexdigest()[:16]


def fingerprint(ed: dict, override: dict, opts: dict) -> str:
    """Everything that affects the web copy. A different value means rebuild."""
    st = ed["master"].stat()
    payload = {
        "version": PIPELINE_VERSION,
        "code": _code_hash(),
        "crop": autocrop.PARAMS,
        "gs": compress_web.GS_SETTINGS,
        "tools": compress_web.tool_versions(),
        "verify": verify.THRESHOLDS,
        "min_saving": MIN_SAVING,
        "override": override,
        # A crop-only build (--skip-compress) must not count as up to date
        # for a normal run, and vice versa.
        "skip_compress": bool(opts.get("skip_compress") or override.get("skip_compress")),
        "title": ed["title"],
        "master": [st.st_size, st.st_mtime_ns],
    }
    if ed.get("jacket"):
        # The jackets.json entry and the cover files it cuts from.
        payload["jacket"] = jackets.fingerprint_payload(ed["jacket"])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _verify_crop(master: pymupdf.Document, plans: list, doc: pymupdf.Document, cache: dict) -> list[dict]:
    """Master clipped to each window vs the cropped page."""
    return [
        verify.compare_page(master[pl.index], pymupdf.Rect(pl.window), doc[pl.index], cache=cache) for pl in plans
    ]


def _verify_same(ref: pymupdf.Document, doc: pymupdf.Document, cache: dict) -> list[dict]:
    """Cropped page vs compressed page (identical geometry)."""
    return [verify.compare_page(ref[i], None, doc[i], cache=cache) for i in range(ref.page_count)]


def _summarise_checks(checks: list[dict]) -> dict:
    """mad_* = mean RGB difference outside text areas (see verify.py)."""
    mads = [c["mad_nontext"] for c in checks]
    worst = max(range(len(checks)), key=lambda i: mads[i]) if checks else -1
    return {
        "mad_mean": round(statistics.mean(mads), 3) if mads else 0,
        "mad_max": round(max(mads), 3) if mads else 0,
        "mad_text_max": round(max(c["mad_text"] for c in checks), 3) if checks else 0,
        "worst_page": worst + 1,
        "warn_pages": [i + 1 for i, c in enumerate(checks) if c["warn"]],
        "fail_pages": [i + 1 for i, c in enumerate(checks) if c["fail"]],
        "text_ok": all(c["text_ok"] for c in checks),
    }


def process_edition(ed: dict, override: dict, opts: dict) -> dict:
    """Runs in a worker process. Returns the edition record."""
    pymupdf.TOOLS.set_icc(True)
    t0 = time.time()
    master_path: Path = ed["master"]
    web_path: Path = ed["web"]
    fp = fingerprint(ed, override, opts)
    master = pymupdf.open(master_path)
    n_master = master.page_count

    # Jacket or trim (jackets.json): the assembled document, built in memory,
    # takes the master's place below; overrides are renumbered to match.
    assembled = None
    jacket_info = None
    if ed.get("jacket"):
        assembled, jacket_info = jackets.assemble(master, ed["id"], ed["jacket"])
        override = jackets.translate_override(override, ed["jacket"], jacket_info)
        master.close()
        master = pymupdf.open("pdf", assembled)
    n = master.page_count

    # 0. Reading orientation. The oriented copy (in memory) is the reference
    #    for everything below; the master file itself is never written.
    orient = autocrop.orient_document(master, override)
    oriented = None
    if orient["fixed"] or orient["rotated_by_override"]:
        oriented = master.tobytes()
        master.close()
        master = pymupdf.open("pdf", oriented)

    def open_source() -> pymupdf.Document:
        if oriented is not None:
            return pymupdf.open("pdf", oriented)
        if assembled is not None:
            return pymupdf.open("pdf", assembled)
        return pymupdf.open(master_path)

    infos = autocrop.analyse_document(master, override=override)
    plans, crop_summary = autocrop.plan_document(infos, override=override)
    page_flags: dict[int, list[str]] = {pl.index: list(pl.flags) for pl in plans}
    for i in orient["fixed"]:
        page_flags[i].append("orientation_fixed")
    for i in orient["reverted"]:
        page_flags[i].append("orientation_fix_reverted")
    for i in orient["sideways"]:
        page_flags[i].append("sideways_text")
    for i in orient["rotated_by_override"]:
        page_flags[i].append("override")
    orientation = {
        "fixed": {str(i + 1): fx for i, fx in sorted(orient["fixed"].items())},
        "reverted": [i + 1 for i in orient["reverted"]],
        "sideways": [i + 1 for i in orient["sideways"]],
        "rotated_by_override": {str(i + 1): r for i, r in sorted(orient["rotated_by_override"].items())},
    }

    if opts.get("dry_run"):
        return {
            "id": ed["id"],
            "dry_run": True,
            "crop": crop_summary,
            "orientation": orientation,
            "flags": _flag_index(page_flags),
        }

    cache: dict = {}  # master renders
    bytes_master = master_path.stat().st_size
    record: dict = {
        "id": ed["id"],
        "year": ed["year"],
        "slug": ed["slug"],
        "master": rel(master_path),
        "web": rel(web_path),
        "pages": n,
        "master_pages": n_master,
        "fingerprint": fp,
        "pipeline_version": PIPELINE_VERSION,
        "crop": crop_summary,
        "orientation": orientation,
        # Jacket/trim from jackets.json: page map, master pages kept, and the
        # offset (web page - master page) that goes into issues.json.
        "jacket": jacket_info,
        # False after a --no-qa build: the next normal run rebuilds this
        # edition so its QA and review images exist again (see main()).
        "qa": not opts.get("no_qa"),
    }
    with tempfile.TemporaryDirectory(prefix="ssbm-web-") as tmp_s:
        tmp = Path(tmp_s)
        cropped_path = tmp / "cropped.pdf"
        cdoc = open_source()
        skip_crop = bool(override.get("skip_crop"))
        if skip_crop:
            for pl in plans:
                p = master[pl.index]
                pl.window = (0.0, 0.0, p.rect.width, p.rect.height)
        autocrop.apply_plan(cdoc, plans)
        record["opi_removed"] = compress_web.clean_metadata(cdoc, ed["title"])
        cdoc.save(cropped_path, garbage=3, deflate=True)
        cdoc.close()
        cdoc = pymupdf.open(cropped_path)

        # 1. The crop itself must not change any pixel inside the window.
        crop_checks = _verify_crop(master, plans, cdoc, cache)
        bad_crop = [
            i
            for i, c in enumerate(crop_checks)
            if not c["size_ok"] or not c["text_ok"] or c["shift_px"] != [0, 0] or c["mad"] > CROP_CHECK_MAD
        ]
        if bad_crop:
            cdoc.close()
            cdoc = open_source()
            for pl in plans:
                if pl.index in bad_crop:
                    p = master[pl.index]
                    pl.window = (0.0, 0.0, p.rect.width, p.rect.height)
                    page_flags[pl.index].append("crop_check_failed")
            autocrop.apply_plan(cdoc, plans)
            compress_web.clean_metadata(cdoc, ed["title"])
            cdoc.save(cropped_path, garbage=3, deflate=True)
            cdoc.close()
            cdoc = pymupdf.open(cropped_path)
            crop_checks = _verify_crop(master, plans, cdoc, cache)
        record["crop_check"] = {
            "failed_pages": [i + 1 for i in bad_crop],
            "max_shift_px": max(max(abs(v) for v in c["shift_px"]) for c in crop_checks),
            "text_ok": all(c["text_ok"] for c in crop_checks),
            "size_ok": all(c["size_ok"] for c in crop_checks),
        }

        ccache: dict = {}  # cropped-page renders
        cropped_final = tmp / "cropped_final.pdf"
        if not compress_web.qpdf_finalize(cropped_path, cropped_final):
            shutil.copyfile(cropped_path, cropped_final)
        bytes_cropped = cropped_final.stat().st_size

        # 2. Compress, verify every page, fall back page by page.
        method = "cropped"
        chosen = cropped_final
        gs_info: dict = {}
        gs_checks: list[dict] = []
        skip_compress = opts.get("skip_compress") or override.get("skip_compress")
        if not skip_compress:
            gs_path = tmp / "gs.pdf"
            gs_info = compress_web.gs_compress(cropped_path, gs_path)
            if gs_info["ok"]:
                gdoc = pymupdf.open(gs_path)
                if gdoc.page_count != n:
                    gs_info["ok"] = False
                    gs_info["error"] = f"page count {gdoc.page_count} != {n}"
                else:
                    gs_checks = _verify_same(cdoc, gdoc, ccache)
                gdoc.close()
            if gs_info["ok"]:
                bad = [i for i, c in enumerate(gs_checks) if c["fail"]]
                candidate = gs_path
                method = "gs"
                if bad and len(bad) < n:
                    hdoc = pymupdf.open(gs_path)
                    for i in sorted(bad, reverse=True):
                        hdoc.delete_page(i)
                        hdoc.insert_pdf(cdoc, from_page=i, to_page=i, start_at=i)
                    candidate = tmp / "hybrid.pdf"
                    hdoc.save(candidate, garbage=3, deflate=True)
                    hdoc.close()
                    method = "gs+page_fallback"
                    for i in bad:
                        page_flags[i].append("compress_fallback")
                elif bad:
                    candidate = None
                    method = "cropped"
                    gs_info["rejected"] = "all pages failed verification"
                if candidate is not None:
                    gs_final = tmp / "gs_final.pdf"
                    if not compress_web.qpdf_finalize(candidate, gs_final):
                        shutil.copyfile(candidate, gs_final)
                    if gs_final.stat().st_size <= (1 - MIN_SAVING) * bytes_cropped:
                        chosen = gs_final
                    else:
                        method = "cropped"
                        gs_info["rejected"] = "no size gain"
                        for i in page_flags:
                            if "compress_fallback" in page_flags[i]:
                                page_flags[i].remove("compress_fallback")
            record["gs"] = {k: v for k, v in gs_info.items() if k != "first_messages"}
            if gs_info.get("first_messages"):
                record["gs"]["first_messages"] = gs_info["first_messages"]
            if gs_checks:
                record["gs_check"] = _summarise_checks(gs_checks)

        # 3. Final verification of exactly the file we publish (against the
        #    verified crop, so only compression differences show).
        fdoc = pymupdf.open(chosen)
        final_checks = _verify_same(cdoc, fdoc, ccache)
        fdoc.close()
        if any(c["fail"] for c in final_checks) and chosen != cropped_final:
            method = "cropped"
            chosen = cropped_final
            fdoc = pymupdf.open(chosen)
            final_checks = _verify_same(cdoc, fdoc, ccache)
            fdoc.close()
            record.setdefault("gs", {})["rejected"] = "final verification failed"
        for i, c in enumerate(final_checks):
            if c["fail"]:
                page_flags[i].append("final_check_failed")
            elif c["warn"]:
                page_flags[i].append("visual_diff_warn")
        record["verify"] = _summarise_checks(final_checks)
        record["method"] = method

        # Text that lies outside the crop window (stray glyphs).
        outside = {}
        for pl in plans:
            full = len(verify.page_text(master[pl.index]))
            kept = final_checks[pl.index]["text_chars"]
            if full - kept > 0:
                outside[pl.index] = full - kept
                if "override" not in pl.flags:  # expected when a person chose the window
                    page_flags[pl.index].append("text_outside_crop")
        record["text_chars_outside_crop"] = sum(outside.values())

        web_path.parent.mkdir(parents=True, exist_ok=True)
        part = web_path.with_name(f".{web_path.name}.part")
        shutil.copyfile(chosen, part)
        os.replace(part, web_path)
        bytes_web = web_path.stat().st_size
        cdoc.close()

    record["bytes"] = {"master": bytes_master, "cropped": bytes_cropped, "web": bytes_web}
    record["ratio"] = round(bytes_web / bytes_master, 4) if bytes_master else 0
    for pl in plans:
        pl.flags = sorted(set(page_flags[pl.index]))
    record["flags"] = _flag_index({pl.index: pl.flags for pl in plans})
    record["seconds"] = round(time.time() - t0, 1)
    record["generated"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    # Per-page detail.
    pages = []
    for info, pl, c in zip(infos, plans, final_checks):
        pages.append(
            {
                "page": pl.index + 1,
                "size_pt": [info.width, info.height],
                "rotation": info.rotation,
                "mode": pl.mode,
                "content": info.content,
                "window": pl.window,
                "padding": pl.padding,
                "template_window": pl.template_window,
                "suggestion": pl.proposal,
                "art": info.art,
                "art_fill": info.art_fill,
                "strays": len(info.strays),
                "stray_boxes": info.strays,
                "detached_boxes": info.detached,
                "noise": info.noise,
                "flags": pl.flags,
                "verify": {
                    k: c[k]
                    for k in ("mad", "mad_nontext", "mad_text", "channel_shift", "lum_drop", "darkened_px", "text_ok", "fail")
                },
                "text_chars_outside_crop": outside.get(pl.index, 0),
            }
        )
    # QA images from an earlier build no longer match the new web copy, so
    # they go in every build. A --no-qa build leaves none and records
    # qa: false; the next normal run rebuilds the edition with them.
    review_dir = REVIEW_DIR / ed["id"]
    if review_dir.exists():
        shutil.rmtree(review_dir)
    (QA_OUT / "editions" / f"{ed['id']}.jpg").unlink(missing_ok=True)
    if not opts.get("no_qa"):
        review_idx = [p["page"] - 1 for p in pages if _review_flags(p["flags"])]
        picks = qa_sheets.sample_pages(n, review_idx)
        qa_pages = [dict(p, index=p["page"] - 1, review_flags=sorted(_review_flags(p["flags"]))) for p in pages]
        wdoc = pymupdf.open(web_path)
        mb_m = bytes_master / 1e6
        mb_w = bytes_web / 1e6
        title = (
            f"{ed['id']}  {method}  {mb_m:.1f} MB -> {mb_w:.1f} MB  "
            f"window {crop_summary.get('window_pt')} pad {crop_summary.get('pad_pt')}pt  art {crop_summary.get('art_pages')}"
        )
        qa_sheets.edition_sheet(master, wdoc, qa_pages, picks, QA_OUT / "editions" / f"{ed['id']}.jpg", title)
        # Reading-resolution images of every page that needs a look.
        for i in review_idx:
            qa_sheets.review_image(master[i], wdoc[i], qa_pages[i], ed["id"], review_dir / f"p{i + 1:03d}.jpg")
        wdoc.close()
    master.close()
    # Written last: if anything above fails, the edition is not up to date.
    detail = dict(record, page_detail=pages)
    EDITIONS_OUT.mkdir(parents=True, exist_ok=True)
    (EDITIONS_OUT / f"{ed['id']}.json").write_text(json.dumps(detail, indent=1), encoding="utf-8")
    return record


def _review_flags(flags: list[str]) -> set[str]:
    return {f for f in flags if f not in INFO_FLAGS}


def _flag_index(page_flags: dict[int, list[str]]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for i, flags in sorted(page_flags.items()):
        for f in flags:
            out.setdefault(f, []).append(i + 1)
    return out


def _safe(ed: dict, override: dict, opts: dict) -> dict:
    try:
        return process_edition(ed, override, opts)
    except Exception as exc:  # report and keep going
        return {"id": ed["id"], "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-2000:]}


def build_reports(editions: list[dict]) -> dict:
    records = []
    suggestions: dict[str, dict[str, dict]] = {}
    for ed in editions:
        f = EDITIONS_OUT / f"{ed['id']}.json"
        if f.exists():
            rec = json.loads(f.read_text(encoding="utf-8"))
            for pg in rec.pop("page_detail", []):
                sug = pg.get("suggestion") or {}
                if sug.get("suggest"):
                    suggestions.setdefault(rec["id"], {})[str(pg["page"])] = sug
            records.append(rec)
    by_era = {}
    for label, y0, y1 in ERAS:
        rs = [r for r in records if y0 <= r["year"] <= y1]
        if not rs:
            continue
        m = sum(r["bytes"]["master"] for r in rs)
        w = sum(r["bytes"]["web"] for r in rs)
        by_era[label] = {
            "editions": len(rs),
            "master_mb": round(m / 1e6, 1),
            "web_mb": round(w / 1e6, 1),
            "avg_master_mb": round(m / 1e6 / len(rs), 2),
            "avg_web_mb": round(w / 1e6 / len(rs), 2),
            "ratio": round(w / m, 3) if m else 0,
        }
    total_m = sum(r["bytes"]["master"] for r in records)
    total_w = sum(r["bytes"]["web"] for r in records)
    methods: dict[str, int] = {}
    for r in records:
        methods[r["method"]] = methods.get(r["method"], 0) + 1
    biggest = sorted(records, key=lambda r: -r["bytes"]["web"])[:10]
    worst_ratio = sorted(records, key=lambda r: -r["ratio"])[:10]
    worst_mad = sorted(records, key=lambda r: -r["verify"]["mad_max"])[:10]
    stats = {
        "pipeline_version": PIPELINE_VERSION,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "settings": {"crop": autocrop.PARAMS, "gs": compress_web.GS_SETTINGS, "verify": verify.THRESHOLDS},
        "editions": len(records),
        "pages": sum(r["pages"] for r in records),
        "total_master_mb": round(total_m / 1e6, 1),
        "total_web_mb": round(total_w / 1e6, 1),
        "total_ratio": round(total_w / total_m, 3) if total_m else 0,
        "methods": methods,
        "by_era": by_era,
        "largest_web": [{"id": r["id"], "web_mb": round(r["bytes"]["web"] / 1e6, 2)} for r in biggest],
        "least_reduced": [{"id": r["id"], "ratio": r["ratio"]} for r in worst_ratio],
        "largest_visual_diff": [
            {"id": r["id"], "mad_max": r["verify"]["mad_max"], "page": r["verify"]["worst_page"]} for r in worst_mad
        ],
        "records": [
            {
                "id": r["id"],
                "master": r["master"],
                "web": r["web"],
                "pages": r["pages"],
                "master_mb": round(r["bytes"]["master"] / 1e6, 3),
                "web_mb": round(r["bytes"]["web"] / 1e6, 3),
                "ratio": r["ratio"],
                "method": r["method"],
                "window_pt": r["crop"].get("modal_window_pt") or r["crop"].get("window_pt"),
                "pad_pt": r["crop"].get("pad_pt"),
                "art_pages": r["crop"].get("art_pages"),
                "mad_max": r["verify"]["mad_max"],
                "text_ok": r["verify"]["text_ok"],
            }
            for r in records
        ],
    }
    review = []
    flag_pages = 0
    for r in records:
        items = {f: pages for f, pages in r["flags"].items() if f not in INFO_FLAGS}
        # Keeping the uncompressed crop because compression saved too little
        # is normal for small text-only editions; anything else is a problem.
        gs = r.get("gs")
        gs_problem = gs is not None and (not gs.get("ok") or gs.get("rejected") not in (None, "no size gain"))
        if items or gs_problem:
            qa = f"scripts/pdf/output/qa/editions/{r['id']}.jpg" if r.get("qa", True) else None
            entry = {"id": r["id"], "web": r["web"], "qa": qa, "flags": items}
            if r["id"] in suggestions:
                entry["suggestions"] = {
                    pg: {k: v for k, v in sug.items() if k in ("verdict", "suggest", "spill_sides")}
                    for pg, sug in suggestions[r["id"]].items()
                }
            if gs_problem:
                entry["method"] = r["method"]
                entry["compression_problem"] = gs.get("rejected") or gs.get("error") or f"gs exit {gs.get('returncode')}"
            review.append(entry)
            flag_pages += len({p for pages in items.values() for p in pages})
    stats["review"] = {"editions": len(review), "pages": flag_pages}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "web_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    (OUT / "review_queue.json").write_text(
        json.dumps(
            {
                "about": "Pages for a human to look at. Open the qa image; fix with scripts/pdf/overrides.json if needed.",
                "flag_help": {
                    "stray_marks_dropped": "tiny isolated glyph fragments outside the content were left outside the crop",
                    "text_outside_crop": "some text-layer characters lie outside the crop (usually the stray marks)",
                    "detached_content_kept": "content far from the main block was kept; the window grew to include it",
                    "size_differs": "this page's window differs from the edition's usual size",
                    "compress_fallback": "page failed the compression check; the uncompressed crop is used",
                    "visual_diff_warn": "outside text, the compressed page differs more than usual from the crop (still under the failure limit)",
                    "crop_check_failed": "crop could not be verified; page left uncropped",
                    "final_check_failed": "published page failed verification",
                    "override": "page set by overrides.json",
                    "orientation_fixed": "master page reads mirrored or upside down; the web copy was turned to read normally",
                    "orientation_fix_reverted": "an orientation fix was tried but changed the page, so the page is as in the master",
                },
                "suggestion_help": {
                    "likely_spill": "ink from a neighbouring page at the page edge; without it the page has the edition's usual size",
                    "partial_spill": "some spill found, but the page stays larger than usual without it",
                    "drop_spill": "override mode that leaves that spill out (see proposed_overrides.json)",
                },
                "editions": review,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    # Suggested overrides in overrides.json format: copy the ones you agree
    # with (after looking at qa/review_pages.pdf) into overrides.json.
    proposed: dict[str, dict] = {}
    for eid, pages in sorted(suggestions.items()):
        proposed[eid] = {"pages": {pg: sug["suggest"] for pg, sug in sorted(pages.items(), key=lambda kv: int(kv[0]))}}
    (OUT / "proposed_overrides.json").write_text(
        json.dumps(
            {
                "about": (
                    "Suggested page fixes, not applied. Check each page in qa/review_pages.pdf (orange box = "
                    "crop with the suggestion), then copy the entries you agree with into "
                    "scripts/pdf/overrides.json under 'editions' and rerun those editions with --id."
                ),
                "verdicts": {
                    eid: {pg: sug["verdict"] for pg, sug in pages.items()} for eid, pages in sorted(suggestions.items())
                },
                "editions": proposed,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    stats["review"]["suggestions"] = sum(len(v) for v in suggestions.values())
    return stats


def build_review_pdf(queue: list[dict]) -> Path | None:
    """One PDF with the review image of every flagged page, in order. Warns
    about flagged pages that have no image (for example a failed QA step)."""
    images = []
    missing = []
    for entry in queue:
        d = REVIEW_DIR / entry["id"]
        found = sorted(d.glob("p*.jpg")) if d.exists() else []
        images.extend(found)
        flagged = {pg for pages in entry.get("flags", {}).values() for pg in pages}
        lost = sorted(flagged - {int(f.stem[1:]) for f in found})
        if lost:
            missing.append(f"{entry['id']} p{','.join(str(pg) for pg in lost)}")
    if missing:
        print(
            "WARNING: review_pages.pdf has no image for " + "; ".join(missing)
            + ". Rebuild those editions with --id <id> --force.",
            flush=True,
        )
    out = QA_OUT / "review_pages.pdf"
    if out.exists():
        out.unlink()
    if not images:
        return None
    qa_sheets.images_to_pdf(images, out)
    return out


def build_era_sheets(editions: list[dict]) -> None:
    for label, y0, y1 in ERAS:
        entries = [(ed["id"], ed["web"]) for ed in editions if y0 <= ed["year"] <= y1 and ed["web"].exists()]
        if entries:
            qa_sheets.era_sheet(entries, QA_OUT / f"era_{label}.jpg", f"Web copies {label} (p1, p2, p3, middle, last)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="all editions in src/data/issues.json")
    ap.add_argument("--year", type=int, action="append", default=[])
    ap.add_argument("--id", action="append", default=[], help="edition id, e.g. 2026-01")
    ap.add_argument("--force", action="store_true", help="rebuild even if up to date")
    ap.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--skip-compress", action="store_true", help="crop only")
    ap.add_argument("--no-qa", action="store_true", help="skip QA images (the next normal run rebuilds these editions)")
    ap.add_argument("--dry-run", action="store_true", help="plan crops and print, write nothing")
    args = ap.parse_args()

    editions = load_editions()
    jacket_cfg = jackets.load()
    for ed in editions:
        ed["jacket"] = jacket_cfg.get(ed["id"])
    if not (args.all or args.year or args.id):
        ap.error("choose --all, --year or --id")
    selected = [
        ed for ed in editions if args.all or ed["year"] in args.year or ed["id"] in args.id
    ]
    unknown = set(args.id) - {ed["id"] for ed in editions}
    if unknown:
        ap.error(f"unknown id(s): {sorted(unknown)}")
    missing = [ed for ed in selected if not ed["master"].exists()]
    for ed in missing:
        print(f"MISSING master for {ed['id']}: {rel(ed['master'])}")
    selected = [ed for ed in selected if ed["master"].exists()]

    overrides = load_overrides()
    opts = {"skip_compress": args.skip_compress, "no_qa": args.no_qa, "dry_run": args.dry_run}
    todo = []
    for ed in selected:
        ov = overrides.get(ed["id"], {})
        det = EDITIONS_OUT / f"{ed['id']}.json"
        if not (args.force or args.dry_run) and ed["web"].exists() and det.exists():
            prev = json.loads(det.read_text(encoding="utf-8"))
            same = prev.get("fingerprint") == fingerprint(ed, ov, opts)
            qa_ok = args.no_qa or prev.get("qa", True)
            if same and qa_ok and prev.get("bytes", {}).get("web") == ed["web"].stat().st_size:
                continue
        todo.append((ed, ov))
    print(f"{len(selected)} selected, {len(todo)} to build, {len(selected) - len(todo)} up to date")

    errors = 0
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(_safe, ed, ov, opts): ed for ed, ov in todo}
        for k, fut in enumerate(as_completed(futs), 1):
            r = fut.result()
            if "error" in r:
                errors += 1
                print(f"[{k}/{len(todo)}] {r['id']} ERROR {r['error']}\n{r['trace']}", flush=True)
            elif r.get("dry_run"):
                print(f"[{k}/{len(todo)}] {r['id']} {json.dumps(r['crop'])} {r['flags']}", flush=True)
            else:
                b = r["bytes"]
                review = {f: p for f, p in r["flags"].items() if f not in INFO_FLAGS}
                print(
                    f"[{k}/{len(todo)}] {r['id']}: {b['master'] / 1e6:.2f} -> {b['web'] / 1e6:.2f} MB "
                    f"({r['method']}, mad_max {r['verify']['mad_max']}, {r['seconds']}s) {review or ''}",
                    flush=True,
                )
    if args.dry_run:
        return 1 if errors else 0
    stats = build_reports(editions)
    if not args.no_qa:
        build_era_sheets(editions)
        queue = json.loads((OUT / "review_queue.json").read_text(encoding="utf-8"))
        build_review_pdf(queue["editions"])
    print(
        f"Total {stats['editions']} editions: {stats['total_master_mb']} MB -> {stats['total_web_mb']} MB "
        f"({stats['total_ratio']:.0%}); review queue {stats['review']['editions']} editions / "
        f"{stats['review']['pages']} pages; {stats['review']['suggestions']} suggested fixes "
        f"(scripts/pdf/output/proposed_overrides.json)"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
