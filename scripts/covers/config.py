"""Shared paths and constants for the cover pipeline.

Paths in sources.json and manifest.json are relative to the handoff package
root (the folder that holds 06_Repositories/ and 08_Archive_Data/). Override it
with SSBM_PACKAGE_ROOT if the repo is checked out somewhere else.
"""

from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parents[1]
PACKAGE = Path(os.environ.get("SSBM_PACKAGE_ROOT", HERE.parents[3])).resolve()
DATA = PACKAGE / "08_Archive_Data"
SEARCH = PACKAGE / "06_Repositories" / "ssbm-extraction-index-search"

ISSUES_JSON = SITE / "src" / "data" / "issues.json"
ISSUES_DIR = SITE / "public" / "issues"
COVERS_DIR = SITE / "public" / "covers"
SLIDESHOW_DIR = SITE / "public" / "brand" / "cover-slideshow"

SOURCES_JSON = HERE / "sources.json"
MANIFEST_JSON = HERE / "manifest.json"
OUTPUT = HERE / "output"  # gitignored: QA sheets, inventory previews, font cache
FONT_CACHE = OUTPUT / "fontcache"  # third-party Anu fonts pulled from PDFs; never commit
QA_DIR = OUTPUT / "qa"

THUMB_WIDTH = 480
THUMB_QUALITY = 82
SLIDE_WIDTH = 1080
SLIDE_QUALITY = 90

# Trim box of the front cover on the 1080x1440 pt printer sheets (crop marks
# at x 29.8 / 540 / 1050.2 and y 30.9 / 711.5 / 728.5 / 1409.1 on every sheet).
SHEET_SIZE = (1080, 1440)
SHEET_FRONT_TRIM = (540.0, 728.5, 1050.2, 1409.1)
# Cover trim is 510.2 x 680.6 pt; artwork placed on A4 pages carries 8.5 pt
# bleed top and bottom, and 11.5 pt on the outer (right) edge when it is 521.7 wide.
TRIM_W = 510.2
TRIM_H = 680.6
BLEED_TB = 8.5

MONTHS_TE = [
    "జనవరి", "ఫిబ్రవరి", "మార్చి", "ఏప్రిల్", "మే", "జూన్",
    "జూలై", "ఆగస్టు", "సెప్టెంబర్", "అక్టోబర్", "నవంబర్", "డిసెంబర్",
]

# Spelling variants printed over the years -> month number.
MONTH_VARIANTS = {
    "జనవరి": 1,
    "ఫిబ్రవరి": 2,
    "మార్చి": 3,
    "ఏప్రిల్": 4, "ఏప్రియల్": 4,
    "మే": 5,
    "జూన్": 6,
    "జూలై": 7, "జులై": 7,
    "ఆగస్టు": 8, "ఆగష్టు": 8,
    "సెప్టెంబర్": 9, "సెప్టెంబరు": 9,
    "అక్టోబర్": 10, "అక్టోబరు": 10,
    "నవంబర్": 11, "నవంబరు": 11,
    "డిసెంబర్": 12, "డిసెంబరు": 12, "డిశంబర్": 12, "డిశంబరు": 12,
}

# Glyph codes for the Anu "anu6" layout shared by Priyaanka, PriyaankaBold and
# Kranthi (as PyMuPDF reports them). Harvested from the editions' own
# contents-page headers and cover text; checked by decoding with anu_decoder.
MONTH_ANU6 = {
    "జనవరి": "[#=i",
    "ఫిబ్రవరి": "Ñ¶≤„|=i",
    "మార్చి": "=∂iÛ",
    "ఏప్రిల్": "U„Ñ≤Öò",
    "ఏప్రియల్": "U„Ñ≤Ü«∞Öò",
    "మే": "\"Õ∞",
    "జూన్": "E<£",
    "జూలై": "EÖˇ·",
    "జులై": "AÖˇ·",
    "ఆగస్టు": "PQÆã¨∞ì",
    "ఆగష్టు": "PQÆ+¨μì",
    "సెప్టెంబర్": "ÃãÃÑìO|~ü",
    "సెప్టెంబరు": "ÃãÃÑìO|~°∞",
    "అక్టోబర్": "JHÀì|~ü",
    "అక్టోబరు": "JHÀì|~°∞",
    "నవంబర్": "#=O|~ü",
    "నవంబరు": "#=O|~°∞",
    "డిసెంబర్": "_çÃãO|~ü",
    "డిసెంబరు": "_çÃãO|~°∞",
    "డిశంబర్": "_çâ◊O|~ü",
    "డిశంబరు": "_çâ◊O|~°∞",
}

# Every spelling the build can recognise must also be one it can set.
_no_code = sorted(set(MONTH_VARIANTS) - set(MONTH_ANU6))
if _no_code:
    raise ValueError(f"config.MONTH_ANU6 has no glyph code for {_no_code}")


def rel(path: Path) -> str:
    """Path relative to the package root, with forward slashes."""
    return Path(path).resolve().relative_to(PACKAGE).as_posix()


def pkg(path: str) -> Path:
    return PACKAGE / path


def cycle_of(year: int, month: int) -> int:
    """Design cycle: November Y to October Y+1 is cycle Y (Jan-Oct 2002 is 2001)."""
    return year if month >= 11 else year - 1


def month_index(year: int, month: int) -> int:
    return year * 12 + (month - 1)
