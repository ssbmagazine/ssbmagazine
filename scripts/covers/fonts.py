"""Anu-family fonts pulled from the archive PDFs, and a small typesetter.

The covers were set in Anu fonts (Kranthi for the month line, Priyaanka for
body text). We do not have the font files, but every PDF embeds a subset. Many
subsets together cover every glyph we need, and in the anu6 layout the glyph
codes are shared across the family (see config.MONTH_ANU6), so a month can be
re-set in the very font the designers used.

The extracted fonts are third-party: they live in output/fontcache (gitignored)
and are rebuilt from the local PDFs on demand.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pymupdf

from config import DATA, FONT_CACHE, ISSUES_DIR

FAMILIES = ("Kranthi", "Priyaanka", "PriyaankaBold", "Brahma", "Vasantha")
INDEX = FONT_CACHE / "index.json"
_CHARSCAN = [c for c in range(0x20, 0x2700) if not 0x7F <= c < 0xA0]


def _family(basefont: str) -> str | None:
    name = basefont.split("+")[-1]
    return name if name in FAMILIES else None


def build_pool(force: bool = False) -> list[dict]:
    """Extract embedded Anu font programs (CFF/Type1 subsets) from local PDFs."""
    if INDEX.exists() and not force:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    FONT_CACHE.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(DATA.glob("sources/**/*.pdf")) + sorted(ISSUES_DIR.glob("*/*.pdf"))
    pool: dict[str, dict] = {}
    for path in pdfs:
        try:
            doc = pymupdf.open(path)
        except Exception:
            continue
        seen: set[int] = set()
        for pno in range(doc.page_count):
            for xref, ext, _typ, base, _name, enc, *_ in doc.get_page_fonts(pno):
                if xref in seen:
                    continue
                seen.add(xref)
                fam = _family(base)
                # Identity-H TrueType subsets have no usable char map; skip them.
                if not fam or ext not in ("cff", "pfa", "pfb", "n/a") or enc == "Identity-H":
                    continue
                try:
                    _bn, fext, _ft, buf = doc.extract_font(xref)
                except Exception:
                    continue
                if not buf or fext not in ("cff", "pfa", "pfb"):
                    continue
                digest = hashlib.md5(buf).hexdigest()[:12]
                if digest in pool:
                    continue
                try:
                    font = pymupdf.Font(fontbuffer=buf)
                    chars = "".join(chr(c) for c in _CHARSCAN if font.has_glyph(c))
                except Exception:
                    continue
                if not chars:
                    continue
                fname = f"{fam}_{digest}.{fext}"
                (FONT_CACHE / fname).write_bytes(buf)
                pool[digest] = {"family": fam, "file": fname, "chars": chars, "n": len(chars)}
        doc.close()
    entries = sorted(pool.values(), key=lambda e: (e["family"], -e["n"]))
    INDEX.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    return entries


class FontPool:
    def __init__(self, entries: list[dict] | None = None):
        self.entries = entries if entries is not None else build_pool()
        self._buf: dict[str, bytes] = {}
        self._font: dict[str, pymupdf.Font] = {}

    def _load(self, entry: dict) -> pymupdf.Font:
        key = entry["file"]
        if key not in self._font:
            self._buf[key] = (FONT_CACHE / key).read_bytes()
            self._font[key] = pymupdf.Font(fontbuffer=self._buf[key])
        return self._font[key]

    def runs(self, family: str, text: str) -> list[tuple[dict, str]]:
        """Split text into runs, each set from one subset that has all its glyphs."""
        cands = [e for e in self.entries if e["family"] == family]
        if not cands:
            raise KeyError(f"no embedded {family} fonts found")
        whole = [e for e in cands if all(c in e["chars"] for c in text)]
        if whole:
            return [(whole[0], text)]
        out: list[tuple[dict, str]] = []
        for ch in text:
            entry = next((e for e in cands if ch in e["chars"]), None)
            if entry is None:
                raise KeyError(f"glyph {ch!r} missing from every {family} subset")
            if out and out[-1][0] is entry:
                out[-1] = (entry, out[-1][1] + ch)
            else:
                out.append((entry, ch))
        return out

    def width(self, family: str, text: str, size: float) -> float:
        return sum(self._load(e).text_length(t, fontsize=size) for e, t in self.runs(family, text))

    def typeset(self, page: pymupdf.Page, text: str, origin: tuple[float, float], size: float,
                family: str, color: tuple[float, float, float]) -> float:
        """Write text on a PDF page; returns the advance width in points."""
        x, y = origin
        for entry, run in self.runs(family, text):
            font = self._load(entry)
            ref = "A" + entry["file"].split("_")[1].split(".")[0][:8]
            page.insert_font(fontname=ref, fontbuffer=self._buf[entry["file"]])
            page.insert_text((x, y), run, fontname=ref, fontsize=size, color=color)
            x += font.text_length(run, fontsize=size)
        return x - origin[0]

    def ink(self, family: str, text: str, size: float, zoom: float) -> tuple[np.ndarray, float, float]:
        """Render text alone; returns (coverage 0..1, origin_x_px, baseline_px)."""
        w = self.width(family, text, size)
        pad = size
        doc = pymupdf.open()
        page = doc.new_page(width=w + 2 * pad, height=size * 3)
        self.typeset(page, text, (pad, size * 2), size, family, (0, 0, 0))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
        arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w)
        doc.close()
        return 1.0 - arr.astype(np.float32) / 255.0, pad * zoom, size * 2 * zoom


def anu6(month_te: str, year: int, sep: str = " ") -> str:
    from config import MONTH_ANU6

    return f"{MONTH_ANU6[month_te]}{sep}{year}"


if __name__ == "__main__":
    pool = build_pool(force=True)
    for fam in FAMILIES:
        fam_entries = [e for e in pool if e["family"] == fam]
        print(f"{fam}: {len(fam_entries)} subsets, largest {fam_entries[0]['n'] if fam_entries else 0} glyphs")
