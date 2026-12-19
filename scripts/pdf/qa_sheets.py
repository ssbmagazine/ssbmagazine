"""QA contact sheets for the web-copy pipeline.

edition_sheet(): before/after pairs for sample pages of one edition. "Before"
is the master page with the planned crop window (red) and the detected
content box (blue); "after" is the web copy page at the same scale, on a
grey background so the page edge is visible.

era_sheet(): a few cropped pages per edition for a whole era, to eyeball
consistency across editions.

review_image() / images_to_pdf(): every page that needs a look, at reading
resolution: the master with the published crop (red), the edition's usual
window (green) and the crop a suggested override would give (orange,
dashed), next to the published page. process_batch.py collects them into
output/qa/review_pages.pdf.

These images show real page content: keep them out of git (output/ is
gitignored).
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

BG = (110, 112, 128)
LABEL = (255, 235, 90)
FLAG = (255, 120, 120)
RED = (230, 0, 0)
GREEN = (0, 170, 0)
ORANGE = (255, 140, 0)
BLUE = (40, 90, 255)


def _thumb(page: pymupdf.Page, dpi: float) -> Image.Image:
    pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72.0, dpi / 72.0), colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.w, pix.h), pix.samples)


def _grid(cells: list[tuple[str, Image.Image, bool]], cols: int, title: str) -> Image.Image:
    cw = max(im.width for _, im, _ in cells) + 10
    ch = max(im.height for _, im, _ in cells) + 24
    rows = (len(cells) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw + 10, rows * ch + 30), BG)
    draw = ImageDraw.Draw(sheet)
    draw.text((8, 6), title, fill=(255, 255, 255))
    for k, (label, im, warn) in enumerate(cells):
        x = 10 + (k % cols) * cw
        y = 30 + (k // cols) * ch
        draw.text((x, y), label, fill=FLAG if warn else LABEL)
        sheet.paste(im, (x, y + 14))
    return sheet


def sample_pages(n: int, flagged: list[int], limit_flagged: int = 6) -> list[int]:
    base = {0, 1, 2, n // 2, n - 2, n - 1}
    picks = sorted(i for i in base if 0 <= i < n)
    for i in flagged:
        if len(picks) >= len(base) + limit_flagged:
            break
        if i not in picks:
            picks.append(i)
    return sorted(picks)


def edition_sheet(
    master: pymupdf.Document,
    web: pymupdf.Document,
    pages: list[dict],
    picks: list[int],
    out: Path,
    title: str,
    dpi: float = 40.0,
) -> None:
    cells: list[tuple[str, Image.Image, bool]] = []
    s = dpi / 72.0
    for i in picks:
        pl = pages[i]
        before = _thumb(master[i], dpi)
        draw = ImageDraw.Draw(before)
        if pl.get("content"):
            c = pl["content"]
            draw.rectangle([c[0] * s, c[1] * s, c[2] * s, c[3] * s], outline=(40, 90, 255))
        w = pl["window"]
        draw.rectangle([w[0] * s, w[1] * s, w[2] * s - 1, w[3] * s - 1], outline=(255, 0, 0))
        after = _thumb(web[i], dpi)
        review = [f for f in pl.get("flags", []) if f in pl.get("review_flags", [])]
        tag = f"p{i + 1} {pl['mode']}"
        cells.append((tag, before, bool(review)))
        cells.append(("  " + (",".join(review)[:28] or "after"), after, bool(review)))
    sheet = _grid(cells, 8, title)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=82)


def era_sheet(entries: list[tuple[str, Path]], out: Path, title: str, dpi: float = 12.0) -> None:
    cells: list[tuple[str, Image.Image, bool]] = []
    for ed_id, pdf in entries:
        doc = pymupdf.open(pdf)
        n = doc.page_count
        idx = sorted({0, min(1, n - 1), min(2, n - 1), n // 2, n - 1})
        for j, i in enumerate(idx):
            cells.append((ed_id if j == 0 else f"p{i + 1}", _thumb(doc[i], dpi), False))
        doc.close()
    if not cells:
        return
    sheet = _grid(cells, 15, title)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=80)


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _dashed_rect(draw: ImageDraw.ImageDraw, box: list[float], colour: tuple, width: int = 3, dash: int = 12) -> None:
    x0, y0, x1, y1 = box
    for a, b, horizontal, fixed in ((x0, x1, True, y0), (x0, x1, True, y1), (y0, y1, False, x0), (y0, y1, False, x1)):
        t = a
        while t < b:
            e = min(t + dash, b)
            if horizontal:
                draw.line([(t, fixed), (e, fixed)], fill=colour, width=width)
            else:
                draw.line([(fixed, t), (fixed, e)], fill=colour, width=width)
            t += 2 * dash


def review_image(
    master_page: pymupdf.Page, web_page: pymupdf.Page, pl: dict, edition: str, out: Path, dpi: float = 60.0
) -> None:
    """Master page with crop boxes next to the published page, with a caption."""
    s = dpi / 72.0
    before = _thumb(master_page, dpi)
    draw = ImageDraw.Draw(before)

    def scaled(r: list[float]) -> list[float]:
        return [r[0] * s, r[1] * s, r[2] * s - 1, r[3] * s - 1]

    if pl.get("content"):
        draw.rectangle(scaled(pl["content"]), outline=BLUE, width=1)
    if pl.get("template_window"):
        draw.rectangle(scaled(pl["template_window"]), outline=GREEN, width=2)
    draw.rectangle(scaled(pl["window"]), outline=RED, width=2)
    sug = pl.get("suggestion") or {}
    if sug.get("window"):
        _dashed_rect(draw, scaled(sug["window"]), ORANGE)
    after = _thumb(web_page, dpi)

    head = 64
    gap = 16
    sheet = Image.new("RGB", (before.width + after.width + 3 * gap, max(before.height, after.height) + head + gap), BG)
    d = ImageDraw.Draw(sheet)
    font = _font(15)
    flags = ", ".join(pl.get("review_flags") or []) or "-"
    line1 = f"{edition}  page {pl['page']}  ({pl['mode']})   flags: {flags}"
    if sug.get("suggest"):
        line2 = f"suggestion: {sug['suggest']}  ({sug['verdict']}, spill at {', '.join(sug.get('spill_sides', []))})"
    elif sug:
        line2 = "suggestion: none (the extra content looks like part of this page)"
    else:
        line2 = ""
    d.text((gap, 8), line1, fill=(255, 255, 255), font=font)
    d.text((gap, 28), line2, fill=LABEL, font=font)
    d.text(
        (gap, 46),
        "left: master  red = published crop, green = usual window, orange dashed = with suggestion, blue = content."
        "  right: published page",
        fill=(220, 220, 220),
        font=_font(12),
    )
    sheet.paste(before, (gap, head))
    sheet.paste(after, (before.width + 2 * gap, head))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=85)


def images_to_pdf(images: list[Path], out: Path) -> None:
    """One page per image (sized to the image at 96 px per inch)."""
    doc = pymupdf.open()
    for img in images:
        with Image.open(img) as im:
            w, h = im.size
        page = doc.new_page(width=w * 0.75, height=h * 0.75)
        page.insert_image(page.rect, filename=str(img))
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out, garbage=3, deflate=True)
    doc.close()
