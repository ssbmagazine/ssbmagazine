"""Screen compression for cropped magazine PDFs (Ghostscript + qpdf).

Ghostscript's pdfwrite rebuilds the file: colour and grey images above
~190 dpi are downsampled to 150 dpi and stored as high-quality JPEG,
CMYK is converted to RGB through ICC profiles (the same kind of conversion
pdf.js applies on screen), fonts are kept as embedded fonts so the text
layer survives, and duplicate images are merged. Unlike the old in-place
image rewrite, this handles CMYK and soft-masked images correctly.

-dUseCropBox makes the planned crop the new page size, so the output has
MediaBox == visible page. qpdf then linearises the result ("fast web view")
so pdf.js can show page 1 before the whole file has arrived, and drops the
XMP metadata stream.

Document metadata: the masters' Info dictionaries hold PC account names,
local file paths and the like. clean_metadata() replaces them with a plain
title and drops OPI image links before Ghostscript runs (Ghostscript copies
Info and builds XMP from it; qpdf then removes the XMP).

process_batch.py verifies every output page against the cropped page it
came from (verify.py); pages that fail fall back to the uncompressed crop.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
import time
from pathlib import Path

import pymupdf

GS_SETTINGS = {
    "image_dpi": 150,
    # Only downsample images above image_dpi * threshold.
    "downsample_threshold": 1.25,
    # JPEG quantisation (lower = better). 0.25 is roughly JPEG quality 88.
    "jpeg_qfactor": 0.25,
    "mono_dpi": 300,
}


@functools.lru_cache(maxsize=None)
def tool_versions() -> dict[str, str | None]:
    """Versions of gs and qpdf (part of the rebuild fingerprint)."""
    out: dict[str, str | None] = {}
    for name in ("gs", "qpdf"):
        exe = shutil.which(name)
        if not exe:
            out[name] = None
            continue
        try:
            proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
            out[name] = (proc.stdout.strip().splitlines() or ["unknown"])[0]
        except (OSError, subprocess.SubprocessError):
            out[name] = "unknown"
    return out


def clean_metadata(doc: pymupdf.Document, title: str) -> int:
    """Replace document metadata with just a title (in memory).

    Author, creator, producer, subject and keywords are removed, and so is
    the XMP stream. The creation and modification dates are kept. OPI
    entries (prepress links from an image to its file on the designer's PC,
    with that PC's folder names) are dropped too; viewers ignore them.
    Returns the number of OPI entries removed.
    """
    opi = 0
    for xref in range(1, doc.xref_length()):
        try:
            kind, _value = doc.xref_get_key(xref, "OPI")
        except (RuntimeError, ValueError):
            continue
        if kind != "null":
            doc.xref_set_key(xref, "OPI", "null")
            opi += 1
    m = doc.metadata or {}
    doc.set_metadata(
        {
            "title": title,
            "author": "",
            "subject": "",
            "keywords": "",
            "creator": "",
            "producer": "",
            "trapped": "",
            "creationDate": m.get("creationDate") or "",
            "modDate": m.get("modDate") or "",
        }
    )
    doc.del_xml_metadata()
    return opi


def _distiller_params(q: float) -> str:
    dct = f"<< /QFactor {q} /Blend 1 /HSamples [1 1 1 1] /VSamples [1 1 1 1] >>"
    return (
        f"<< /ColorACSImageDict {dct} /GrayACSImageDict {dct} "
        f"/ColorImageDict {dct} /GrayImageDict {dct} >> setdistillerparams"
    )


def gs_command(src: Path, dest: Path, s: dict = GS_SETTINGS) -> list[str]:
    gs = shutil.which("gs") or "gs"
    dpi = s["image_dpi"]
    thr = s["downsample_threshold"]
    return [
        gs,
        "-q",
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.6",
        "-dUseCropBox",
        "-dAutoRotatePages=/None",
        "-sColorConversionStrategy=RGB",
        "-dDetectDuplicateImages=true",
        "-dCompressFonts=true",
        "-dSubsetFonts=true",
        "-dDownsampleColorImages=true",
        f"-dColorImageResolution={dpi}",
        f"-dColorImageDownsampleThreshold={thr}",
        "-dColorImageDownsampleType=/Bicubic",
        "-dAutoFilterColorImages=false",
        "-dColorImageFilter=/DCTEncode",
        "-dDownsampleGrayImages=true",
        f"-dGrayImageResolution={dpi}",
        f"-dGrayImageDownsampleThreshold={thr}",
        "-dGrayImageDownsampleType=/Bicubic",
        "-dAutoFilterGrayImages=false",
        "-dGrayImageFilter=/DCTEncode",
        "-dDownsampleMonoImages=true",
        f"-dMonoImageResolution={s['mono_dpi']}",
        "-dMonoImageDownsampleThreshold=1.5",
        f"-sOutputFile={dest}",
        "-c",
        _distiller_params(s["jpeg_qfactor"]),
        "-f",
        str(src),
    ]


def gs_compress(src: Path, dest: Path, s: dict = GS_SETTINGS, timeout: int = 1800) -> dict:
    t0 = time.time()
    if not shutil.which("gs"):
        return {"ok": False, "error": "gs not found", "seconds": 0.0}
    try:
        proc = subprocess.run(gs_command(src, dest, s), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "seconds": round(time.time() - t0, 1)}
    msgs = [ln for ln in (proc.stdout + proc.stderr).splitlines() if ln.strip()]
    ok = proc.returncode == 0 and dest.exists() and dest.stat().st_size > 0
    return {
        "ok": ok,
        "returncode": proc.returncode,
        "seconds": round(time.time() - t0, 1),
        "messages": len(msgs),
        "first_messages": msgs[:5],
    }


def qpdf_finalize(src: Path, dest: Path) -> bool:
    """Linearise, drop XMP, object streams. False if qpdf is missing or fails."""
    qpdf = shutil.which("qpdf")
    if not qpdf:
        return False
    proc = subprocess.run(
        [
            qpdf,
            "--linearize",
            "--remove-metadata",
            "--object-streams=generate",
            "--recompress-flate",
            "--compression-level=9",
            str(src),
            str(dest),
        ],
        capture_output=True,
        text=True,
    )
    # qpdf exit code 3 = success with warnings.
    return proc.returncode in (0, 3) and dest.exists() and dest.stat().st_size > 0
