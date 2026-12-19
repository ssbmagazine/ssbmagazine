#!/usr/bin/env python3
"""Export the search index (ssbm_archive.db) to SQL that D1 can import.

The source database is built by the ssbm-extraction-index-search repo. This
script reads it (read-only) and writes, by default to worker/.d1-export/:

  01_tables.sql        drop + create the plain tables
  02_data.sql          the rows, in multi-row INSERTs under D1's 100 KB
                       statement limit (long bodies are appended in chunks)
  03_fts.sql           unicode61 FTS5 indexes (catalogue, whole words) + rebuild
  04_fts_trigram.sql   trigram FTS5 index over bodies + rebuild (skip with
                       --no-trigram if the target D1 lacks the tokenizer)
  manifest.json        counts, sizes, options, privacy counts
  privacy_review.json  places a person should check before a public import
                       (edition, article id, page and reason; never the text)

Only what /api/search needs is exported: editions (id, year, month, slug,
title), articles (title, series, pages, body) and catalogue entries. Page
layouts (blocks_json), page texts, file paths, QA data and author lists are
left out. Article ids are opaque ("2003-05-a07"); the source ids are built
from titles and are not exported.

Row ids are year-major (year * 100000 + n, in the source order), so the
Worker can limit a year or decade search to a rowid range that FTS5 applies
inside the index.

Children's names must not appear in public output, and only serial authors
are named (editor's decision D): adults who write a recurring column or
series. Every other bylined piece is credited only as an "individual
contribution", without a name. So by default:
  * catalogue entries of kind "author" are NOT exported, and no article
    is credited to a name. --authors-allowlist PATH names serial authors:
    either the search repo's catalogue/out/catalogue.json (its "authors"
    are the named serial authors, with "aliases" and per-article "ref"s;
    entries with "author": null or "contribution": "individual" are never
    named) or a text file with one name per line; one-word spellings are
    ignored. A serial author's catalogue entries are kept, and their byline
    lines only in pieces credited to them (never in protected pieces);
    everyone else stays scrubbed;
  * articles get a credit: "serial" (with credit_names, the serial
    authors' names), "individual" (a byline was found and removed, or the
    catalogue lists the piece as an individual contribution) or NULL;
  * byline lines are removed from article bodies: lines equal to a detected
    author name of that article, short dash-led lines ("- name, town."),
    standalone bylines ("<initials>. <name> <name>, <town>[, <state>].",
    also with a title of address or "సేకరణ :", or split over two lines;
    without initials only among the first three or last two lines), lines
    with a child marker: a school grade ("9వ తరగతి", "7th class"), a student
    or Balvikas group marker ("బాలవికాస్ విద్యార్థిని", "ద్వితీయవర్గం,"), a
    child's title opening the line ("చి॥", "కుమారి") or an age closing it
    ("9 సం॥"), and the short line just before or after such a line when it
    looks like the rest of that byline ("<name>,");
  * withheld by default: protected pieces (catalogue/series.json:
    children's and readers' sections, protected titles), competition
    entries (a competition label near the top), pieces a child wrote (a
    child's byline at the top or the end, or a short line closing a
    paragraph inside it, "గ్రూప్ 3 విద్యార్థిని" too) and pieces a parent
    signed ("<name>, పేరెంట్, <town>" near the top or the end; the
    catalogue's parent_byline) are exported WITHOUT body text and under a
    generic title ("పాఠకుల రచన", "పోటీ రచన", "బాలల రచన"); their pages stay
    in the edition PDF;
  * in the other pieces, lines that could name a person are dropped by
    default, and only the credited serial author's byline is kept: credit
    lines ("సమర్పణ :", "రచన :", "బొమ్మ :", also at the end of a long line),
    "<initials>. <name>, <place>." and "<name>, <place>." lines, a
    "శ్రీమతి <name>," block of roles at the top, sign-offs ("- ఆశీస్సులతో -
    <name>"), "<name> (<role>), <town>." lines, bylines at the end of a
    line after a wide gap or " - ", names from the catalogue's review list
    (catalogue/out/authors_review.csv, --review-csv) where a byline stands,
    winners lists and prize results ("మొదటి బహుమతి “<title>” ..."), lists
    of children closed by "మొదలైన ... పిల్లలు", letter signatures ("ఇట్లు"),
    mail headers ("From:"), the two lines either side of a child marker,
    and lines that the blanking left as no more than initials and blanks;
  * the edition's front matter (contents list and masthead, which name
    every contributor, children included) is exported without its text;
    the contents are in the catalogue;
  * detected author names are blanked ("…") wherever they occur: bodies,
    titles, series and catalogue text; initials with a short name ("కె.
    రవి") only together; a name that is a whole open title, or common
    words, is left alone. Children's names found in any child's byline
    (also glued, "సాయి<name>") and uncleared adults
    (catalogue/authors.local.json, --local-authors; matched with vowel
    length folded, and one letter off after initials or before their
    place) are blanked everywhere. Children named in running text are
    blanked too: "<name> అనే అబ్బాయి", a writer's own children and
    grandchildren ("మా అమ్మాయి <name>", "మా పిల్లలు (<name>, <name>)"),
    "<role> పాత్ర వేస్తున్న <name>", "ఒక అమ్మాయి పేరు <name>". Other adults
    named in running text follow ONE switch, the catalogue's
    settings.running_text_names in series.json ("children_and_uncleared":
    they stay; "unnamed": they are blanked too); --running-text-adults
    overrides it, the manifest records which, and load-d1.mjs refuses a
    remote load when the export and series.json disagree;
  * catalogue entries that carry a school grade are dropped.
Contact details are never exported, whatever the options: e-mail addresses,
UPI ids, phone and account numbers and bank details. A short line that has
one is dropped (an address block); in a longer line only the detail is cut.
What stays uncertain is resolved by dropping, not listed: privacy_review.json
lists only pieces that lost most of their text (to check nothing valuable
went) and the serial-author list (to confirm it), with review.html as a
local page to read them. `load-d1.mjs --remote` refuses an export with open
review items unless it is given --reviewed=<data_version> of this export, or
a reviewed.json next to it that records data_version and the SHA-256 of
privacy_review.json (manifest.json has both). It also needs sweep.json from
scripts/privacy_sweep.py (run at the end of the export unless --no-sweep):
an independent check with its own reference sets, which must find nothing.

--unsafe-include-all-authors, --keep-bylines and --keep-source-ids exist
only for local parity checks against the Python search; load-d1.mjs never
loads such an export into a remote database.

Usage:
  python3 scripts/export_d1.py path/to/ssbm_archive.db
  python3 scripts/export_d1.py path/to/ssbm_archive.db --check-db /tmp/check.sqlite
  python3 scripts/export_d1.py path/to/ssbm_archive.db --authors-allowlist path/to/catalogue.json
"""
from __future__ import annotations

import argparse
import bisect
import difflib
import hashlib
import html
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parents[1]
SITE_DIR = WORKER_DIR.parent
SCHEMA_DIR = WORKER_DIR / "schema"
DEFAULT_OUT = WORKER_DIR / ".d1-export"
DEFAULT_ISSUES_JSON = SITE_DIR / "src" / "data" / "issues.json"
DEFAULT_SEARCH_REPO = SITE_DIR.parent / "ssbm-extraction-index-search"

# D1 limit is 100,000 bytes per statement; leave room for the INSERT prefix.
DEFAULT_MAX_STATEMENT_BYTES = 90_000
# FTS5 leaf page size in bytes (FTS5's own default is 4050). D1 bills rows,
# and every index page is one row of the *_data table, so larger pages mean
# fewer rows read per query and fewer rows written per import.
DEFAULT_PGSZ = 16_000
# Row ids are year * ID_STRIDE + n (see src/search.ts, YEAR_ID_STRIDE).
ID_STRIDE = 100_000

SLUG_RE = re.compile(r"^(0[1-9]|1[0-2]|special-[a-z0-9]+(?:-[a-z0-9]+)*)$")
EDITION_ID_RE = re.compile(r"^(\d{4})-(.+)$")
# Highlight markers used by the Worker (U+0002/U+0003) and other control
# characters must not occur in indexed text.
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def telugu_tokenchars() -> str:
    """Same token characters as db_manager._telugu_tokenchars()."""
    return "".join(chr(c) for c in range(0x0C00, 0x0C80))


def render_template(name: str, pgsz: int) -> str:
    text = (SCHEMA_DIR / name).read_text(encoding="utf-8")
    return text.replace("{{TELUGU_TOKENCHARS}}", telugu_tokenchars()).replace("{{PGSZ}}", str(pgsz))


def sql_literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return CONTROL_RE.sub(" ", unicodedata.normalize("NFC", value))


def clean_name(name: str) -> str:
    """Like author_tagger._clean_author_name, plus whitespace folding."""
    name = re.sub(r"^[-–—\s]+", "", name.strip())
    name = name.strip(" .,-–—")
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", name))


def load_normalizer(search_repo: Path):
    """telugu_normalize.normalize_telugu_text from the search repo, if present.

    Used only to locate page boundaries inside article bodies; NFC is the
    fallback. Loaded by file path so no other module of that repo runs.
    """
    path = search_repo / "telugu_normalize.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_ssbm_telugu_normalize", path)
    if not spec or not spec.loader:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:  # noqa: BLE001 - optional helper
        return None
    return getattr(module, "normalize_telugu_text", None)


# ---------------------------------------------------------------- page map


def page_starts_for(body: str, page_blocks: list[tuple[int, list[str]]], normalize) -> list[list[int]]:
    """[[page, offset], ...]: where each page's text begins inside the body.

    Article bodies are the page blocks joined in page order, so the first
    block of each page that can be found (from the previous page onward)
    marks that page's start. Pages that cannot be located are left out; the
    Worker then attributes their text to the previous page.
    """
    starts: list[list[int]] = []
    cursor = 0
    for page, blocks in page_blocks:
        found = None
        for raw in blocks:
            for variant in _candidates(raw, normalize):
                pos = body.find(variant, cursor)
                if pos != -1:
                    found = pos
                    break
            if found is not None:
                break
        if found is None:
            continue
        starts.append([page, found])
        cursor = found
    return starts


def _candidates(raw: str, normalize) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    out = []
    for line in text.splitlines():
        line = line.strip()
        if len(line) < 6:
            continue
        forms = [unicodedata.normalize("NFC", line)]
        if normalize:
            try:
                forms.insert(0, normalize(line))
            except Exception:  # noqa: BLE001
                pass
        for form in forms:
            form = form[:80]
            if form and form not in out:
                out.append(form)
        if len(out) >= 4:
            break
    return out


# ---------------------------------------------------------------- edits


def apply_edits(text: str, edits: list[tuple[int, int, str]]):
    """Applies sorted, non-overlapping (start, end, replacement) edits.

    Returns the new text and a function mapping an old offset to the new
    one (an offset inside an edited span maps to the start of its
    replacement), used to keep the page map in step.
    """
    out = []
    spans = []  # (old_start, old_end, new_start, new_len)
    pos = delta = 0
    for start, end, rep in edits:
        out.append(text[pos:start])
        out.append(rep)
        spans.append((start, end, start + delta, len(rep)))
        delta += len(rep) - (end - start)
        pos = end
    out.append(text[pos:])
    starts = [s[0] for s in spans]

    def remap(offset: int) -> int:
        i = bisect.bisect_right(starts, offset) - 1
        if i < 0:
            return offset
        start, end, new_start, new_len = spans[i]
        if offset < end:
            return new_start
        return offset - end + new_start + new_len

    return "".join(out), remap


def merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


# ---------------------------------------------------------------- privacy

TE = "\u0c00-\u0c7f"
_WORD_CHARS = TE + "A-Za-z0-9\u200c\u200d"
BEFORE = "(?<![" + _WORD_CHARS + "])"
AFTER = "(?![" + _WORD_CHARS + "])"
WORD_RE = re.compile("[" + TE + "\u200c\u200d]+|[A-Za-z]+")
# Between the words of a name: spaces, initials' dots, double danda, and
# the odd number or hyphen ("<name> 10వ <place>", "<name>-<name>").
NAME_SEP = r"[\s.॥\d\-–]*"
BLANK = "…"

# Spellings of one name differ in vowel length ("<name>" with or without ా,
# ి/ీ, ు/ూ, ె/ే, ొ/ో), in ఱ/ర and in joiners. Uncleared adults' names are
# matched on this folded form, so a variant spelling is blanked too.
_FOLD = str.maketrans({
    "\u0c3e": None, "\u0c40": "\u0c3f", "\u0c42": "\u0c41", "\u0c47": "\u0c46", "\u0c4b": "\u0c4a",
    "\u0c06": "\u0c05", "\u0c08": "\u0c07", "\u0c0a": "\u0c09", "\u0c0f": "\u0c0e", "\u0c13": "\u0c12",
    "\u0c31": "\u0c30", "\u200c": None, "\u200d": None,
})


def fold(text: str) -> str:
    return text.translate(_FOLD)


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """The folded text and, for each of its characters, the offset of the
    character it came from (plus one past the end)."""
    out: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        f = ch.translate(_FOLD)
        if f:
            out.append(f)
            where.append(i)
    where.append(len(text))
    return "".join(out), where


def within_one_edit(a: str, b: str) -> bool:
    """Do a and b differ by at most one inserted, deleted or changed character?"""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]

ORDINALS = (
    "ఒకటవ|రెండవ|మూడవ|నాల్గవ|నాలుగవ|ఐదవ|అయిదవ|ఆరవ|ఏడవ|ఎనిమిదవ|తొమ్మిదవ|పదవ|పదకొండవ|పన్నెండవ"
    # spoken forms: "ఆరో తరగతి", "ఏడోక్లాసు"
    "|ఒకటో|రెండో|మూడో|నాలుగో|నాల్గో|ఐదో|అయిదో|ఆరో|ఏడో|ఎనిమిదో|తొమ్మిదో|పదో|పదకొండో|పన్నెండో"
)
# A school grade: "9వ తరగతి", "10 వ. తరగతిలో", "పదవ తరగతి", "ఆరోతరగతి", "8వ
# క్లాసు", "7th class", "VII Std", "CLASS- VII". A bare "తరగతి" ("class") is
# ordinary text.
GRADE_RE = re.compile(
    r"(?:\d{1,2}\s*(?:వ\.?|th|st|nd|rd)?\s*\.?\s*|(?:" + ORDINALS + r")\s*)(?:తరగతి|క్లాసు|క్లాస్|క్లాస)"
    + "|" + BEFORE + r"(?:\d{1,2}\s*(?:st|nd|rd|th)?|[IVX]{1,4})\s*\.?\s*(?:class|std)" + AFTER
    + "|" + BEFORE + r"(?:class|std)\s*[-–:.]?\s*(?:[IVX]{1,4}|\d{1,2})" + AFTER,
    re.IGNORECASE,
)
# "Student", also as often misspelt with ధ (విద్యార్ధి).
STUDENT_WORD = r"విద్యార్[థధ]ి"
# "Students" ("విద్యార్థులు", "విద్యార్థినులు", "విద్యార్థులము"), both spellings.
STUDENT_PLURAL = r"విద్యార్[థధ](?:ులు|ినులు|ులము|ులం)"
STUDENT_PLURAL_RE = re.compile(STUDENT_PLURAL)
# "<names> (బాలవికాస్ విద్యార్థులు) <town>.": a group byline.
STUDENT_GROUP_RE = re.compile(r"\(\s*(?:బాలవికాస్?\s*)?" + STUDENT_PLURAL + r"\s*\)")
# A student byline: "బాలవికాస్ విద్యార్థిని", "విద్యార్థి, <town>",
# "గ్రూప్-9" or "బాలవికాస్ ద్వితీయవర్గం, <town>" (Balvikas group). Not
# "విద్యార్థిగా" ("as a student") or "ద్వితీయవర్గం పాఠాలు", which are running text.
STUDENT_RE = re.compile(
    r"బాలవికాస్?\s*(?:" + STUDENT_WORD + r"(?:ని|నీ)?(?![" + TE + r"])|గ్రూప[్ు]|group)"
    + r"|[,(:]\s*(?:పూర్వ)?" + STUDENT_WORD + r"(?:ని|నీ)?\s*[,.)]"
    + r"|(?:పూర్వ)?" + STUDENT_WORD + r"(?:ని|నీ)?\s*,"
    + r"|(?:గ్రూప[్ు]|" + BEFORE + r"group)\s*[-–]?\s*\d"
    + r"|(?:బాలవికాస్?\s*,?\s*)?(?:ప్రథమ|ద్వితీయ|తృతీయ)\s*వర్గ(?:ం|ము)\s*(?:[,.]|$)",
    re.IGNORECASE,
)
STUDENT_MAX_LINE = 90
# A child's byline that opens with a child's title of address: "చి॥ <name>",
# "కుమారి <name>" (adult given names end in -కుమారి, so only as the first
# word), "కు. <name>", "Master <name>".
CHILD_TITLE_RE = re.compile(
    r"^\s*[-–—(\[]*\s*(?:(?:కుమారి|మాస్టర్|మాష్టర్|బేబీ)(?![" + TE + r"])|(?:కు|చి)\s*(?:॥|ll|\.)"
    + r"|(?:kum|kumari|chi|master|baby)\b\.?)",
    re.IGNORECASE,
)
CHILD_TITLE_MAX_LINE = 60
# A child's age closing a short byline: "<name>, 9 సం॥", "<name> (10 ఏళ్ళు),",
# "వయస్సు : 8". An age inside running text ("1975 సం॥ లో") is not one.
AGE_BYLINE_RE = re.compile(
    r"(?:^|[,(]\s*)\d{1,2}\s*(?:సం\s*॥|సంll|సం\s*\.|సంవత్సరాలు|సంవత్సరములు|ఏళ్ళు|ఏళ్లు|years?)\s*\)?\s*[,.]?\s*$"
    + r"|(?:వయస్సు|వయసు)\s*[:\-]?\s*\d{1,2}\s*(?:సం\S*|ఏళ్ళు|ఏళ్లు)?\s*[,.)]?\s*$",
    re.IGNORECASE,
)
AGE_BYLINE_MAX_LINE = 50
# Wider net for the review list, on short lines only (long lines are
# running text): any form of "class", "student" or a Balvikas group
# ("ద్వితీయ వర్గం"), or an age ("12 సం॥").
REVIEW_CLASS_RE = re.compile(
    r"తరగతి|" + STUDENT_WORD + r"|(?:ప్రథమ|ద్వితీయ|తృతీయ)\s*వర్గ|" + BEFORE + r"(?:class|std)" + AFTER,
    re.IGNORECASE,
)
REVIEW_AGE_RE = re.compile(r"\d{1,2}\s*(?:సంవత్సరా|సం॥|సం\.|ఏళ్ల|ఏండ్ల|years)", re.IGNORECASE)
REVIEW_MAX_LINE = 50
# Short dash-led attribution line, as in author_tagger._DASH_AUTHOR.
DASH_BYLINE_RE = re.compile(r"^\s*[-–—]{1,2}\s*([^\n\-–—]{2,60}?)\s*\.?\s*$")
# A byline split over lines: "<name>,\n3వ తరగతి,\n<town>." The nearest
# non-empty line before or after a line dropped for a grade or a student
# marker is dropped too when it is this short and looks like part of a
# byline: no sentence end (or a comma at the end, or "<name>, <place>"),
# or the dropped line starts with the marker, so the name must be on the
# line before it.
NEIGHBOUR_MAX_CHARS = 40
NEIGHBOUR_MAX_WORDS = 5
NEIGHBOUR_NAME_MAX = 30
SENTENCE_END_RE = re.compile(r"[.?!।॥\"”’)]\s*$")
_TE_WORD = "[" + TE + "\u200c\u200d]"
# A standalone byline: "<initials>. <name>[ <name>], <place>." with optional
# dash, role ("సేకరణ :") and title of address ("శ్రీమతి"). Initials, a role or
# a title is required: "<word> <word>, <word>." alone is too often a verse.
_HON = r"(?:శ్రీమతి|శ్రీ|కుమారి|కు|చి|డా|డాక్టర్|మాస్టర్|బేబీ|sri|smt|dr|kum)(?:[.॥:]+\s*|\s+)"
_ROLE_WORDS = r"(?:రచన|రచయిత్రి|రచయిత|సేకరణ|సమర్పణ|సంకలనం|కూర్పు|అనువాదం|సహకారం|కవిత|చిత్రం|చిత్రాలు|బొమ్మలు)"
_ROLE = _ROLE_WORDS + r"\s*[:ః\-–]{1,2}\s*"
# An initial: a Telugu letter name ("కె.", "ఎస్.", also the longer "హెచ్.",
# "ఎక్స్.", "డబ్ల్యు.") or a capital letter.
_INITIAL = r"(?:సిహెచ్|హెచ్|ఎక్స్|డబ్ల్యు|డబ్ల్యూ|జెడ్|క్యూ|[" + TE + r"]{1,3}|Ch|[A-Z])\s*[.॥]\s*"
_WORD2 = r"(?:" + _TE_WORD + r"{2,}|[A-Za-z]{2,})"
# One place of a byline ("నగరం", "ప.గో.జిల్లా", "<town>-<area>", "<town>-2",
# "<town> - 100 001"); a byline may list up to three ("<town>, <district>, <state>.").
_PLACE = (r"(?:(?:" + _INITIAL + r")*" + _WORD2 + r"(?:[\s\-]+(?:" + _INITIAL + r")*" + _WORD2 + r"){0,2}"
          + r"(?:\s*[-–]\s*\d{1,3}(?:\s?\d{3})?)?"
          + r"|(?:" + _INITIAL + r"){1,3})")
_PLACES = r"\s*,\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r"){0,2}\s*[.,]?\s*$"
BYLINE_SHAPE_RE = re.compile(
    r"^\s*[-–—]*\s*(?P<role>" + _ROLE + r")?(?P<hon>" + _HON + r")?"
    + r"(?P<name>(?P<initials>(?:" + _INITIAL + r"){1,3})?" + _TE_WORD + r"{2,}(?:\s+" + _TE_WORD + r"{2,}){0,2})"
    + _PLACES,
    re.IGNORECASE,
)
BYLINE_SHAPE_MAX_LINE = 60
# The first line of a byline split over two lines: "<initials>. <name>[ <name>],"
# (initials or a title required), dropped with the short place line after it.
# With initials it goes whatever follows (a line that is only a name), and
# so does a short line after it that does not end a sentence ("<area> నగర్").
SPLIT_BYLINE_RE = re.compile(
    r"^\s*[-–—]*\s*(?:" + _ROLE + r")?(?:(?:" + _HON + r")(?:" + _INITIAL + r"){0,3}|(?:" + _INITIAL + r"){1,3})"
    + _TE_WORD + r"{2,}(?:\s+" + _TE_WORD + r"{2,}){0,2}\s*,\s*$",
    re.IGNORECASE,
)
SPLIT_INITIALS_RE = re.compile(
    r"^\s*[-–—]*\s*(?:" + _INITIAL + r"){1,3}" + _TE_WORD + r"{2,}(?:\s+" + _TE_WORD + r"{2,}){0,2}\s*,\s*$"
)
SPLIT_REST_WORDS = 4
# "<name> <surname>, <town>." without initials or a title: in running text
# this is often verse, so it counts as a byline only among the first
# HEAD_BYLINE_LINES or last TAIL_BYLINE_LINES non-empty lines of a piece,
# where bylines are printed, with two or more distinctive words before the comma.
EDGE_BYLINE_RE = re.compile(
    r"^\s*[-–—]*\s*(?P<name>" + _TE_WORD + r"{2,}(?:\s+" + _TE_WORD + r"{2,}){1,2})"
    + r"\s*,\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r")?\s*\.?\s*$"
)
EDGE_BYLINE_MAX = 45
EDGE_BYLINE_WORDS = 5
HEAD_BYLINE_LINES = 3
TAIL_BYLINE_LINES = 2
PLACE_LINE_RE = re.compile(r"^\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r")?\s*[.,]?\s*$")
PLACE_LINE_MAX = 30
# In children's and readers' sections and competition entries (protected,
# see Protection) any short "<name>, <place>" line, or "<initials>. <name>",
# also after a short label ("ప్రథమ బహుమతి : <name>, <town>."), is taken for a
# byline: nobody is named there (decision D).
PROTECTED_NAME_LINE_RE = re.compile(
    r"^\s*[-–—]*\s*(?:" + _ROLE + r"|[^:ః\d]{1,24}[:ః]\s*)?(?P<name>(?:" + _HON + r")?(?:" + _INITIAL + r"){0,4}" + _WORD2
    + r"(?:\s+(?:" + _INITIAL + r"){0,2}" + _WORD2 + r"){0,3})"
    + r"(?:\s*,(?:\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r")*)?\s*,?\s*\.?"
    + r"|\s+[-–]\s+" + _PLACE + r"(?:\s*,\s*" + _PLACE + r")*\s*\.?"
    + r"|(?P<bare>\s*\.?))\s*$",
    re.IGNORECASE,
)
PROTECTED_NAME_LINE_MAX = 50
# A longer one only as a full byline: a name of at most three words, two or
# more places, and a full stop ("<name> <surname>, <area>, <town>, <district>.").
PROTECTED_LONG_LINE_MAX = 90
# A list number in front of a protected name line ("1. <name>, <town>.").
LIST_NUMBER_RE = re.compile(r"^\s*\d{1,3}\s*[.)]\s*")
# Near a story-competition label: the line(s) right after it (or just before
# it) that are this short are the entrant's byline.
COMPETITION_BYLINE_MAX = 50
COMPETITION_BYLINE_WORDS = 6
# A prize line anywhere ("ప్రథమ బహుమతి : <name>, <town>.", "2వ బహుమతి -
# <name>"): prize winners are competition entrants and never named
# (decision D); so are the numbered winners on the next lines ("1. <initials>.
# <name>, ‘<title>’").
PRIZE_LABEL_RE = re.compile(
    r"(?:ప్రథమ|ద్వితీయ|తృతీయ|మొదటి|రెండవ|మూడవ|నాల్గవ|ప్రత్యేక|ప్రోత్సాహక|కన్సొలేషన్|కన్సోలేషన్|consolation"
    + r"|" + BEFORE + r"\d{1,2}\s*వ)\s*[బభ]హుమత(?:ి\S*|ులు)\s*[:\-–ః]"
    # a list of winners: "పోటీ విజేతలు : 1. ...", "బహుమతులు :", "... విజేతలు" closing its line
    + r"|" + BEFORE + r"(?:విజేతలు|[బభ]హుమతులు)\s*(?:[:\-–ః]|$)",
    re.IGNORECASE,
)
NUMBERED_NAME_RE = re.compile(r"(?<!\d)\d{1,2}\s*[.)]\s*(?:" + _INITIAL + r"){1,4}" + _WORD2)
PRIZE_LINE_MAX = 120
PRIZE_FOLLOW_LINES = 3
# A bare list number on a line of its own ("1."), the winner's name being on
# the next line.
BARE_NUMBER_RE = re.compile(r"^\s*\d{1,3}\s*[.)]?\s*$")
# A list item number inside a line ("1. <name>, 2. <name>"), and the line
# of two or more numbered names, one of them with initials: a list of
# winners or entrants ("1. <initials>. <name>, <town>, 2. <name>, ...").
LIST_ITEM_RE = re.compile(r"(?<![\d.])\d{1,2}\s*[.)]\s*(?=\S)")
# A dash-led byline longer than DASH_BYLINE_RE allows: "- <name>, <role>,
# <place>, <place>.", "-<initials>. <name>, <place> బాలవికాస్ కేంద్రం, <area>,
# <district>.", "- సమర్పణ : <name>, <name>, <town>.", "- <name>, <name>, ...
# - బాలవికాస్ గురువులు." It needs a comma list of short parts (no part over
# DASH_LIST_PART_WORDS words, no digits) and a sign of a byline: initials,
# a title of address, a role or a byline word (BYLINE_ROLE_RE). Prose lines
# that open with a dash (a word broken at the line end, a list of terms)
# have long parts or none of those signs.
DASH_LIST_MAX = 120
DASH_LIST_PART_WORDS = 5
BYLINE_ROLE_RE = re.compile(
    r"కన్వీనర్|కన్వీనరు|గురువు|గురువులు|సమితి|కేంద్రం|జిల్లా|అధ్యక్ష|కార్యదర్శి|ఇన్\u200c?చార్జ్|ఇంచార్జ్"
    r"|కో-?ఆర్డినేటర్|కోఆర్డినేటర్|సభ్యులు|ఉపాధ్యాయ|ప్రధానోపాధ్యాయ|లెక్చరర్|రిటైర్డ్|విశ్రాంత|ప్రేమతో"
    r"|సేవలో|" + _ROLE_WORDS
)
# "<name>, <name>, ... - బాలవికాస్ గురువులు.": a list of names closed by a role.
ROLE_LIST_END_RE = re.compile(
    r"[-–]\s*(?:బాలవికాస్\s*)?(?:గురువు|గురువులు|కన్వీనర్|సభ్యులు|కార్యకర్తలు|సేవాదళ్\s*సభ్యులు)\s*\.?\s*$"
)
# A short line that opens with a role ("సమర్పణః <name>, <town>.", "(సమర్పణః
# <source>, <initials>.<name>,", "బొమ్మలు : <name>"): a credit line.
ROLE_LINE_RE = re.compile(r"^\s*[-–—(\[]*\s*" + _ROLE)
ROLE_LINE_MAX = 70
# "<initials>. <name>" anywhere in a line.
INITIALS_NAME_RE = re.compile(BEFORE + r"(?:" + _INITIAL + r"){1,4}" + _TE_WORD + r"{2,}")
# A byline-shaped name found in at most this many editions is a one-off
# contributor (the export reports how many were rare and how many recur).
RARE_NAME_EDITIONS = 2

# Lowercased. Words that are not a person's own name: titles of address,
# names of the Divine (a dash line "- బాబా." quotes Him; it is kept), and
# words that bylines use around names.
HONORIFICS = {
    "శ్రీ", "శ్రీమతి", "కుమారి", "చి", "డా", "డాక్టర్", "గారు",
    "sri", "shri", "smt", "dr", "kum", "kumari", "mr", "mrs", "ms", "prof", "master", "baby",
}
HOLY = {
    "బాబా", "స్వామి", "సాయి", "సత్యసాయి", "సత్య", "శ్రీ", "భగవాన్", "భగవాన్\u200c", "సాయిబాబా", "షిర్డీ",
    "శిరిడీ", "సాయినాథ్", "సాయిరాం", "సాయిరామ్", "బాబావారు", "స్వామివారు",
    "sai", "baba", "sathya", "satya", "swami", "bhagawan", "bhagavan", "sri", "shirdi", "ram", "rama", "sairam",
    "jai", "om", "రాం", "జై",
    # the Guru mantra ("తస్మై శ్రీ గురవే నమః"), which the author tagger once took for a name
    "గురవే", "నమః", "గురవేనమః",
}
BYLINE_WORDS = {
    "బాలవికాస్", "బాలవికాస", "గ్రూప్", "విద్యార్థి", "విద్యార్థిని", "విద్యార్థులు", "విద్యార్ధి", "విద్యార్ధిని",
    "తరగతి", "సం",
    "సేకరణ", "సంకలనం", "రచన", "కవిత", "కథ", "అనువాదం", "గురువు", "గురు", "సంపాదకులు", "ఎడిటర్",
    "balvikas", "balavikas", "group", "class", "std", "editor",
}
STOP_WORDS = HONORIFICS | HOLY | BYLINE_WORDS
# The author tagger also tags common words and phrases ("ఇంకా ఉంది", "to be
# continued"). Blanking those would cut ordinary text out of search, so
# they are listed for review instead: a one-word name found in more
# articles than COMMON_WORD_ARTICLES, or a longer one found in more
# editions than FREQUENT_EDITIONS whose every word is used far more widely
# than the name itself (in more than COMMON_PHRASE_FACTOR times as many
# articles, and more than COMMON_PHRASE_WORD_ARTICLES). A real name's own
# words occur mostly where the name does, so frequent names are blanked.
COMMON_WORD_ARTICLES = 10
FREQUENT_EDITIONS = 6
COMMON_PHRASE_WORD_ARTICLES = 40
COMMON_PHRASE_FACTOR = 2
# Recurring section titles ("మెదడుకు మేత", a puzzle page) and famous people
# quoted in the magazine ("స్వామి వివేకానంద") are tagged as names too. A
# "name" whose words occur, in order, in article titles, series or
# catalogue headings of at least this many editions is a title: not
# blanked. Wherever a name that is not blanked stands as a byline would (a
# short line, next to a comma or dash, or alone; see in_byline_position),
# the line is dropped (name_line_drops).
TITLE_PHRASE_EDITIONS = 2
# An initial and a short name ("కె. రవి") make a name pattern when the
# whole name has at least this many code points.
INITIALS_NAME_MIN_CODEPOINTS = 5


def code_points(s: str) -> int:
    return len(s)


def is_stop(word: str) -> bool:
    return word.lower() in STOP_WORDS


def name_words(name: str) -> list[str]:
    """The words of a detected name: the part before any comma (class and
    town follow it), without titles of address."""
    text = clean_name(name).strip("()[]{}‘’“”'\" ")
    text = re.split(r"[,:;(/]|\s[-–—]\s", text)[0]
    words = WORD_RE.findall(text)
    while words and words[0].lower() in HONORIFICS:
        words.pop(0)
    while words and words[-1].lower() in HONORIFICS:
        words.pop()
    return words


@dataclass
class NamePattern:
    index: int
    words: tuple
    regex: re.Pattern
    single: bool
    editions: set = field(default_factory=set)
    articles: int = 0
    occurrences: int = 0
    blank: bool = True
    reason: str = ""
    # The source has this name on a grade or student line (a child's byline).
    on_marker_line: bool = False


def name_forms_of(name: str) -> tuple[tuple, tuple]:
    """(all words, significant words) of a name: significant words have 3 or
    more code points and are not titles, holy names or byline words."""
    words = name_words(name)
    return tuple(words), tuple(w for w in words if code_points(w) >= 3 and not is_stop(w))


class Approved:
    """Names that may stay (serial authors from --authors-allowlist).

    A name matches with all its words ("కె. రమేష్" = "కె.రమేష్"), or with two or
    more significant words. A spelling of one word never matches, not even
    itself: a child with the same first name as a serial author stays
    blanked, so one-word aliases in the allowlist are ignored.
    """

    def __init__(self, names: set[str] = frozenset(), display: dict | None = None):
        self.names = {clean_name(n) for n in names}
        display = display or {}
        self.full: dict[tuple, str] = {}
        self.significant: dict[tuple, str] = {}
        self.display: dict[str, str] = {}
        for name in sorted(self.names):
            shown = display.get(name, name)
            words, significant = name_forms_of(name)
            if len(words) < 2:
                continue
            self.display[name] = shown
            self.full.setdefault(words, shown)
            if len(significant) >= 2:
                self.significant.setdefault(significant, shown)
        # Regexes for finding an approved name inside a byline line. Names
        # of only holy words and titles ("సత్యసాయి బాబా") are not bylines of
        # a person to protect, so they are left to the other rules.
        self.patterns: list[tuple[tuple, re.Pattern, str]] = []
        for words, shown in sorted({**self.significant, **self.full}.items()):
            if not any(code_points(w) >= 3 and not is_stop(w) for w in words):
                continue
            body = NAME_SEP.join(re.escape(w) for w in words)
            self.patterns.append((words, re.compile(BEFORE + body + AFTER), shown))

    def __bool__(self) -> bool:
        return bool(self.names)

    def display_for(self, name: str) -> str | None:
        """The serial author's name to show for a matching spelling, or None."""
        if clean_name(name) in self.display:
            return self.display[clean_name(name)]
        words, significant = name_forms_of(name)
        if len(words) >= 2 and words in self.full:
            return self.full[words]
        if len(significant) >= 2 and significant in self.significant:
            return self.significant[significant]
        return None

    def __contains__(self, name: str) -> bool:
        return self.display_for(name) is not None

    def names_in(self, text: str) -> set[str]:
        """The serial authors whose names occur anywhere in text."""
        present = set(WORD_RE.findall(text))
        return {shown for words, regex, shown in self.patterns if words[0] in present and regex.search(text)}

    def spans_in(self, text: str) -> list[tuple[int, int]]:
        """Where serial authors' names occur in text."""
        present = set(WORD_RE.findall(text))
        return [m.span() for words, regex, _ in self.patterns if words[0] in present for m in regex.finditer(text)]

    def byline_display(self, line: str) -> str | None:
        """The serial author whose byline this short line is, or None: the
        whole line is the name (after a dash or a role such as "సేకరణ :"), or
        the name stands where a byline has it ("సహకారం : శ్రీమతి <name>, <town>.")."""
        text = line.strip()
        if not self.display or len(text) > NAME_LINE_MAX:
            return None
        m = DASH_BYLINE_RE.match(text)
        candidate = re.sub("^" + _ROLE, "", (m.group(1) if m else text).strip(), flags=re.IGNORECASE)
        if name_forms_of(candidate)[1]:
            shown = self.display_for(candidate)
            if shown:
                return shown
        if len(text.split()) > APPROVED_BYLINE_MAX_WORDS:
            return None
        present = set(WORD_RE.findall(text))
        for words, regex, shown in self.patterns:
            if words[0] not in present:
                continue
            for hit in regex.finditer(text):
                if re.match(r"[\s.]*[,\-–—:]", text[hit.end():]) or re.search(r"[,\-–—:ః][\s.]*$", text[: hit.start()]):
                    return shown
                rest = text[: hit.start()] + " " + text[hit.end():]
                if sum(1 for w in WORD_RE.findall(rest) if code_points(w) >= 3 and not is_stop(w)) <= 1:
                    return shown
        return None


def build_name_patterns(names: set[str], allowed: Approved | set[str]) -> list[NamePattern]:
    """Regexes for detected names. Initials and spacing may vary ("కె.రమేష్",
    "కె. రమేష్"); the last word of a multi-word name may carry a Telugu case
    ending ("రమేష్‌కు"), and the first may be glued to the word before it
    (the PDF text layer sometimes loses the space). A one-word name must
    match a whole word. Initials with a short name ("కె. రవి") match only
    with the initials."""
    approved = allowed if isinstance(allowed, Approved) else Approved(set(allowed))
    sources: dict[tuple, bool] = {}
    for name in names:
        if name in approved:
            continue
        words, significant = name_forms_of(name)
        if not significant or sum(code_points(w) for w in significant) < 4:
            if (
                len(words) >= 2
                and code_points(words[-1]) >= 2
                and any(code_points(w) <= 2 for w in words[:-1])
                and sum(code_points(w) for w in words) >= INITIALS_NAME_MIN_CODEPOINTS
                and not all(is_stop(w) for w in words)
            ):
                sources[words] = False
            continue
        if len(words) >= 2 and words != significant:
            sources[words] = False
        if len(significant) >= 2:
            sources[significant] = False
        elif code_points(significant[0]) >= 4:
            sources[significant] = True
    patterns = []
    for words, single in sorted(sources.items(), key=lambda kv: (-sum(map(len, kv[0])), kv[0])):
        body = NAME_SEP.join(re.escape(w) for w in words)
        head = BEFORE if single or code_points(words[0]) < 3 else ""
        tail = AFTER if single or code_points(words[-1]) < 3 else ""
        patterns.append(NamePattern(len(patterns), words, re.compile(head + body + tail), single))
    return patterns


class NameBlanker:
    def __init__(self, patterns: list[NamePattern]):
        self.patterns = patterns
        self.by_first: dict[str, list[NamePattern]] = {}
        for p in patterns:
            self.by_first.setdefault(p.words[0], []).append(p)

    def spans(self, text: str, active_only: bool = True) -> list[tuple[int, int, NamePattern]]:
        if not text or not self.by_first:
            return []
        words = set(WORD_RE.findall(text))
        out = []
        for first in words & self.by_first.keys():
            for p in self.by_first[first]:
                if active_only and not p.blank:
                    continue
                out.extend((m.start(), m.end(), p) for m in p.regex.finditer(text))
        return out

    def blank_with_map(self, text: str):
        """Blanks every active name; returns (text, count, offset map).

        Repeats until nothing matches: blanking "X Y" in "X YZ W" frees the
        word boundary in front of "Z W", which may be another name.
        """
        maps = []
        count = 0
        for _ in range(5):
            spans = merge_spans([(s, e) for s, e, _ in self.spans(text)])
            if not spans:
                break
            # A name over a line break keeps the break ("<name>\n<name>" -> "…\n…").
            text, remap = apply_edits(text, [(s, e, "\n".join(BLANK if part.strip() else part
                                                              for part in text[s:e].split("\n")))
                                             for s, e in spans])
            maps.append(remap)
            count += len(spans)

        def remap_all(offset: int) -> int:
            for m in maps:
                offset = m(offset)
            return offset

        return text, count, remap_all

    def blank(self, text: str) -> tuple[str, int]:
        new, count, _ = self.blank_with_map(text)
        return new, count


def only_stop_words(text: str) -> bool:
    words = WORD_RE.findall(text)
    return bool(words) and all(is_stop(w) for w in words)


def has_content(text: str) -> bool:
    return any(code_points(w) >= 2 for w in WORD_RE.findall(text.replace(BLANK, " ")))


NAME_LINE_MAX = 60
# A short line naming a serial author where a byline would ("సహకారం :
# శ్రీమతి <name>, <town>.") has at most this many words.
APPROVED_BYLINE_MAX_WORDS = 8


def byline_shape(line: str) -> str | None:
    """The name of a standalone byline ("<initials>. <name>, <place>."), or None."""
    text = line.strip()
    if len(text) > BYLINE_SHAPE_MAX_LINE:
        return None
    m = BYLINE_SHAPE_RE.match(text)
    if not m or not (m.group("initials") or m.group("hon") or m.group("role")):
        return None
    name = m.group("name")
    words = WORD_RE.findall(name)
    if not words or all(is_stop(w) for w in words if code_points(w) >= 3):
        return None
    return clean_name(name)


def _significant_words(text: str) -> list[str]:
    return [w for w in WORD_RE.findall(text) if code_points(w) >= 3 and not is_stop(w)]


# Pronouns and forms of address that put a line in a verse or a prayer.
VERSE_WORDS = {"నీవు", "నీకు", "నిన్ను", "నీదు", "నేను", "నాకు", "నన్ను", "మేము", "మాకు", "మమ్ము", "మనం", "మీరు",
               "మీకు", "తల్లి", "తల్లీ", "అమ్మా", "స్వామీ", "దేవా", "ప్రభూ"}


def protected_name_line(line: str) -> str | None:
    """In a protected piece: is this short line a byline ("<name>, <place>.",
    "<name> - <place>", "<name> <surname>,", "<initials>. <name>"), also
    after a list number (a prize list)? Other lines with digits (quiz
    answers, dates) are not. Returns the name part, or None."""
    text = line.strip()
    numbered = LIST_NUMBER_RE.match(text)
    if numbered:
        text = text[numbered.end():]
    if not text or len(text) > PROTECTED_LONG_LINE_MAX or re.search(r"\d", text):
        return None
    m = PROTECTED_NAME_LINE_RE.match(text)
    if not m or not _significant_words(m.group("name")):
        return None
    if any(w in VERSE_WORDS for w in WORD_RE.findall(text)):
        return None  # a verse line ("లక్ష పసుపు నోము - లక్షణముగ నీవు"), not "<name> - <place>"
    if len(text) > PROTECTED_NAME_LINE_MAX and (
        len(m.group("name").split()) > 3 or text.count(",") < 2 or not text.endswith(".") or m.group("bare") is not None
    ):
        return None
    if m.group("bare") is not None and not re.match(r"\s*(?:" + _HON + r"|" + _INITIAL + r")", m.group("name"),
                                                   re.IGNORECASE):
        # No comma: only with initials or a title of address ("ఝ. <name>").
        return None
    return m.group("name")


_PIN_SUFFIX_RE = re.compile(r"[-–]\s*\d{1,3}(?:\s?\d{3})?(?!\d)")


def comma_list_byline(line: str, need_sign: bool = True) -> bool:
    """A byline that lists names, roles and places and is longer than the
    other rules allow: dash-led ("- <name>, <role>, <place>.", "- సమర్పణ :
    <name>, <name>, <town>.", "<names>, ... - బాలవికాస్ గురువులు."), or, in a
    protected piece (need_sign False), also initials-led ("<initials>.
    <name>, <place> బాలవికాస్ కేంద్రం, <area>, <district>.") and without a
    byline sign. Every comma part is short and has no digits (a town's
    area or postal number aside)."""
    text = line.strip()
    if not text or len(text) > DASH_LIST_MAX:
        return False
    dash = re.match(r"[-–—]{1,2}\s*", text)
    role_end = ROLE_LIST_END_RE.search(text)
    initials_led = re.match(r"\(?\s*(?:" + _HON + r")?(?:" + _INITIAL + r"){1,4}" + _TE_WORD, text, re.IGNORECASE)
    if not (dash or role_end or (initials_led and not need_sign)):
        return False
    body = text[dash.end():] if dash else text
    body = re.sub(r"^\(?\s*" + _ROLE, "", body)
    if role_end:
        body = ROLE_LIST_END_RE.sub("", body)
    if re.search(r"\d", _PIN_SUFFIX_RE.sub("", body)):
        return False
    parts = [p.strip(" .()") for p in re.split(r"[,;]", body)]
    parts = [p for p in parts if p]
    if len(parts) < 2 or any(len(p.split()) > DASH_LIST_PART_WORDS for p in parts):
        return False
    if not any(len(WORD_RE.findall(p)) for p in parts) or only_stop_words(body):
        return False
    if not need_sign:
        return True
    return bool(
        role_end
        or INITIALS_NAME_RE.search(body)
        or re.search(BEFORE + _HON, body, re.IGNORECASE)
        or BYLINE_ROLE_RE.search(text)
    )


def role_line(line: str) -> bool:
    """A short credit line that opens with a role: "సమర్పణః <name>, <town>.",
    "(సమర్పణః <source>, <initials>.<name>,", "బొమ్మలు : <name>"."""
    text = line.strip()
    if len(text) > ROLE_LINE_MAX:
        return False
    m = ROLE_LINE_RE.match(text)
    if not m:
        return False
    rest = text[m.end():]
    return any(code_points(w) >= 2 for w in WORD_RE.findall(rest)) and not only_stop_words(rest)


def numbered_name_list(line: str) -> bool:
    """Two or more numbered items, one of them a name with initials: a list
    of winners or entrants ("1. <initials>. <name>, <town>, 2. <name>, ...")."""
    return len(LIST_ITEM_RE.findall(line)) >= 2 and bool(NUMBERED_NAME_RE.search(line))


def _marker_first(line: str) -> bool:
    """The grade or student marker opens the line ("3వ తరగతి,"), so the name is elsewhere."""
    m = GRADE_RE.search(line) or STUDENT_RE.search(line) or AGE_BYLINE_RE.search(line)
    return bool(m) and not re.search("[" + TE + "A-Za-z]{2,}", line[: m.start()])


def neighbour_is_byline(text: str, anchor: str, side: str) -> bool:
    """Is this line, next to a dropped grade/student line (anchor), part of the byline?"""
    t = text.strip()
    if not t or len(t) > NEIGHBOUR_MAX_CHARS or len(t.split()) > NEIGHBOUR_MAX_WORDS:
        return False
    if not any(code_points(w) >= 2 for w in WORD_RE.findall(t)) or only_stop_words(t):
        return False
    if t.endswith((",", ";", ":", "-", "–")) or not SENTENCE_END_RE.search(t):
        return True
    if "," in t or byline_shape(t):
        return True
    if side == "before" and (_marker_first(anchor) or (len(t) <= NEIGHBOUR_NAME_MAX and len(t.split()) <= 3)):
        # "<name> <surname>." on the line above the class: the rest of the byline.
        return True
    return side == "after" and anchor.rstrip().endswith((",", "-", "–"))


def _competition_byline(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > COMPETITION_BYLINE_MAX or len(t.split()) > COMPETITION_BYLINE_WORDS:
        return False
    return any(code_points(w) >= 2 for w in WORD_RE.findall(t)) and not only_stop_words(t)


@dataclass
class Protection:
    """Children's sections and story-competition entries, where the child
    rules hide byline-shaped lines that no adult marker clears (child_drops).
    The same rules as the search repo's catalogue (catalogue/series.json:
    series with a protected "audience", protected_title_patterns,
    competition_label_patterns), read from there when it is present (see
    load_protection)."""

    section_keys: tuple = ()
    title_res: tuple = ()
    competition_res: tuple = ()
    head_lines: int = 14
    source: str = "built-in"
    # section key -> the section's name, shown instead of a withheld title
    names: dict = field(default_factory=dict)

    def section(self, title: str | None, series: str | None) -> bool:
        """Is the piece in a protected section (by its series or title)?"""
        t, s = section_key(title), section_key(series)
        if s and any(s == k or s.startswith(k) for k in self.section_keys):
            return True
        if t and any(t.startswith(k) for k in self.section_keys):
            return True
        return any(rx.search(title or "") for rx in self.title_res)

    def public_title(self, title: str | None, series: str | None) -> str:
        """The title a protected piece is shown with. Its own title may name
        a child ("నా బొమ్మ-<name>, <town>"), so, as the catalogue does, it is
        withheld: a title that is only the section's name stays; otherwise
        the section's name, or the generic words a protected-title pattern
        matched ("పిల్లల కవితలు"), or BLANK."""
        t, s = section_key(title), section_key(series)
        if t and t in self.section_keys:
            return title or BLANK
        if s and any(s == k or s.startswith(k) for k in self.section_keys):
            return series or BLANK
        for k in sorted(self.section_keys, key=len, reverse=True):
            if t and t.startswith(k):
                return self.names.get(k, BLANK)
        for rx in self.title_res:
            m = rx.search(title or "")
            if m:
                return m.group(0).strip() or BLANK
        return BLANK

    def labels(self, texts: list[str]) -> list[tuple[int, int, int]]:
        """(first line, last line, end offset in the last line) of each
        competition label in the first head_lines non-empty lines. A label
        may run on into the next line, as the catalogue reads it, or over
        two more lines with the entrant's name printed inside it."""
        out = []
        head = texts[: self.head_lines]
        k = 0
        while k < len(head):
            line = head[k]
            found = None
            for span in (1, 2, 3):
                parts = texts[k: k + span]
                if len(parts) < span:
                    break
                joined = " ".join(parts)
                last_start = len(joined) - len(parts[-1])
                for rx in self.competition_res:
                    m = rx.search(joined)
                    if m and m.start() < len(line) and (span == 1 or m.end() > last_start):
                        found = (k, k + span - 1, m.end() - last_start)
                        break
                if found:
                    break
            if found:
                out.append(found)
                k = found[1] + 1
            else:
                k += 1
        return out


def section_key(text: str | None) -> str:
    """A title or series without spaces, joiners and punctuation, for matching."""
    return re.sub(r"[\s\u200c\u200d.,:;!?'\"‘’“”()\[\]\-–—]+", "", clean_text(text or ""))


# Built-in copy of the catalogue's rules (catalogue/series.json), used when
# that file is not available.
DEFAULT_PROTECTED_SECTIONS = (
    "నా బొమ్మ", "నా బొమ్మలు", "పిల్లలతో ముఖాముఖి", "ముఖాముఖి", "పల్లెసీమలు - పిల్లగాలులు",
    "క్విజ్ సమాధానాలు", "జవాబులు", "సమాధానాలు",
)
DEFAULT_PROTECTED_TITLE_PATTERNS = (
    r"(?:పిల్లల|బాలల|చిన్నారుల|విద్యార్థుల)\s*(?:పేజ[ీి]|రచనలు|కవితలు|కథలు|బొమ్మలు|చిత్రాలు|ముఖాముఖి)",
    r"విద్యార్థి(?:ని)?\s*అనుభవం",
    r"మా\s*అనుభవం",
    r"నేర్పిన\s*పాఠం",
    r"ఫలితాలు",
    r"విజేతలు",
    r"బహుమతి\s*పొందిన",
    r"మా\s*బొమ్మకు\s*మీ\s*(?:రచన|కథ)",
    r"బొమ్మ\s*మాది.{0,12}కథ\s*మీది",
    r"(?:పిల్లలు|బాలలు|చిన్నారులు|విద్యార్[థధ]ులు)\s*(?:గీసిన|వేసిన)\s*(?:చిత్రాలు|బొమ్మలు)",
    r"^\s*నా\s*బొమ్మ",
)
DEFAULT_COMPETITION_LABELS = (
    r"కథల\s*పోటీ.{0,60}(?:బహుమతి|ప్రచురణ|ఎన్నుకొ|ఎంపిక)",
    r"పోటీ.{0,40}బహుమతి\s*పొందిన",
)


# Protected in the export although the catalogue does not protect them:
# village and event reports that name the children taking part.
EXPORT_PROTECTED_SECTIONS = ("పల్లెసీమలు - పిల్లగాలులు", "పల్లె సీమలు - పిల్లగాలులు")
# More story-competition labels near the top of a piece ("మొదటి బహుమతి
# పొందిన మొదటి వర్గంలోని బొమ్మల కథ", a line ending "... బహుమతి పొందిన
# కథ"), used with the catalogue's own.
EXPORT_COMPETITION_LABELS = (
    r"[బభ]హుమతి\s*పొందిన.{0,40}కథ\s*[.:\]]?\s*$",
    r"వర్గంలోని.{0,30}కథ",
)


def _section_names(names) -> dict:
    out: dict = {}
    for name in names:
        if isinstance(name, str) and section_key(name):
            out.setdefault(section_key(name), name)
    return out


def default_protection() -> Protection:
    names = _section_names([*DEFAULT_PROTECTED_SECTIONS, *EXPORT_PROTECTED_SECTIONS])
    return Protection(
        tuple(sorted(names)),
        tuple(re.compile(p) for p in DEFAULT_PROTECTED_TITLE_PATTERNS),
        tuple(re.compile(p) for p in (*DEFAULT_COMPETITION_LABELS, *EXPORT_COMPETITION_LABELS)),
        names=names,
    )


def running_text_setting(path: Path | None) -> str | None:
    """settings.running_text_names of the catalogue's series.json, or None."""
    if not path or not path.is_file():
        return None
    value = (json.loads(path.read_text(encoding="utf-8")).get("settings") or {}).get("running_text_names")
    if value is not None and value not in RUNNING_TEXT_NAMES:
        raise SystemExit(f"{path}: settings.running_text_names must be one of {', '.join(RUNNING_TEXT_NAMES)}")
    return value


def load_protection(path: Path | None) -> Protection:
    """The catalogue's protection rules from its series.json, or the built-in copy."""
    if not path or not path.is_file():
        return default_protection()
    data = json.loads(path.read_text(encoding="utf-8"))
    settings = data.get("settings") or {}
    audiences = set(settings.get("protected_audiences") or ["children"])
    names: dict = {}
    for s in data.get("series") or []:
        if isinstance(s, dict) and s.get("audience") in audiences:
            for key, name in _section_names([s.get("name"), *(s.get("aliases") or [])]).items():
                names.setdefault(key, s.get("name") if isinstance(s.get("name"), str) else name)
    count = len(names)
    for key, name in _section_names(EXPORT_PROTECTED_SECTIONS).items():
        names.setdefault(key, name)
    titles = settings.get("protected_title_patterns")
    labels = settings.get("competition_label_patterns")
    return Protection(
        tuple(sorted(names)),
        tuple(re.compile(p) for p in (DEFAULT_PROTECTED_TITLE_PATTERNS if titles is None else titles)),
        tuple(re.compile(p) for p in (*(DEFAULT_COMPETITION_LABELS if labels is None else labels),
                                      *EXPORT_COMPETITION_LABELS)),
        int(settings.get("competition_label_head_lines", 14)),
        f"catalogue:{count}+export:{len(names) - count}",
        names,
    )


# Reasons of lines that anchor the neighbour rule (a child's byline).
CHILD_ANCHORS = ("grade", "student", "child", "age")


def byline_lines(
    body: str,
    names: set[str],
    name_forms: set[tuple] = frozenset(),
    approved: Approved | None = None,
    credited: set[str] | None = None,
    protected: bool = False,
    protection: Protection | None = None,
) -> list[tuple[int, int, str]]:
    """(start, end, reason) of whole lines to drop; end includes the newline.

    names: detected author names of this article (exact line match).
    name_forms: word tuples of every detected name; a short line that opens
    with one ("<name>, <town>.") is a byline.
    approved: serial authors (--authors-allowlist); a line that is only
    their byline is kept when credited (the display names this article is
    credited to; None: any serial author) names them, and dropped otherwise.
    protected: the piece is in a children's or readers' section; every
    short "<name>, <place>" line is dropped. A story-competition label near
    the top (protection.competition_res) also makes it protected, and the
    entrant's byline next to the label is dropped. Prize lines ("ప్రథమ
    బహుమతి : <name>") and the numbered winners after them go anywhere.
    Grade, student, child-title and age lines are always dropped, and so is
    the short line next to one when it looks like the rest of that byline.
    """
    approved = approved or Approved()
    protection = protection or default_protection()
    lines: list[tuple[int, int, str]] = []
    pos = 0
    for line in body.split("\n"):
        lines.append((pos, pos + len(line), line))
        pos += len(line) + 1
    reasons: list[str | None] = [None] * len(lines)
    nonempty = [i for i, (_, _, line) in enumerate(lines) if line.strip()]
    labels = protection.labels([lines[i][2] for i in nonempty])
    protected = protected or bool(labels)
    for i in nonempty:
        line = lines[i][2]
        size = len(line.strip())
        if GRADE_RE.search(line):
            reasons[i] = "grade"
        elif size <= STUDENT_MAX_LINE and (
            STUDENT_RE.search(line)
            or STUDENT_GROUP_RE.search(line)
            or (STUDENT_PLURAL_RE.search(line) and INITIALS_NAME_RE.search(line))
        ):
            reasons[i] = "student"
        elif size <= CHILD_TITLE_MAX_LINE and CHILD_TITLE_RE.search(line):
            reasons[i] = "child"
        elif size <= AGE_BYLINE_MAX_LINE and AGE_BYLINE_RE.search(line):
            reasons[i] = "age"
        elif approved and (shown := approved.byline_display(line)) is not None:
            if protected or (credited is not None and shown not in credited):
                reasons[i] = "serial_elsewhere"
        elif (names and clean_name(line) in names) or (
            name_forms and size <= NAME_LINE_MAX and tuple(name_words(line)) in name_forms
        ):
            reasons[i] = "name"
        elif byline_shape(line):
            reasons[i] = "byline"
        elif size <= PRIZE_LINE_MAX and numbered_name_list(line):
            reasons[i] = "competition"
        else:
            m = DASH_BYLINE_RE.match(line)
            if m and not only_stop_words(m.group(1)):
                reasons[i] = "dash"
            elif comma_list_byline(line):
                # A serial author named on it is credited by credit_names; the
                # line may name others too, so it goes.
                reasons[i] = "serial_elsewhere" if approved and approved.names_in(line) else "dash"
            elif role_line(line):
                reasons[i] = "serial_elsewhere" if approved and approved.names_in(line) else "byline"
            elif protected and (protected_name_line(line) or comma_list_byline(line, need_sign=False)):
                reasons[i] = "protected"
    # "<name> <surname>, <town>." at the top or the end of the piece.
    edges = nonempty[:HEAD_BYLINE_LINES] + nonempty[-TAIL_BYLINE_LINES:]
    for i in edges:
        text = lines[i][2].strip()
        short = len(text) <= EDGE_BYLINE_MAX and len(text.split()) <= EDGE_BYLINE_WORDS
        m = EDGE_BYLINE_RE.match(text) if short else None
        if not reasons[i] and m and len(_significant_words(m.group("name"))) >= 2 and not re.search(r"\d", text):
            if not (approved and approved.byline_display(text) is not None and not protected
                    and (credited is None or approved.byline_display(text) in credited)):
                reasons[i] = "byline"
    # "<initials>. <name>," with the place on the next short line.
    for k, a in enumerate(nonempty):
        text = lines[a][2]
        if reasons[a] or not SPLIT_BYLINE_RE.match(text):
            continue
        if approved and approved.byline_display(text) is not None:
            continue  # a credited serial author (the others have a reason already)
        b = nonempty[k + 1] if k + 1 < len(nonempty) else None
        rest = lines[b][2].strip() if b is not None and not reasons[b] else ""
        short_rest = bool(rest) and len(rest) <= PLACE_LINE_MAX and not only_stop_words(rest)
        initials = bool(SPLIT_INITIALS_RE.match(text)) and bool(_significant_words(text))
        if short_rest and PLACE_LINE_RE.match(rest):
            reasons[a] = reasons[b] = "byline"
        elif initials:
            reasons[a] = "byline"
            if (short_rest and len(rest.split()) <= SPLIT_REST_WORDS and not re.search(r"\d", rest)
                    and not SENTENCE_END_RE.search(rest)):
                reasons[b] = "byline"
    # Story-competition entries: the byline next to the label (or inside it).
    for first, last, end in labels:
        for k in range(first + 1, last):
            j = nonempty[k]
            if not reasons[j] and _competition_byline(lines[j][2]):
                reasons[j] = "competition"
        label_end = lines[nonempty[last]][2]
        if "," in label_end[end:] and not reasons[nonempty[last]]:
            reasons[nonempty[last]] = "competition"  # "[label] <name>, <town>."
        after = [nonempty[k] for k in range(last + 1, min(last + 3, len(nonempty)))]
        if after and (reasons[after[0]] or _competition_byline(lines[after[0]][2])):
            reasons[after[0]] = reasons[after[0]] or "competition"
            if len(after) > 1 and not reasons[after[1]]:
                head, nxt = lines[after[0]][2].strip(), lines[after[1]][2].strip()
                short_place = len(nxt) <= PLACE_LINE_MAX and len(nxt.split()) <= 2
                if _competition_byline(nxt) and (head.endswith((",", "-", "–")) or short_place):
                    reasons[after[1]] = "competition"
        for k in range(first - 1, max(first - 3, -1), -1):
            j = nonempty[k]
            t = lines[j][2].strip()
            if not reasons[j] and _competition_byline(t) and ("," in t or SPLIT_BYLINE_RE.match(t) or byline_shape(t)):
                reasons[j] = "competition"
    # Prize and winners lines, and the winners listed within a few lines
    # after one: numbered names, the line after a bare list number ("1." on
    # its own line), and a line that goes on with a list the line before
    # left open ("<name>, ... మరియు"). A longer label line keeps its text
    # up to the label (see inline_edits).
    last = None
    after_number = False
    for k, i in enumerate(nonempty):
        text = lines[i][2]
        size = len(text.strip())
        if PRIZE_LABEL_RE.search(text):
            if size <= PRIZE_LINE_MAX:
                reasons[i] = reasons[i] or "competition"
            last, after_number = k, False
            continue
        if last is None or k - last > PRIZE_FOLLOW_LINES:
            continue
        if BARE_NUMBER_RE.match(text):
            last, after_number = k, True
            continue
        before = lines[nonempty[k - 1]][2].rstrip()
        open_list = reasons[nonempty[k - 1]] == "competition" and before.endswith((",", ";", "మరియు", "మరియూ"))
        named = after_number and not re.match(r"\s*(?:\d|\()", text)
        if size <= PRIZE_LINE_MAX and (NUMBERED_NAME_RE.search(text) or named or open_list):
            reasons[i], last = reasons[i] or "competition", k
        after_number = False
    # Split bylines: the nearest non-empty line on each side of a line with
    # a child marker (only those lines anchor; no chains). Child markers
    # win over the allowlist, and an adult byline shape next to one is a
    # child's byline too.
    for i, reason in enumerate(list(reasons)):
        if reason not in CHILD_ANCHORS:
            continue
        for side, step in (("before", -1), ("after", 1)):
            j = i + step
            while 0 <= j < len(lines) and not lines[j][2].strip():
                j += step
            if not 0 <= j < len(lines) or reasons[j] not in (None, "", "byline", "dash"):
                continue
            if neighbour_is_byline(lines[j][2], lines[i][2], side):
                reasons[j] = "neighbour"
    return [
        (start, min(end + 1, len(body)), reason)
        for (start, end, _), reason in zip(lines, reasons)
        if reason
    ]


def in_byline_position(line: str, pattern: NamePattern) -> bool:
    """Is the name on this line where a byline has it? A short line (as for
    split bylines) with the name next to a comma or dash ("<name>, <town>",
    "- <name>"), or with at most one other word ("<surname> <name>") besides
    titles and initials."""
    text = line.strip()
    if len(text) > NEIGHBOUR_MAX_CHARS or len(text.split()) > NEIGHBOUR_MAX_WORDS:
        return False
    for m in pattern.regex.finditer(text):
        if re.match(r"[\s.]*[,\-–—]", text[m.end():]) or re.search(r"[,\-–—][\s.]*$", text[: m.start()]):
            return True
    rest = pattern.regex.sub(" ", text)
    return sum(1 for w in WORD_RE.findall(rest) if code_points(w) >= 3 and not is_stop(w)) <= 1


# Words that mark a line as one about a child, at any length: a child's
# title, "girl", "boy", "student(s)", a grade, a Balvikas group, an age, a
# prize or the winners. Such a line is listed for review, and its names
# with initials are blanked (inline_edits).
CHILD_WORDS_RE = re.compile(
    r"(?<![" + TE + r"])(?:చి\s*(?:॥|ll|\|\|)|చిరంజీవ(?:ి|ులు)|బాలిక|బాలుడు|విజేతలు|[బభ]హుమతులు)"
)
# CHILD_LINE_RE without the ages: names next to an age are a child's only in
# a byline (_child_marker), not in running text ("రాముడు 14సం॥ అరణ్య వాసం",
# "సత్యానికి 12 సంవత్సరాల వయస్సు", "బాల వికాస్‌లో నా 9సం॥రాల").
CHILD_LINE_NAMED_RE = re.compile(
    BEFORE + r"(?:బాలిక|చిన్నారి|చిన్నారులు)" + AFTER
    + r"|విద్యార్[థధ][ిు]|తరగతి|క్లాసు"
    + r"|(?:గ్రూప[్ు]|" + BEFORE + r"group)\s*[-–]?\s*\d|\d\s*వ?\s*గ్రూప"
    + r"|(?:ప్రథమ|ద్వితీయ|తృతీయ)\s*వర్గ",
    re.IGNORECASE,
)
# A title of address just before a name: an adult.
ADULT_BEFORE_RE = re.compile(r"(?:శ్రీమతి|శ్రీ|డా\s*॥|డా\.|డాక్టర్|sri|shri|smt|dr|mrs|mr)\.?\s*$", re.IGNORECASE)
# Names shown: a list of children closed by "మొదలైన పిల్లలు", "వంటి
# చిన్నారులు" (one word may stand between: "మొదలైన చాలామంది పిల్లలు").
CHILD_LIST_INLINE_RE = re.compile(
    r"(?<![" + TE + r"])(?:మొదలైన|మొదలగు|వంటి|తదితర)\s+(?:\S+\s+)?"
    r"(?:పిల్లలు|పిల్లల|విద్యార్[థధ]ులు|చిన్నారులు|బాలలు|బాలబాలికలు)(?![" + TE + r"])"
)
CHILD_LIST_REACH = 220
# "ఆ ఊరి పిల్లలు <name>, ...": the words for children are not names.
_KID_PLURAL_WORD_RE = re.compile(r"^(?:పిల్లల|పిల్లలు|పిల్లలంతా|విద్యార్[థధ]ులు|విద్యార్[థధ]ినులు|చిన్నారులు|బాలలు|బాలబాలికలు)$")
# A prize with the entry's title in quotes, then the winner: "మొదటి బహుమతి
# “<title>” <name>, <town>.(...)" (PRIZE_LABEL_RE needs a colon).
PRIZE_QUOTED_RE = re.compile(
    r"(?:ప్రథమ|ద్వితీయ|తృతీయ|మొదటి|రెండవ|మూడవ|నాల్గవ|ప్రత్యేక|ప్రోత్సాహక)\s*[బభ]హుమతి\S*\s*[:\-–ః]?\s*"
    r"[“\"‘'][^”\"’'\n]{1,80}[”\"’']+[ \t]*"
)
# A dash-led signature right before a child's marker: "... -<name> (B.V
# student)", "- <name>,\n8వ తరగతి".
DASH_SIGNED_RE = re.compile(r"[-–—][ \t]*((?:" + _INITIAL + r")*[" + TE + r"A-Za-z\u200c]{2,}(?:[ \t]+(?:" + _INITIAL
                            + r")*[" + TE + r"A-Za-z\u200c]{2,}){0,2})[ \t]*[,(]?[ \t]*\n?[ \t]*\(?[ \t]*$")
CHILD_LINE_RE = re.compile(
    BEFORE + r"(?:బాలిక|బాలుడు|చిన్నారి|చిన్నారులు)" + AFTER
    + r"|విద్యార్[థధ][ిు]|తరగతి|క్లాసు"
    + r"|(?:గ్రూప[్ు]|" + BEFORE + r"group)\s*[-–]?\s*\d|\d\s*వ?\s*గ్రూప"
    + r"|(?:ప్రథమ|ద్వితీయ|తృతీయ)\s*వర్గ"
    + r"|(?<!\d)\d{1,2}\s*(?:సం\s*॥|సంll|సం\.|సంవత్సరా|సంవత్సరము|ఏళ్ళ|ఏళ్ల|ఏండ్ల)|వయస్సు|వయసు",
    re.IGNORECASE,
)


def review_lines(body: str) -> list[tuple[int, str]]:
    """(offset, reason) of lines a person should look at."""
    out = []
    pos = 0
    for line in body.split("\n"):
        if len(line.strip()) <= REVIEW_MAX_LINE and REVIEW_CLASS_RE.search(line):
            out.append((pos, "short_line_with_class_or_student"))
        elif len(line.strip()) <= REVIEW_MAX_LINE and REVIEW_AGE_RE.search(line):
            out.append((pos, "short_line_with_age"))
        elif CHILD_WORDS_RE.search(line):
            out.append((pos, "line_with_child_title_or_winners"))
        pos += len(line) + 1
    return out


# ---------------------------------------------------------------- inline

# Names inside longer lines, which the line rules keep: after a child's
# title anywhere ("... విభాగంలో చి॥ <surname> <name>, ...", "చిరంజీవి <name>",
# "(కుమారి <name>,"), after "నా పేరు" ("my name is"), after "బాలుడు :" /
# "బాలిక :" and an illustrator's label ("బొమ్మలు : <name>"), names with
# initials on a line about a child (CHILD_LINE_RE), and the winners on a
# long winners line. The name is up to NAME_AFTER_WORDS words (initials
# aside) up to the next punctuation, also over a line break; it stops
# before a verb and after a word with a case ending ("<name>కు").
CHI_ABBR_RE = re.compile(r"(?<![" + TE + r"])చి\s*(?:॥|ll|\|\||\.)")
CHI_WORD_RE = re.compile(r"(?<![" + TE + r"])(?:చిరంజీవి|చిరంజీవులు)(?![" + TE + r"\u200c])")
KUMARI_RE = re.compile(r"(?<![" + TE + r"])కుమారి(?![" + TE + r"\u200c])")
NAA_PERU_RE = re.compile(r"(?<![" + TE + r"])నా\s*పేరు(?![" + TE + r"\u200c])\s*[:\-–]?")
MY_PLACE_RE = re.compile(r"(?<![" + TE + r"])మా\s*(?:ఊరు|ఊరి\s*పేరు|గ్రామం|గ్రామము)(?![" + TE + r"\u200c])\s*[:\-–]?")
CHILD_LABEL_RE = re.compile(r"(?<![" + TE + r"])(?:బాలుడు|బాలిక)\s*[:ః]\s*(?![“\"‘'])")
# "విద్యార్థి <name>,", and the lists after "విద్యార్థులు" / "బాలవికాస్
# గురువులు" ("<name>, <name> గారు, ... మరియు <name>").
STUDENT_NAME_RE = re.compile(r"(?<![" + TE + r"])విద్యార్[థధ]ి(?:ని|నీ)?(?![" + TE + r"\u200c])")
# Case and verb endings that names after "విద్యార్థి(ని)/విద్యార్థులు" do
# not have ("సహనము", "కీర్తనలను", "చదువులోను", "కాకపోవడంతో", "చెప్పారని").
NOT_NAME_END_RE = re.compile(r"(?:ము|లో|లోను|లను|లకు|లు|తో|గా|నుండి|దని|రని|లెను|ంచి|ంది|న్ని|ైన|పాటు)$")
# ... and a list of things ("నాదస్వరం, పంచవాద్యం, ...") is not a list of names.
NOT_LIST_NAME_END_RE = re.compile(r"ం$")
STUDENT_LIST_RE = re.compile(
    r"(?<![" + TE + r"])(?:" + STUDENT_PLURAL + r"|(?P<gurus>బాలవికాస్\s*గురువులు))\s*[:ః]?(?![" + TE + r"\u200c])"
)
# A child's age in brackets after the name ("<name> (5సం॥లు)") and a child's
# name in brackets ("మా పాప (<name>)").
AGE_BRACKET_RE = re.compile(
    r"\(\s*(?P<age>\d{1,2})\s*(?:సం\s*॥\S*|సంll\S*|సం\.|సంవత్సరాలు?|ఏళ్ళు|ఏళ్లు|ఏండ్లు)\s*\)"
)
CHILD_AGE_MAX = 17
# Words for a child (any case form follows: "అబ్బాయికి", "విద్యార్థిని", "పాపను").
KID_NOUN = (r"(?:అబ్బాయి|అమ్మాయి|పాప|బాబు|పిల్లవాడు|పిల్లవాడి|పిల్లలు|పిల్ల|చిన్నారి|చిన్నారు|బాలిక|బాలుడు|బాలు"
            r"|కుర్రవాడు|కుర్రాడు|కుర్రాళ్ళు|విద్యార్[థధ]ి|విద్యార్[థధ]ు|బిడ్డ|మనవడు|మనవరాలు|మనుమడు|మనుమరాలు)")
# "‘<name>’ అనే బాలిక", "<name> అనే అబ్బాయి", "<I>.<name>\nఅనే విద్యార్థికి", "<name>,
# <name> అనే చిన్నారులను", "<name> అనే ఒక అమ్మాయి": a child named in running text.
NAMED_CHILD_RE = re.compile(
    r"(?:[‘“\"'](?P<quoted>[^’”\"'\n]{2,40})[’”\"']|(?P<plain>(?:" + _INITIAL + r")*(?:[" + TE + r"\u200c]{2,}|" + BLANK
    + r")(?:[ \t]*\n?[ \t]*(?:" + _INITIAL + r")*[" + TE + r"\u200c]{2,})?))[ \t]*\n?[ \t]*(?:అనే|అన్న)\s+"
    r"(?:ఒక\s+|ఒకే\s+|మా\s+|మన\s+)?" + KID_NOUN + r"[" + TE + r"\u200c]*"
)
# A Balvikas guru's or a parent's own account (the children in it are real):
# a name before "అనే <child>" is blanked even when it is a common word, and
# the names found are blanked in the whole piece (see child_name_parts).
REAL_CHILDREN_RE = re.compile(
    r"బాలవికాస|బాల\s*వికాస|బా\s*\.\s*వి\s*\.|balvikas|bal\s*vikas|గురువు|గురువుల|తల్లిదండ్రులు|తల్లితండ్రులు"
    r"|పేరెంట్|మా\s*పిల్లల|నా\s*విద్యార్[థధ]|మా\s*విద్యార్[థధ]|నా\s*క్లాసు|మా\s*క్లాసు",
    re.IGNORECASE,
)
# A writer's own children and relatives named: "మా పిల్లలు <name>, <name>లను",
# "మా చెల్లెలు\n<name>", "వాళ్ళ పిల్లలు <name>, <name>", "మా అమ్మాయి <name>ను",
# "<name> కూతుర్లు ఇద్దరు (<name>, <name>)".
KIN_NOUN = (r"(?:పిల్లలు|పిల్లలైన|పిల్లవాడు|చెల్లెలు|చెల్లి|తమ్ముడు|తమ్ముళ్ళు|అక్క|అన్నయ్య|కూతురు|కూతుర్లు|కుమార్తె"
            r"|కుమార్తెలు|కుమారుడు|కొడుకు|కొడుకులు|అమ్మాయి|అబ్బాయి|అమ్మాయిలు|అబ్బాయిలు|బాబు|పాప|మనవడు|మనవరాలు|మనుమడు"
            r"|మనుమరాలు|మనవళ్ళు|మనవరాళ్ళు|బిడ్డ|బిడ్డలు)")
_COUNT_WORDS = r"(?:ఇద్దరు|ఇద్దరూ|ముగ్గురు|ముగ్గురూ|నలుగురు)"
# The writer's own (మా, నా) children are named one by one; anyone else's
# (a story's "అతని కుమారుడు <name>", a myth's line of sons) only in a
# bracket or a list of two or more (KIN_LIST_MIN).
KIN_RE = re.compile(
    r"(?<![" + TE + r"])(?P<whose>మా|నా|మన|వాళ్ళ|వాళ్ల|వారి|తన|ఆమె|అతని|ఆయన)[ \t]*\n?[ \t]*" + KIN_NOUN
    + r"(?![" + TE + r"\u200c])[ \t]*(?:" + _COUNT_WORDS + r"[ \t]*)?(?:\(|[:\-–][ \t]*)?"
    + r"|(?<![" + TE + r"])(?:కూతుర్లు|కుమార్తెలు|కొడుకులు|పిల్లలు|మనవళ్ళు|మనవరాళ్ళు|అమ్మాయిలు|అబ్బాయిలు)[ \t]*"
    + _COUNT_WORDS + r"?[ \t]*\("
)
KIN_LIST_MIN = 2
# The end of a sentence inside a "<name> అనే" span: a word of four or more
# letters, then "." (initials, "ఎస్. <name>", are shorter) or "!", "?".
SENTENCE_CUT_RE = re.compile(r"(?:[" + TE + r"A-Za-z]{4,}\.|[!?।])\s+")
KIN_NOT_NAMES = {"మిమల్ని", "మిమ్మల్ని", "నన్ను", "మమ్మల్ని", "వారిని", "వాళ్ళని", "మీకు", "నాకు", "మాకు", "మేడమ్",
                 "సినిమా", "ఇంటర్", "పక్క"}
# Words after a kin word that are not a name: participles, verbal nouns
# and case forms ("మా పిల్లలు పాల్గొనే", "నా కొడుకు చనిపోయిన", "మా పాప కాలికి").
KIN_NOT_NAME_END = ("ిన", "ే", "టం", "డం", "ంటే", "కుని", "ళ్ళు", "ళ్లు", "కోసం", "ికి", "ప్పటి", "ైనా", "లోకి",
                    "ాలి", "ళ్ళ", "ళ్ల")
_KID_TITLE_RE = re.compile(r"[ \t]*(?:(?:శ్రీమతి|శ్రీ|కుమారి|మాస్టర్|చి\s*॥|చి\.)[ \t.]*)?")
# "<role> పాత్ర వేస్తున్న <name>": a child acting in a Balvikas play.
ROLE_PLAY_RE = re.compile(r"(?<![" + TE + r"])పాత్ర(?:ను|లో)?\s+(?:వేస్తున్న|వేసిన|ధరించిన|పోషించిన|పోషిస్తున్న)\s+")
# "మా అమ్మాయి పేరు <name>", "ఒక అమ్మాయి పేరు <name>".
KID_NAME_IS_RE = re.compile(KID_NOUN + r"[" + TE + r"\u200c]*\s+పేరు\s*[:\-–]?\s*")
# Lines that are about children: names with initials on them or on the line
# next to one are blanked (with CHILD_LINE_RE).
CHILD_NEAR_RE = re.compile(r"(?<![" + TE + r"])(?:పిల్లల|పిల్లలు|అబ్బాయి|అమ్మాయి|చిన్నారు|బాలబాలిక)")
KID_WORDS = ("పాప", "బాబు", "అబ్బాయి", "అమ్మాయి", "మనవడు", "మనవరాలు", "మనుమడు", "మనుమరాలు")
KID_BRACKET_RE = re.compile(r"(?<![" + TE + r"])(?:" + "|".join(KID_WORDS) + r")\s*\(\s*")
# Not names: words that follow a title in other senses, "and", and a case
# ending written apart ("<name>, <name> లకు").
_SUFFIXES = ("లకు", "లు", "కు", "కి")
_HERE_RE = re.compile("")
_LIST_CLOSE_RE = re.compile(
    r"[ \t]*(?:గారు[ \t]*)?(?:[,;.)‘“\"(]|మరియు|మరియూ|\n|$|(?:" + "|".join(_SUFFIXES) + r")(?![" + TE + r"]))"
)
ILLUSTRATOR_RE = re.compile(r"(?<![" + TE + r"])(?:బొమ్మలు|చిత్రం|చిత్రాలు)\s*[:ః]")
NAME_AFTER_WORDS = 3
NAME_AFTER_WORDS_LONG = 4  # "నా పేరు <surname> <name> <name> <name>."
LIST_AFTER_PARTS = 12
_GAP_RE = re.compile(r"[ \t]*(?:\n[ \t]*)?")
_INITIAL_RE = re.compile(_INITIAL)
_NAME_WORD_RE = re.compile(r"[" + TE + r"\u200c\u200d]{2,}|[A-Za-z]{2,}")
_LIST_JOIN_RE = re.compile(r"\s*(?:,\s*(?:మరియు|మరియూ)?|మరియు|మరియూ)\s*")
_ADULT_ENDINGS = ("గారు", "గారి", "గారికి", "గారిని", "గారితో", "గారూ")
_NOT_NAMES = {"శతకం", "శతకము", "అండి", "అండీ", "అని", "కూడా", "గూడా", "మరియు", "మరియూ", "కాని", "కానీ", "కాబట్టి",
              *_SUFFIXES}
_VERB_ENDINGS = ("ించిన", "ంచిన", "ారు", "ాడు", "ింది", "ుతూ", "న్నారు", "న్నాడు")
# A clause before "<name>, <name> అనే ..." ends in a verb ("చూశాను,"): not a
# name. Only endings no name has (భాను, రాము, నంది, శ్యాం stay names).
_CLAUSE_ENDINGS = _VERB_ENDINGS + ("శాను", "చాను", "న్నాను", "తాను", "శాము", "చాము", "న్నాము", "తాము", "ుంది",
                                   "తుంది", "లేదు")
_CASE_ENDINGS = ("కు", "కి", "చే", "తో", "లు", "ను", "లో")
# A riddle after "నా పేరు" ends with "?" within this many characters.
QUESTION_REACH = 30
# ... or a question or a request right after it ("చెప్తారా", "కనుక్కోండి");
# not a bare "ారా", which names end in (తారా).
ASK_ENDINGS = ("ప్తారా", "ప్పరా", "గలరా", "గలవా", "తావా", "ోండి", "ండీ")
# Running text names adults too (organisers, judges, parents). Decision D
# covers bylines and credits; for running text the editor has not decided
# yet, so the default ("keep") blanks only children (always) and uncleared
# adults (always, authors.local.json). "blank" (--running-text-adults blank)
# also blanks a name after a title of address ("శ్రీమతి <name>", "Dr.
# <name>") and the name before "గారు", except common words.
RUNNING_TEXT_ADULTS = ("keep", "blank")
# The one switch for that policy is the catalogue's own,
# settings.running_text_names in the search repo's catalogue/series.json,
# which the export reads: "children_and_uncleared" means keep, "unnamed"
# means blank. --running-text-adults overrides it for one export (the
# manifest records which), and load-d1.mjs refuses a remote load whose
# policy differs from series.json.
RUNNING_TEXT_NAMES = {"children_and_hidden": "keep", "children_and_uncleared": "keep", "unnamed": "blank"}
ADULT_TITLE_RE = re.compile(
    BEFORE + r"(?:శ్రీమతి|శ్రీ|డా\s*॥|డా\.|డాక్టర్|ప్రొ\s*॥|ప్రొఫెసర్|sri|shri|smt|dr|mrs|mr|prof)\.?\s*",
    re.IGNORECASE,
)
GARU_NAME_RE = re.compile(
    r"(?P<name>(?:" + _INITIAL + r")*" + _TE_WORD + r"{2,}(?:[ \t]+" + _TE_WORD + r"{2,})?)[ \t]*\u200c?[ \t]*"
    r"గార(?:ు|ి|ికి|ిని|ితో|ూ)(?![" + TE + r"])"
)
# Words that often begin a name although they are common words ("సాయి <name>").
NAME_PARTS = {"సాయి", "శ్రీ", "సత్య", "లక్ష్మి", "లక్ష్మీ", "కృష్ణ", "రామ", "వెంకట", "శివ", "విజయ", "రాజ"}
# A word in more articles than this is a common word, not the start of a
# name after "కుమారి", "చిరంజీవి" or "నా పేరు" (which also have other meanings).
COMMON_WORD_DF = 40


def name_after(text: str, pos: int, max_words: int = NAME_AFTER_WORDS) -> tuple[int, int, list[str]] | None:
    """(start, end, words) of the name that follows pos: initials, then up
    to max_words words (over a line break only after the first word),
    ending at punctuation, before a verb or "గారు", or after a word with a
    case ending. None if no word follows."""
    i = start = _GAP_RE.match(text, pos).end()
    end = None
    while (m := _INITIAL_RE.match(text, i)) and _NAME_WORD_RE.match(text, _GAP_RE.match(text, m.end()).end()):
        i = end = m.end()
    words: list[str] = []
    while len(words) < max_words:
        j = _GAP_RE.match(text, i).end()
        if len(words) >= 2 and "\n" in text[i:j]:
            break  # a two-word name is whole; the next line is the text
        m = _NAME_WORD_RE.match(text, j)
        if not m:
            break
        w = m.group(0)
        if w in _NOT_NAMES or w.startswith(_ADULT_ENDINGS) or (words and w.endswith(_VERB_ENDINGS)):
            break
        words.append(w)
        i = end = m.end()
        if any(w.endswith(e) and len(w) > len(e) + 1 for e in _CASE_ENDINGS):
            break
    if not words:
        return None
    return start, end, words


def _is_adult(text: str, end: int, words: list[str]) -> bool:
    """"<name> గారు" or "<name>గారు": an adult."""
    nxt = _NAME_WORD_RE.match(text, _GAP_RE.match(text, end).end())
    return any(w.endswith(_ADULT_ENDINGS) for w in words) or bool(nxt and nxt.group(0).startswith(_ADULT_ENDINGS))


def _list_end(text: str, end: int) -> re.Match | None:
    """Does a name in a list end at end: before a comma, "మరియు", a quote,
    the end of the line, or the verb ("... <name> పాల్గొన్నారు")?"""
    close = _LIST_CLOSE_RE.match(text, end)
    if close:
        return close
    verb = _NAME_WORD_RE.match(text, _GAP_RE.match(text, end).end())
    return _HERE_RE.match(text, end) if verb and verb.group(0).endswith(_VERB_ENDINGS) else None


def _title_position(text: str, start: int) -> bool:
    """Is a "కుమారి" at start used as a title (line start, after
    punctuation, a list number or "మరియు"), not as "daughter" after a noun?"""
    before = text[:start].rstrip(" \t")
    if not before or before.endswith(("\n", ",", "(", ":", ";", "-", "–", ".", ")", "[")):
        return True
    return before.endswith(("మరియు", "మరియూ"))


def inline_edits(
    text: str,
    approved: Approved | None = None,
    word_articles: dict | None = None,
    adults: str = "keep",
    piece: str | None = None,
) -> list[tuple[int, int, str]]:
    """(start, end, reason) spans of names inside lines to blank (see above).
    word_articles: in how many articles each word occurs (common words are
    not names); approved: named authors, never blanked by the rules that
    could hit an adult; adults: RUNNING_TEXT_ADULTS policy ("blank" also
    blanks adults named in running text); piece: piece_kind. Under the
    names-shown policy "నా పేరు <name>" is a child's only in a children's
    piece (CHILD_KINDS), a writer's own child or relative is blanked only
    there and in a parent's piece, and gurus' names are not blanked."""
    word_articles = word_articles or {}
    keep = approved.spans_in(text) if approved else []
    out: list[tuple[int, int, str]] = []

    def common(w: str) -> bool:
        return word_articles.get(w, 0) > COMMON_WORD_DF and w not in NAME_PARTS

    def add(s: int, e: int, reason: str, guard: bool = True) -> None:
        if e > s and not (guard and any(a < e and s < b for a, b in keep)):
            out.append((s, e, reason))

    def add_name(pos: int, reason: str, max_words: int = NAME_AFTER_WORDS, *, child: bool,
                 plural: bool = False) -> None:
        found = name_after(text, pos, max_words)
        if not found:
            return
        s, e, words = found
        cut = next((k for k, w in enumerate(words) if k and common(w)), None)
        if cut:  # "<name> పాట పాడింది": the name ends before a common word
            s, e, words = name_after(text, pos, cut)
        # A common first word is not a name, unless initials come first
        # ("నా పేరు <I>. <name>.").
        if not child and (_is_adult(text, e, words) or (common(words[0]) and not _INITIAL_RE.match(text, s))):
            return
        add(s, e, reason, guard=not child)
        while plural:
            j = _LIST_JOIN_RE.match(text, e)
            if not j or j.end() == e:
                break
            nxt = name_after(text, j.end())
            if not nxt:
                break
            s2, e2, w2 = nxt
            closes = _list_end(text, e2)
            if not closes or common(w2[0]) or _is_adult(text, e2, w2):
                break
            add(s2, e2, reason, guard=False)
            e = e2

    for m in CHI_ABBR_RE.finditer(text):
        add_name(m.end(), "child_title", child=True)
    for m in CHI_WORD_RE.finditer(text):
        add_name(m.end(), "child_title", child=False, plural=m.group(0).endswith("ులు"))
    for m in KUMARI_RE.finditer(text):
        if _title_position(text, m.start()):
            add_name(m.end(), "child_title", child=False)
    for m in NAA_PERU_RE.finditer(text):
        if piece not in CHILD_KINDS:
            # "నా పేరు <name>" is a child's when a child marker is on its
            # line or the next ("నా పేరు <name>. నాకు 2వ తరగతి ...").
            ls = text.rfind("\n", 0, m.start()) + 1
            le = text.find("\n", m.end())
            le2 = text.find("\n", le + 1) if le >= 0 else -1
            near = text[ls: (le2 if le2 >= 0 else len(text)) if le >= 0 else len(text)]
            if not (GRADE_RE.search(near) or STUDENT_RE.search(near) or LATIN_CHILD_RE.search(near)):
                continue
        if "?" in text[m.end(): m.end() + QUESTION_REACH].split("\n")[0]:
            continue  # "నా పేరు చెప్తారా?": a riddle, not a name
        nxt = name_after(text, m.end(), 1)
        if nxt and nxt[2][0].endswith(ASK_ENDINGS):
            continue  # "నాపేరు కనుక్కోండి", "నా పేరు చెప్తారా": a riddle's question, not a name
        before = len(out)
        add_name(m.end(), "my_name", NAME_AFTER_WORDS_LONG, child=False)
        if len(out) > before:
            # "నా పేరు <name>. మా ఊరు <village>.": the child's village too.
            line_end = text.find("\n", m.end())
            place = MY_PLACE_RE.search(text, m.end(), line_end if line_end >= 0 else len(text))
            if place:
                add_name(place.end(), "my_name", 2, child=True)
    for m in CHILD_LABEL_RE.finditer(text):
        add_name(m.end(), "child_label", child=True)
    for m in STUDENT_NAME_RE.finditer(text):
        # "విద్యార్థి <name>, ...": only a short run of rare words closed by a comma.
        found = name_after(text, m.end())
        if found and re.match(r"\s*,", text[found[1]:]):
            s2, e2, words = found
            if not any(common(w) or NOT_NAME_END_RE.search(w) for w in words) \
                    and not _is_adult(text, e2, words):
                add(s2, e2, "student_name")
    for m in STUDENT_LIST_RE.finditer(text):
        # Only a real list: two or more parts, each a short run of words
        # closed by a comma, "మరియు", a quote or the end of the sentence; the
        # first part of uncommon words (later ones may be a common name such
        # as "రాధ" on their own). A guru may be "<name> గారు".
        gurus = bool(m.group("gurus"))
        if gurus:
            continue  # gurus are adults: named
        parts = []
        e = m.end()
        while len(parts) < LIST_AFTER_PARTS:
            found = name_after(text, e)
            close = found and (_LIST_CLOSE_RE.match(text, found[1]) or (parts and _list_end(text, found[1])))
            if not close or (not gurus and close.group(0).strip().startswith("గారు")):
                break
            s2, e2, words = found
            if any(NOT_NAME_END_RE.search(w) for w in words) or NOT_LIST_NAME_END_RE.search(words[-1]) \
                    or (not gurus and _is_adult(text, e2, words)):
                break
            if any(common(w) for w in words) and (not parts or len(words) > 1):
                break
            parts.append((s2, e2))
            j = _LIST_JOIN_RE.match(text, close.end() - 1 if close.group(0).rstrip().endswith(",") else e2)
            if not j or j.end() == j.start():
                break
            e = j.end()
        if len(parts) >= 2:
            for s2, e2 in parts:
                add(s2, e2, "guru_list" if gurus else "student_list")
    for m in AGE_BRACKET_RE.finditer(text):
        if int(m.group("age")) > CHILD_AGE_MAX:
            continue
        # the one or two rare words just before the bracket
        before = re.search(r"((?:" + _TE_WORD + r"{2,}[ \t]+){0,1}" + _TE_WORD + r"{2,})[ \t]*$", text[: m.start()])
        if before:
            words = before.group(1).split()
            while words and (common(words[0]) or words[0] in KID_WORDS):
                words.pop(0)
            if words and not common(words[-1]):
                add(m.start() - len(text[: m.start()]) + before.start(1) + before.group(1).index(words[0]),
                    before.end(1), "child_age")
    real = bool(REAL_CHILDREN_RE.search(text))
    for m in NAMED_CHILD_RE.finditer(text):
        group = "quoted" if m.group("quoted") else "plain"
        start, end = m.start(group), m.end(group)
        # Not from inside a word, nor across a sentence's end ("...ారు. <name>").
        if start and re.match(r"[" + TE + r"\u200c\u200d]", text[start - 1]):
            start = _GAP_RE.match(text, start + len(text[start:end].split()[0])).end()
        for cut in SENTENCE_CUT_RE.finditer(text, start, end):
            start = cut.end()
        if start >= end:
            continue
        words = text[start:end].split()
        # Leading words that are not part of the name ("సందర్భంలో <name> అనే",
        # "తరగతిలో <name>", "చదువుతున్న <name>").
        while len(words) > 1 and (common(words[0]) or is_stop(words[0].strip(".")) or words[0].endswith(_VERB_ENDINGS)
                                  or NOT_NAME_END_RE.search(words[0]) or words[0] in _NOT_NAMES
                                  or words[0].endswith(KIN_NOT_NAME_END + ("న్న", "పుడు", "ని", "గూడా"))):
            start = text.index(words[0], start) + len(words[0])
            start = _GAP_RE.match(text, start).end()
            words.pop(0)
        last = WORD_RE.findall(words[-1])[-1] if words and WORD_RE.findall(words[-1]) else ""
        if not words or (last and is_stop(last)):
            continue
        if group == "plain" and last and common(last) and not real:
            continue  # a common name in a story ("<name> అనే అబ్బాయి ఉండేవాడు")
        if WORD_RE.search(text[start:end]):  # (not a blank left by an earlier pass)
            add(start, end, "child_named_real" if real else "child_named", guard=False)
        # "<name>, <name> అనే చిన్నారులను": the names listed before it.
        head = start
        while True:
            prev = re.search(r"((?:" + _INITIAL + r")*" + _TE_WORD + r"{2,})[ \t]*,[ \t]*(?:\n[ \t]*)?$", text[:head])
            if (not prev or (common(prev.group(1)) and not real) or is_stop(prev.group(1))
                    or prev.group(1).endswith(_CLAUSE_ENDINGS) or prev.group(1) in _NOT_NAMES
                    or (prev.start(1) and re.match(r"[" + TE + r"\u200c\u200d.]", text[prev.start(1) - 1]))):
                break
            add(prev.start(1), prev.end(1), "child_named_real" if real else "child_named", guard=False)
            head = prev.start(1)

    def not_a_name(w: str) -> bool:
        return (common(w) or is_stop(w) or w in _NOT_NAMES or w in KIN_NOT_NAMES
                or w.endswith(_VERB_ENDINGS + KIN_NOT_NAME_END)
                or bool(re.fullmatch(r"[A-Z]{1,4}", w)))

    def name_items(pos: int, reason: str, max_items: int = LIST_AFTER_PARTS, min_items: int = 1) -> None:
        """A list of names after pos ("<name>, <name> మరియు <name>లను"): each
        a word or two that is not a common word, a verb or a title; blanked
        when there are at least min_items."""
        e = pos
        items: list[tuple[int, int]] = []
        for _ in range(max_items):
            e = _KID_TITLE_RE.match(text, e).end()  # "శ్రీ <name>", "కుమారి <name>"
            found = name_after(text, e, 2)
            if not found:
                break
            s2, e2, words = found
            w0 = words[0]
            if not_a_name(w0) or NOT_NAME_END_RE.search(w0) and not w0.endswith(("లను", "లకు")):
                break
            if len(words) > 1 and (not_a_name(words[1]) or NOT_NAME_END_RE.search(words[1])):
                s2, e2, words = name_after(text, e, 1)
            items.append((s2, e2))
            j = _LIST_JOIN_RE.match(text, e2)
            if not j or j.end() == e2:
                break
            e = j.end()
        if len(items) >= min_items:
            for s2, e2 in items:
                add(s2, e2, reason, guard=False)

    for m in (KIN_RE.finditer(text) if piece in PIECE_KINDS else ()):
        own = m.group("whose") in ("మా", "నా") or m.group(0).rstrip().endswith("(")
        name_items(m.end(), "kin_name", min_items=1 if own else KIN_LIST_MIN)
    for m in ROLE_PLAY_RE.finditer(text):
        name_items(m.end(), "child_role", 1)
    for m in KID_NAME_IS_RE.finditer(text):
        name_items(m.end(), "child_name_is", 1)
    for m in KID_BRACKET_RE.finditer(text):
        found = name_after(text, m.end())
        if found and re.match(r"\s*\)", text[found[1]:]) and not common(found[2][0]):
            add(found[0], found[1], "child_bracket")
    for m in ILLUSTRATOR_RE.finditer(text):
        # An illustration credit names children (and the children who wrote
        # with them): every name on the credit line.
        line_end = text.find("\n", m.end())
        line_end = len(text) if line_end < 0 else line_end
        e = m.end()
        credit: list[tuple[int, int, bool, bool]] = []  # (start, end, after a role label, an adult)
        while e < line_end:
            label = _BYLINE_LABEL_RE.match(text[e:line_end])
            e = e + label.end() if label else e
            found = name_after(text, e)
            if not found or found[0] >= line_end:
                break
            s2, e2, words = found
            adult = bool(ADULT_BEFORE_RE.search(text[max(0, s2 - 12): s2]) or ADULT_HEAD_RE.match(text[s2:e2])
                         or _is_adult(text, e2, words))
            credit.append((s2, min(e2, line_end), bool(label), adult))
            j = re.compile(r"[ \t]*(?:[,;]|మరియు|\.)?[ \t]*").match(text, e2)
            if not j or j.end() == e2:
                break
            e = j.end()
        if len(credit) == 2 and not credit[1][2]:
            credit.pop()  # "బొమ్మలు : <name>, <town>"
        for s2, e2, _, adult in credit:
            if not adult:
                add(s2, e2, "illustrator")
    for m in PRIZE_QUOTED_RE.finditer(text):
        # the winner after the entry's title, to the end of the line or a bracket
        line_end = text.find("\n", m.end())
        line_end = len(text) if line_end < 0 else line_end
        stop = text.find("(", m.end(), line_end)
        end = stop if stop >= 0 else line_end
        if not ADULT_HEAD_RE.match(text[m.end(): end]) and WORD_RE.search(text[m.end(): end]):
            add(m.end(), end, "winners", guard=False)
    for m in CHILD_LIST_INLINE_RE.finditer(text):
        # "<name>, <name>, <name> మొదలైన పిల్లలు": back to the sentence's start
        lo = max(0, m.start() - CHILD_LIST_REACH)
        before = text[lo: m.start()]
        cut = max((c.end() for c in SENTENCE_CUT_RE.finditer(before)), default=0)
        seg_start = lo + cut
        items = list(re.finditer(r"[^,;]+", text[seg_start: m.start()]))
        named = 0
        for k, item in enumerate(reversed(items)):
            words = [(w.start() + seg_start + item.start(), w.end() + seg_start + item.start(), w.group(0))
                     for w in _NAME_WORD_RE.finditer(item.group(0))]
            while words and (common(words[0][2]) or is_stop(words[0][2]) or words[0][2] in _NOT_NAMES
                             or words[0][2] in KID_WORDS or _KID_PLURAL_WORD_RE.match(words[0][2])
                             or words[0][2].endswith(_VERB_ENDINGS + KIN_NOT_NAME_END)):
                words.pop(0)
            whole = len(_NAME_WORD_RE.findall(item.group(0)))
            if not words:
                if whole and k:
                    break  # prose: the list began after it
                continue  # blanks or numbers left by an earlier pass
            if whole > 3 and k:
                # "ఆ ఊరి పిల్లలు <name>, ...": only the first item's last word
                last = words[-1]
                if not (last[2].endswith(_VERB_ENDINGS + KIN_NOT_NAME_END) or common(last[2])
                        or is_stop(last[2]) or last[2] in _NOT_NAMES
                        or ADULT_BEFORE_RE.search(text[max(0, last[0] - 12): last[0]])):
                    add(last[0], last[1], "child_list", guard=False)
                break
            if any(w[2].endswith(_VERB_ENDINGS) for w in words):
                break
            if ADULT_BEFORE_RE.search(text[max(0, words[0][0] - 12): words[0][0]]):
                continue
            add(words[-min(2, len(words))][0], words[-1][1], "child_list", guard=False)
            named += 1
            if whole > 3:
                break  # "ఆ ఊరి పిల్లలు <name>, ...": the list's first item ends the run
    for m in GRADE_RE.finditer(text):
        # "<name> 9వ తరగతి", "<name>, 7వ తరగతి", "<name> అనే 7వ తరగతి విద్యార్థి":
        # the one or two rare words right before a class are a child's name.
        before = re.search(r"((?:" + _INITIAL + r")*" + _TE_WORD + r"{2,}(?:[ \t]+(?:" + _INITIAL + r")*" + _TE_WORD
                           + r"{2,})?)[ \t]*,?[ \t]*(?:(?:అనే|అన్న)[ \t]+)?$", text[max(0, m.start() - 60): m.start()])
        if not before:
            continue
        base = max(0, m.start() - 60)
        words = before.group(1).split()
        start = base + before.start(1)
        while words and (common(words[0]) or is_stop(words[0]) or words[0] in KID_WORDS or words[0] in _NOT_NAMES
                         or words[0].endswith(_VERB_ENDINGS + KIN_NOT_NAME_END + _CASE_ENDINGS)):
            start = text.index(words[0], start) + len(words[0])
            start = _GAP_RE.match(text, start).end()
            words.pop(0)
        if not words or common(words[-1]) or words[-1].endswith(_VERB_ENDINGS + _CASE_ENDINGS) \
                or ADULT_BEFORE_RE.search(text[max(0, start - 12): start]):
            continue
        end = start + len(" ".join(words)) if text[start:].startswith(" ".join(words)) else base + before.end(1)
        add(start, end, "child_grade")
    for m in _child_markers_iter(text):
        # a dash-led signature right before a child's marker
        sig = DASH_SIGNED_RE.search(text[max(0, m.start() - 60): m.start()])
        if sig:
            base = max(0, m.start() - 60)
            add(base + sig.start(1), base + sig.end(1), "child_signed", guard=False)
    if adults == "blank":
        # Adults in running text (RUNNING_TEXT_ADULTS): a name after a title
        # of address, and the name before "గారు", unless its words are
        # common (names of the Divine, words in many articles).
        for m in ADULT_TITLE_RE.finditer(text):
            found = name_after(text, m.end())
            if found and not all(common(w) or is_stop(w) for w in found[2]):
                add(found[0], found[1], "adult_named")
        for m in GARU_NAME_RE.finditer(text):
            words = m.group("name").split()
            start = m.start("name")
            while words and (common(words[0]) or is_stop(words[0])):
                start = text.index(words[0], start) + len(words[0])
                start = _GAP_RE.match(text, start).end()
                words.pop(0)
            if words:
                add(start, m.end("name"), "adult_named")
    pos = 0
    all_lines = text.split("\n")
    for k, line in enumerate(all_lines):
        # A line about a child, or next to one ("... ఎస్.<name>, ఎమ్.<name>,\n... మొదలైన పిల్లలు").
        # (An age counts only in a byline, _child_marker; "రాముడు 14సం॥" is not one.)
        near = "\n".join(all_lines[max(0, k - 1): k + 2])
        if CHILD_LINE_NAMED_RE.search(near) or CHILD_NEAR_RE.search(near) or _child_marker(line.strip()):
            for m in INITIALS_NAME_RE.finditer(line):
                if line.startswith("సం", m.start()):
                    continue  # "సం॥" (year), not an initial
                if common(re.split(r"\s*[.॥]", m.group(0), maxsplit=1)[0]):
                    continue  # "... కథ. <name>": a sentence's last word, not an initial
                end = m.end()
                if line.startswith(("సర్", "సార్"), m.start()):
                    continue  # "సర్. సి.వి. రామన్": "Sir", a title, not an initial
                past = end + len(re.match(r"[\s.॥" + BLANK + r"]*", line[end:]).group(0))
                if ADULT_BEFORE_RE.search(line[: m.start()]) or _is_adult(line, end, [m.group(0)]) \
                        or _is_adult(line, past, [m.group(0)]):
                    continue  # "శ్రీమతి <initials>. <name>", "<name> గారు" (also after a blank): an adult
                # and a second word when the name ends there ("<initials>. <name> <surname>,")
                two = re.match(r"\s+" + _TE_WORD + r"{2,}(?=\s*(?:[,;.)]|$))", line[end:])
                add(pos + m.start(), pos + end + (two.end() if two else 0), "child_line")
        if len(line.strip()) > PRIZE_LINE_MAX:
            label = PRIZE_LABEL_RE.search(line)
            if label:
                add(pos + label.end(), pos + len(line.rstrip()), "winners", guard=False)
            elif numbered_name_list(line):
                for m in LIST_ITEM_RE.finditer(line):
                    rest = re.match(r"[^,;]*", line[m.end():])
                    stop = re.search(r"(?<![\d.])\d{1,2}\s*[.)]", rest.group(0))
                    add(pos + m.end(), pos + m.end() + (stop.start() if stop else rest.end()), "winners")
        pos += len(line) + 1
    return out


def inline_blank(text: str, edits: list[tuple[int, int, str]]):
    """Applies inline_edits spans (merged) as BLANK, keeping line breaks
    inside a span; returns (text, count, offset map)."""
    spans = merge_spans([(s, e) for s, e, _ in edits])
    out = []
    for s, e in spans:
        parts = text[s:e].split("\n")
        rep = "\n".join(BLANK if part.strip() else part for part in parts)
        out.append((s, e, rep))
    new, remap = apply_edits(text, out)
    return new, len(spans), remap


# A blank next to a piece of a name ("… సాయి", "సాయి…", "… కుమార్") takes
# the piece too, and blanks in a row ("… …") become one: a lone "సాయి" left
# by a blanked name still points at the person.
NAME_TAILS = {"కుమార్", "కుమారి", "రెడ్డి", "రావు", "నాయుడు", "శర్మ", "చౌదరి", "ప్రసాద్", "బాబు", "దేవి"}
_PIECE = "(?:" + "|".join(sorted(map(re.escape, NAME_PARTS | NAME_TAILS), key=len, reverse=True)) + ")"
TIDY_RE = re.compile(
    r"(?:(?<![" + TE + r"\u200c])" + _PIECE + r"[ \t]*)*" + BLANK + r"(?:[ \t.॥]*" + BLANK + r")*"
    r"(?:[ \t]*" + _PIECE + r"(?![" + TE + r"\u200c]))*"
)


def tidy_blanks(text: str, keep: set[int] = frozenset()):
    """Folds name pieces next to a blank, and blanks in a row, into one
    BLANK; a match whose blanks all sit at offsets in keep (the text's own
    "…") is left alone. Returns (text, offset map)."""
    edits = []
    for m in TIDY_RE.finditer(text):
        if m.group(0) == BLANK:
            continue
        own = [m.start() + i for i, c in enumerate(m.group(0)) if c == BLANK]
        if all(i in keep for i in own):
            continue
        edits.append((m.start(), m.end(), BLANK))
    return apply_edits(text, edits)


# ---------------------------------------------------------------- child words

# Children's names found by the rules above are also blanked wherever else
# they occur in the export ("<name>కి బహుమతి" further down a report, a
# drawing's title): the rare words (in at most CHILD_WORD_MAX_ARTICLES
# articles of the source, 3 or more code points, not a title, holy name or
# byline word, nor part of a serial author's name) of every name span
# inline_edits finds and of every line the line rules drop as a child's,
# a protected piece's or a competition entrant's byline. The list lives
# only in memory and is never written out.
CHILD_WORD_MAX_ARTICLES = 3
# In the piece where it is found, a child's name word is blanked when it is
# in fewer than this many articles (more often, it is a common word), and
# not a word in Latin letters that is not capitalised ("with", "been").
ARTICLE_CHILD_WORD_ARTICLES = 49
# Names blanked only where they stand: "<name> అనే బాలుడు" also opens stories
# and pieces about famous people, whose names stay elsewhere.
IN_PLACE_ONLY = ("child_named",)
CHILD_WORD_REASONS = CHILD_ANCHORS + ("neighbour", "protected", "competition")


NAME_PART_WORDS = 3


def _short_part(text: str) -> list[str]:
    """The first comma part of a line, if it is short enough to be a name."""
    part = re.split(r"[,;]", text.strip().lstrip("-–—( "))[0]
    return [part] if 0 < len(part.split()) <= NAME_PART_WORDS else []


def name_parts(line: str, reason: str) -> list[str]:
    """The parts of a dropped line that may be a name: the name part of a
    byline (its first comma part, of at most NAME_PART_WORDS words), the
    words just before a grade, student or age marker (or after a child's
    title), and the names in a list of winners."""
    text = line.strip()
    if reason == "protected":
        name = protected_name_line(text)
        return ([name] if len(name.split()) <= NAME_PART_WORDS else []) if name else _short_part(text)
    if reason == "competition":
        parts = [m.group(0) for m in INITIALS_NAME_RE.finditer(text)]
        parts += [re.match(r"[^,;]*", text[m.end():]).group(0) for m in LIST_ITEM_RE.finditer(text)]
        label = PRIZE_LABEL_RE.search(text)
        if label:
            parts += _short_part(text[label.end():])
        return [part for part in parts if len(part.split()) <= NAME_PART_WORDS] or _short_part(text)
    if reason == "neighbour":
        return _short_part(text)
    title = CHILD_TITLE_RE.search(text)
    if reason == "child" and title:
        return [" ".join(text[title.end():].split()[:NAME_PART_WORDS])]
    marker = (GRADE_RE.search(text) or STUDENT_RE.search(text) or STUDENT_GROUP_RE.search(text)
              or STUDENT_PLURAL_RE.search(text) or AGE_BYLINE_RE.search(text) or LATIN_CHILD_RE.search(text)
              or GROUP_BYLINE_RE.search(text))
    if not marker:
        return _short_part(text)
    before = re.split(r"[,;:(]", text[: marker.start()])
    segment = before[-1] if before[-1].strip() or len(before) < 2 else before[-2]
    return [" ".join(segment.split()[-NAME_PART_WORDS:])]


def child_name_parts(
    text: str,
    kind: str | bool | None,
    protection: Protection,
    approved: Approved,
    word_articles: dict,
    title_keys: set = frozenset(),
) -> list[str]:
    """The children's names the rules find in one source text: the name
    parts of the lines child_drops drops (a child's byline, the name line
    next to it, prize and winners lines, the bylines of a children's
    piece), and the names inline_edits blanks. kind: piece_kind (True is
    taken as "children"). A dropped line that is an article's title
    (title_keys: section_key of the titles of pieces that are not
    children's) is not a name, nor is a line after a child's marker line
    (the school or the town), nor a question."""
    kind = "children" if kind is True else (kind or None)
    dropped = child_drops(text, kind, protection)
    found = []
    for k, (s, e, reason) in enumerate(dropped):
        reason = {"child_piece": "protected"}.get(reason, reason)
        if reason not in CHILD_WORD_REASONS or section_key(text[s:e]) in title_keys:
            continue
        if text[s:e].rstrip().endswith("?"):
            continue  # a question ("నా పేరు చెప్పగలరా?"), not a byline
        if reason == "neighbour":
            nxt = dropped[k + 1] if k + 1 < len(dropped) else None
            if not (nxt and nxt[2] in CHILD_ANCHORS + ("student",) and not text[e:nxt[0]].strip()):
                continue
        found += name_parts(text[s:e], reason)
    found += [text[s:e] for s, e, reason in inline_edits(text, approved, word_articles, piece=kind)
              if reason not in IN_PLACE_ONLY]
    return found


# English words a child's byline in Latin letters carries that are not
# names ("Child of the month", "B.V. Student, Class 5").
LATIN_NOT_NAMES = frozenset(
    "Child Children Student Students Class Group Std Standard Grade Balvikas Bal Vikas Sai Sri Sathya School "
    "The Of And Month Page Year Years Old Age Boy Girl Kids Kid".split()
)


def child_name_words(parts: list[str], word_articles: dict, serial_words: set = frozenset()) -> set[str]:
    """The rare words of children's names (child_name_parts): in at most
    CHILD_WORD_MAX_ARTICLES articles, 3 or more code points, not a title,
    holy name or byline word, nor part of a named author's name."""
    return {
        w for part in parts for w in WORD_RE.findall(part)
        if word_articles.get(w, 0) <= CHILD_WORD_MAX_ARTICLES and code_points(w) >= 3
        and not is_stop(w) and w not in serial_words and not w[0].islower()
        and w.capitalize() not in LATIN_NOT_NAMES
    }


# Case endings and "గారు" a name may carry ("<name>కు", "<name>\u200cలు").
NAME_CASE_ENDINGS = ("కు", "కి", "కూ", "కీ", "ని", "నీ", "ను", "తో", "లు", "చే", "కే", "గా", "లో", "దే",
                     "యొక్క", "గారు", "గారి", "గారికి", "గారూ", "ల", "లను", "లకు", "లతో", "తోను", "కూడా")


class WordBlanker:
    """Blanks whole words, also with a case ending (NAME_CASE_ENDINGS)."""

    def __init__(self, words: set[str]):
        self.words = set(words)

    def matches(self, token: str) -> bool:
        if token in self.words:
            return True
        for ending in NAME_CASE_ENDINGS:
            if token.endswith(ending):
                base = token[: -len(ending)]
                if base in self.words or base.rstrip("\u200c") in self.words:
                    return True
        return False

    def spans(self, text: str) -> list[tuple[int, int]]:
        if not self.words or not text:
            return []
        return [m.span() for m in WORD_RE.finditer(text) if self.matches(m.group(0))]

    def blank_with_map(self, text: str):
        spans = self.spans(text)
        if not spans:
            return text, 0, lambda offset: offset
        new, remap = apply_edits(text, [(s, e, BLANK) for s, e in merge_spans(spans)])
        return new, len(spans), remap


# ---------------------------------------------------------------- withheld by default
#
# Nobody can check hundreds of places by hand, so what the review list used
# to ask a person is now resolved by the export itself, conservatively:
# anything uncertain is withheld, dropped or blanked (README "Withheld by
# default"). The rules below come on top of the line and inline rules above.

# Pieces a child wrote, though not in a protected section: a title such as
# "నా బాలవికాస్" or "బాలవికాస్ విద్యార్థి(ని)", or a child's byline among the
# first CHILD_PIECE_HEAD or last CHILD_PIECE_TAIL non-empty lines (a grade,
# "బాలవికాస్ విద్యార్థి", "B.V. Student", "<name>, గ్రూప్ 4,", a child's title or
# an age). A former student ("పూర్వ విద్యార్థి") is an adult. Their bodies
# are withheld like those of protected pieces.
CHILD_PIECE_TITLE_RE = re.compile(
    r"నా\s*బాలవికాస్|బాలవికాస్\s*(?:" + STUDENT_WORD + r"|" + STUDENT_PLURAL + r"|స్టూడెంట్)"
    + r"|" + STUDENT_WORD + r"(?:ని)?\s*నుం(?:చి|డి)|" + BEFORE + r"B\.?\s*V\.?\s*Student",
    re.IGNORECASE,
)
# A child marker in Latin letters or transliterated: "B.V. Student", "(B.V
# student)", "Student", "Class 7", "7th Std", "Grade IV", "స్టూడెంట్".
LATIN_CHILD_RE = re.compile(
    BEFORE + r"B\.?\s*V\.?\s*(?:student|stud)" + AFTER
    + r"|" + BEFORE + r"students?" + AFTER
    + r"|" + BEFORE + r"(?:class|std|grade|standard)\s*[-:.]?\s*(?:[IVX]{1,4}|\d{1,2})" + AFTER
    + r"|" + BEFORE + r"(?:\d{1,2}\s*(?:st|nd|rd|th)|[IVX]{1,4})\s*(?:class|std|grade|standard)" + AFTER
    + r"|స్టూడెంట్",
    re.IGNORECASE,
)
# A former student, or a college student: not clearly a child.
ALUMNI_RE = re.compile(r"పూర్వ\s*" + STUDENT_WORD + r"|అల్యూమ|alumn|కళాశాల|కాలేజ|డిగ్రీ|ఇంజనీరింగ్|college|degree"
                       r"|engineering", re.IGNORECASE)
GROUP_BYLINE_RE = re.compile(
    r"(?:గ్రూప[్ు]|" + BEFORE + r"group)\s*[-–]?\s*\d\s*(?:[,)]|" + STUDENT_WORD + r")", re.IGNORECASE)
CHILD_PIECE_HEAD = 4
CHILD_PIECE_TAIL = 3
CHILD_PIECE_LINE_MAX = 70
# Below the top and above the end (a byline under photo captions, or one
# piece of several merged into one article), a child's byline counts on a
# line of at most this length that ends a paragraph or stands alone.
CHILD_PIECE_MIDDLE_MAX = 60
# A merged piece's title line, before its byline.
CHILD_PIECE_TITLE_MAX = 40
# Labels shown for a withheld piece that has no section name of its own.
WITHHELD_TITLES = {"protected": "పాఠకుల రచన", "child": "బాలల రచన", "competition": "పోటీ రచన",
                   "parent": "పాఠకుల రచన", "children": "బాలల రచన"}
# A parent's piece about their own child ("<name>, పేరెంట్, <town>"), as the
# catalogue reads it (build_catalogue.parent_byline): the role is a comma
# part of a byline in the index, or of a short line among the first
# PARENT_HEAD or last PARENT_TAIL lines. The child is named in it, so it is
# withheld like a child's piece.
PARENT_ROLE_RE = re.compile(r"^(?:బాలవికాస్\s*)?(?:పేరెంట్|పేరెంట్స్|parents?)$", re.IGNORECASE)
PARENT_HEAD = 10
PARENT_TAIL = 8
PARENT_LINE_MAX = 70


# Prose, not a byline: a sentence ends inside the line ("<word>. <word>";
# initials such as "కె. <name>" are too short to count).
SENTENCE_INSIDE_RE = re.compile(r"[" + TE + r"A-Za-z]{4,}[.!?]\s+[" + TE + r"A-Za-z]")
# A play's speaker label ("స్టూడెంట్ 1 : ఉన్నది సార్."): the marker names a role.
SPEAKER_RE = re.compile(r"^[^,:ః]{1,25}[:ః]")


def _child_markers_iter(text: str):
    """Every child marker of the kinds a byline carries (LATIN_CHILD_RE,
    CHILD_TITLE-free): "B.V. student", "8వ తరగతి", "బాలవికాస్ విద్యార్థి"."""
    for rx in (LATIN_CHILD_RE, GRADE_RE, re.compile(r"బాలవికాస్?\s*" + STUDENT_WORD)):
        yield from rx.finditer(text)


def _child_marker(text: str) -> re.Match | None:
    return (
        GRADE_RE.search(text) or LATIN_CHILD_RE.search(text) or CHILD_TITLE_RE.search(text)
        or AGE_BYLINE_RE.search(text) or re.search(r"బాలవికాస్?\s*" + STUDENT_WORD, text) or GROUP_BYLINE_RE.search(text)
    )


def child_byline_marker(line: str, before: str = "") -> bool:
    """A short byline line of a child (see CHILD_PIECE_TITLE_RE). A line
    that is only the marker ("5వ తరగతి", "(గ్రూప్ - 2)", a heading) counts
    when the line before it is the start of the byline ("<name>,")."""
    s = line.strip()
    if not s or len(s) > CHILD_PIECE_LINE_MAX or ALUMNI_RE.search(s):
        return False
    marker = _child_marker(s)
    if not marker or _PLURAL_KIDS_RE.search(s):
        return False  # no marker, or many children ("బాలవికాస్ విద్యార్థినీ, విద్యార్థులు")
    if s.startswith("నేను") and GRADE_RE.search(s):
        return True  # "నేను 9వ తరగతి ...": the child tells the story
    if re.search(r"నా\s*$", s[: marker.start()]):
        return False  # "... అప్పుడు నా వయస్సు 12 సంవత్సరాలు.": someone's recollection, not a byline
    if SENTENCE_INSIDE_RE.search(s):
        return False
    speaker = SPEAKER_RE.match(s)
    if speaker and marker.start() < speaker.end():
        return False
    if not _significant_words(s[: marker.start()] + " " + s[marker.end():]):
        b = before.strip()
        return bool(b) and len(b) <= NEIGHBOUR_MAX_CHARS and b.endswith(",")
    return "," in s or s.startswith(("-", "–", "—", "(")) or len(s) <= 30


def child_piece(title: str | None, series: str | None, lines: list[str], ends: set[int] = frozenset()) -> bool:
    """Did a child write this piece (by its title, or a child's byline)? A
    byline counts among the first CHILD_PIECE_HEAD and last CHILD_PIECE_TAIL
    lines, and further in on a short line (CHILD_PIECE_MIDDLE_MAX) where a
    piece the index merged into this one ends or starts: a line that ends a
    paragraph, opens one, or follows a short title that opens one (ends:
    indexes of lines followed by a blank line), or a dash-led byline
    ("- <name>, 6వ తరగతి, <town>.")."""
    if CHILD_PIECE_TITLE_RE.search(title or "") or CHILD_PIECE_TITLE_RE.search(series or ""):
        return True
    edge = {*range(min(CHILD_PIECE_HEAD, len(lines))), *range(max(0, len(lines) - CHILD_PIECE_TAIL), len(lines))}

    def piece_edge(k: int) -> bool:
        return (k in ends or (k - 1) in ends or lines[k].lstrip().startswith(("-", "–", "—"))
                or (k >= 2 and (k - 2) in ends and len(lines[k - 1].strip()) <= CHILD_PIECE_TITLE_MAX))

    for k, line in enumerate(lines):
        if k not in edge and (len(line.strip()) > CHILD_PIECE_MIDDLE_MAX or not piece_edge(k)):
            continue
        if child_byline_marker(line, lines[k - 1] if k else ""):
            return True
    return False


def parent_piece(lines: list[str], bylines: set[str] = frozenset()) -> bool:
    """Is the piece signed by a parent (see PARENT_ROLE_RE)?"""

    def signed(text: str) -> bool:
        parts = [p.strip(" .-–—:;()") for p in clean_text(text).split(",")]
        return len(parts) >= 2 and any(PARENT_ROLE_RE.match(p) for p in parts[1:])

    zone = [ln.strip() for ln in lines[:PARENT_HEAD] + lines[-PARENT_TAIL:] if len(ln.strip()) <= PARENT_LINE_MAX]
    return any(signed(s) for s in [*bylines, *zone])


def withheld_kind(title: str | None, series: str | None, lines: list[str], protection: Protection,
                  ends: set[int] = frozenset(), bylines: set[str] = frozenset()) -> str | None:
    """Why a piece's body is withheld, or None: "protected" (a children's or
    readers' section, or a protected title), "competition" (a competition
    label near its top), "child" (child_piece) or "parent" (parent_piece).
    lines: the non-empty lines; ends: which of them close a paragraph;
    bylines: the bylines the index found for the piece."""
    if protection.section(title, series):
        return "protected"
    if protection.labels(lines):
        return "competition"
    if child_piece(title, series, lines, ends):
        return "child"
    if parent_piece(lines, bylines):
        return "parent"
    return None


# --- Names shown (20 Dec 2026; replaces decision D) -------------------------
# Contributors declared that their names would be printed, so names and
# bylines are shown and searchable, and no piece is withheld whole for
# privacy (front matter included). Only a child's name is hidden:
#   * a child's byline line (child_byline_line: a class, student, age or
#     child's-title marker where a byline has it, not in running text), and
#     the "<name>," line right next to one that holds its name;
#   * names the inline rules tie to a child (inline_edits);
#   * in a children's piece (piece_kind: a children's section, a story-
#     competition entry, a piece with a child's byline), every byline-shaped
#     line that no adult marker clears, and the piece's title gives way to
#     its section's name; in a parent's piece, the writer's own child named
#     after "మా అబ్బాయి" and the like (kin names).
# Adult markers win over child markers (adult_byline): a title of address
# before the name, "గారు" after it, or an adult role in the byline.
CHILD_KINDS = ("children", "competition", "child")
PIECE_KINDS = CHILD_KINDS + ("parent",)
# The title of address that opens an adult's byline; not "శ్రీ సత్యసాయి ..."
# (a school, a centre) and not a name that begins with "శ్రీ" ("శ్రీనివాస్").
ADULT_HEAD_RE = re.compile(
    r"^(?:శ్రీమతి|శ్రీ|డా\s*॥|డా\.|డాక్టర్|ప్రొ\s*॥|ప్రొఫెసర్|కీ\s*॥\s*శే\s*॥?|sri|shri|smt|dr|mrs|mr|prof)"
    r"(?![" + TE + r"A-Za-z])\.?\s*(?!సత్య|సాయి|షిర్డీ|పుట్టపర్తి)",
    re.IGNORECASE,
)
ADULT_ROLE_RE = re.compile(
    r"^(?:బాలవికాస్\s*|బా\s*\.?\s*వి\s*\.?\s*)?(?:గురువు|గురువులు|గురుమాత|కన్వీనర్|కన్వీనరు|కో-?ఆర్డినేటర్|కోఆర్డినేటర్"
    r"|సంపాదకులు|సంపాదకురాలు|ఉపాధ్యాయుడు|ఉపాధ్యాయిని|ఉపాధ్యాయులు|ప్రధానోపాధ్యాయ\S*|లెక్చరర్|రిటైర్డ్\S*"
    r"|విశ్రాంత\S*|అధ్యక్ష\S*|కార్యదర్శి|పేరెంట్\S*|parents?|ఇన్\u200c?చార్జ్|ఇంచార్జ్|టీచర్|guru|convener|convenor"
    r"|teacher|పూర్వ\s*" + STUDENT_WORD + r"\S*|ex-?student)(?![" + TE + r"A-Za-z])",
    re.IGNORECASE,
)
# The role closing a byline part: "బాలవికాస్ గ్రూప్ 3 గురువు", "8వ తరగతి ఉపాధ్యాయిని".
ADULT_ROLE_END_RE = re.compile(r"(?:^|\s)" + ADULT_ROLE_RE.pattern[1:] + r"\s*$", re.IGNORECASE)
_GARU_RE = re.compile(r"గార(?:ు|ి|ికి|ూ)(?![" + TE + r"])")
_BYLINE_LABEL_RE = re.compile(r"^\s*[-–—(\[]*\s*" + _ROLE)


def adult_byline(line: str) -> bool:
    """Does the first person of a byline line carry an adult marker: a
    title of address before the name ("శ్రీమతి <name>, <town>"), "గారు"
    after it, or an adult role next to it ("<name>, బాలవికాస్ గురువు")? An
    adult marker wins over a child marker on the same line ("<name>, 8వ
    తరగతి ఉపాధ్యాయిని")."""
    s = line.strip().lstrip("-–—([ ").strip()
    label = _BYLINE_LABEL_RE.match(s)
    if label:
        s = s[label.end():]
    if ADULT_HEAD_RE.match(s):
        return True
    parts = [p.strip(" .-–—:;()[]") for p in re.split(r"[,;(]", s)]
    if parts and _GARU_RE.search(parts[0]):
        return True
    return any(ADULT_ROLE_RE.match(p) or ADULT_ROLE_END_RE.search(p) for p in parts[1:4] if p) or bool(
        parts and re.search(r"[-–]\s*" + ADULT_ROLE_RE.pattern[1:], parts[0], re.IGNORECASE))


# Many children ("విద్యార్థినీ, విద్యార్థులు", "గ్రూప్ 2 పిల్లలకు"): not one child's byline.
_PLURAL_KIDS_RE = re.compile(r"పిల్లల|విద్యార్[థధ]ు|విద్యార్[థధ]ినీ|గ్రూప్స్|గ్రూపులు|బాలబాలిక")
_INITIAL_WORD_RE = re.compile(r"^(?:[" + TE + r"]{1,3}|[A-Za-z]{1,2})\.$")


def _byline_shaped(line: str) -> bool:
    """A line shaped like one person's byline: a role label, a dash, or two
    or more comma parts, each part of at most four words (initials aside);
    no quoted words (a heading such as "బాలవికాస్ విద్యార్థి - ‘నీట్’
    విజయం"), no former students and no plural of children. Running text
    that mentions a Balvikas group ("వీటిలో గ్రూప్ 1, 2, 3 విభాగాలలో ...")
    is not one."""
    s = line.strip()
    if re.search(r"[“”‘’\"]", s) or ALUMNI_RE.search(s) or _PLURAL_KIDS_RE.search(s):
        return False
    s = re.sub(r"^\([^)]{0,80}\)\s*", "", s)  # "(స్వామి చెప్పిన కథ ఆధారంగా) సమర్పణః ..."
    label = _BYLINE_LABEL_RE.match(s)
    body = s[label.end():].lstrip(" :ః-–—") if label else s.lstrip("-–—( ")
    parts = [p for p in re.split(r"[,;]", body) if p.strip()]
    if not parts or any(len([w for w in p.split() if not _INITIAL_WORD_RE.match(w)]) > 4 for p in parts):
        return False
    if not (CHILD_TITLE_RE.match(s) or len(s) <= 30 or s.endswith((",", ".", ";", ")", ":"))):
        return False  # running text goes on: "బాలవికాస్ గ్రూప్ -1 శ్లోకాలు, ... అంశాలను"
    return bool(label) or s.startswith(("-", "–", "—", "(")) or len(parts) >= 2


def child_byline_line(line: str, before: str = "") -> bool:
    """A child's byline line under the names-shown policy: a child marker in
    byline position (child_byline_marker) that no adult marker overrules."""
    return child_byline_marker(line, before) and not adult_byline(line)


def piece_kind(title: str | None, series: str | None, lines: list[str], protection: Protection,
               ends: set[int] = frozenset(), bylines: set[str] = frozenset()) -> str | None:
    """What kind of piece this is for the child rules (nothing is withheld):
    "children" (a children's section or title, Protection), "competition"
    (a story-competition label near its top), "child" (a child's byline,
    child_piece), "parent" (signed by a parent, parent_piece), or None."""
    kind = withheld_kind(title, series, lines, protection, ends, bylines)
    return "children" if kind == "protected" else kind


def child_drops(body: str, kind: str | None = None, protection: Protection | None = None
                ) -> list[tuple[int, int, str]]:
    """(start, end, reason) of the lines that hide a child's name, under the
    names-shown policy: child byline lines (child_byline_line), prize and
    winners lines (byline_lines' "competition"), the name line right next
    to a child's byline, and in a children's piece (kind in CHILD_KINDS)
    every byline-shaped line without an adult marker ("child_piece"). Adult
    bylines and lines that only mention a class or an age in running text
    stay."""
    child = kind in CHILD_KINDS
    lines = _lines(body)
    texts = [t for _, _, t in lines]
    nonempty = [i for i, t in enumerate(texts) if t.strip()]
    prev = {i: (nonempty[k - 1] if k else None) for k, i in enumerate(nonempty)}
    nxt = {i: (nonempty[k + 1] if k + 1 < len(nonempty) else None) for k, i in enumerate(nonempty)}
    by_start = {s: i for i, (s, _, _) in enumerate(lines)}
    found = {by_start[s]: reason for s, _, reason in byline_lines(body, set(), protected=child, protection=protection)
             if s in by_start}
    keep: dict[int, str] = {}
    for i in nonempty:
        t = texts[i]
        before = texts[prev[i]] if prev[i] is not None else ""
        reason = found.get(i)
        if child_byline_line(t, before):
            keep[i] = reason if reason in CHILD_ANCHORS else "student"
        elif reason == "competition":
            if not adult_byline(t):
                keep[i] = reason
        elif reason in ("student", "child") and not adult_byline(t) and _byline_shaped(t):
            # "సమర్పణ : <name>, బాలవికాస్ గ్రూప్ ,", "చి॥ <name>": a short byline
            # with a student or child title (byline_lines), no adult marker
            keep[i] = reason
        elif child and reason in ("byline", "dash", "name", "protected", "serial_elsewhere"):
            if not adult_byline(t):
                keep[i] = "child_piece"
    for i, reason in list(keep.items()):
        if reason not in CHILD_ANCHORS and reason != "student":
            continue
        t = texts[i]
        marker = _child_marker(t.strip())
        marker_only = bool(marker) and not _significant_words(
            t.strip()[: marker.start()] + " " + t.strip()[marker.end():])
        for side, j in (("before", prev[i]), ("after", nxt[i])):
            if j is None or j in keep or adult_byline(texts[j]):
                continue
            if marker_only:
                take = side == "before" or neighbour_is_byline(texts[j], t, side)
            elif side == "before":
                # the byline's start runs on into this line ("<name>,\n8వ తరగతి, <town>");
                # a heading above a byline that names the child stays
                n = texts[j].rstrip()
                take = (n.endswith((",", "-", "–")) or _marker_first(t)) and neighbour_is_byline(texts[j], t, side)
            else:
                take = t.rstrip().endswith((",", "-", "–")) and neighbour_is_byline(texts[j], t, side)
            if take:
                keep[j] = "neighbour"
    return [(lines[i][0], lines[i][1], reason) for i, reason in sorted(keep.items())]


def paragraph_ends(text: str) -> tuple[list[str], set[int]]:
    """The non-empty lines of text, and the indexes of those followed by a
    blank line (or the end)."""
    raw = text.split("\n")
    lines: list[str] = []
    ends: set[int] = set()
    for k, line in enumerate(raw):
        if line.strip():
            lines.append(line)
            if k + 1 >= len(raw) or not raw[k + 1].strip():
                ends.add(len(lines) - 1)
    return lines, ends


# The lines around a flagged one: a short line with a class, student or age
# marker, a line of any length with a child's title, "girl"/"boy", winners
# or prizes (review_lines), or a child marker in Latin letters. The line
# goes with FLAG_CONTEXT non-empty lines on each side.
FLAG_CONTEXT = 2
# An e-mail header ("From:", "Sent:") and the short lines after it (the
# sender's name), up to MAIL_HEADER_LINES or a blank line.
MAIL_HEADER_RE = re.compile(r"^\s*(?:from|sent|to|cc|date|subject)\s*:", re.IGNORECASE)
MAIL_FROM_RE = re.compile(r"^\s*from\s*:\s*", re.IGNORECASE)
MAIL_HEADER_LINES = 4
# A letter's signature: "ఇట్లు" (at the start or the end of a line) and the
# SIGNATURE_LINES non-empty lines after it (the name and the place).
SIGNATURE_RE = re.compile(r"(?:^\s*|[.,!]\s*)ఇట్లు(?![" + TE + r"])|(?<![" + TE + r"])ఇట్లు\s*[,.]?\s*$")
SIGNATURE_LINES = 2
# A winners or prize label in any form ("బహుమతి పొందినవాళ్ళు :-", "విజేతలకు
# అభినందనలు", a lottery among the right answers): its whole paragraph goes,
# and a list paragraph next to it.
WINNERS_BLOCK_RE = re.compile(
    PRIZE_LABEL_RE.pattern
    + r"|[బభ]హుమతి\s*పొందిన(?:వాళ్ళు|వాళ్లు|వారు|వారి|వారికి)|[బభ]హుమతులు\s*(?:పొందిన|గెలుచుకున్న)"
    + r"|విజేతల(?:కు|ు\s*గా|ుగా)|విజేత(?:లు)?\s*[:ః\-–]|ఎన్నుకొన్న.{0,60}[బభ]హుమతి|లాటరీ|ఎంపికైన\s*వారు",
    re.IGNORECASE,
)
# A paragraph of more lines than this (or an article without blank lines)
# is not dropped whole: only the label and WINNERS_CONTEXT lines around it.
WINNERS_PARAGRAPH_MAX = 30
WINNERS_CONTEXT = 6
LIST_PARAGRAPH_LINE = 40
# A list of children closed by "మొదలైన (చాలామంది) పిల్లలు" ("... <name>, <town>,
# <I>.<name>, ... మొదలైన చాలామంది పిల్లలు ..."): the closing line and up to
# CHILD_LIST_LINES lines before it in its paragraph go when the list holds
# two or more commas.
CHILD_LIST_CLOSE_RE = re.compile(
    r"(?<![" + TE + r"])(?:మొదలైన|మొదలగు|వంటి|తదితర|లాంటి)\s+(?:\S+\s+){0,2}?"
    r"(?:పిల్లలు|పిల్లల|విద్యార్[థధ]ులు|విద్యార్[థధ]ినులు|చిన్నారులు|బాలలు|బాలబాలికలు)"
)
CHILD_LIST_LINES = 2
# A results list of a competition: "<prize> “<entry title>” <name>, <town>."
# (decision D: entry titles are withheld with the names); also the lines
# after a results header ("కథల పోటీ - 5 ఫలితాలు", "విజేతలు").
PRIZE_QUOTE_RE = re.compile(
    r"(?:ప్రథమ|ద్వితీయ|తృతీయ|మొదటి|రెండవ|రెండో|మూడవ|మూడో|నాల్గవ|నాలుగవ|ప్రత్యేక|ప్రోత్సాహక|కన్సొలేషన్|కన్సోలేషన్"
    r"|(?<!\d)\d{1,2}\s*వ)\s*[బభ]హుమతి\S*\s*[:\-–ః]?\s*[“\"‘']"
)
RESULTS_HEADER_RE = re.compile(r"(?:పోటీ|పోటి).{0,30}(?:ఫలితాలు|విజేతలు)|^\s*(?:ఫలితాలు|విజేతలు)\s*[:\-–]?\s*$")
RESULTS_LINES = 8


def _lines(body: str) -> list[tuple[int, int, str]]:
    """(start, end including the newline, text) of every line."""
    out = []
    pos = 0
    for line in body.split("\n"):
        end = min(pos + len(line) + 1, len(body))
        out.append((pos, end, line))
        pos += len(line) + 1
    return out


def _paragraphs(lines: list[tuple[int, int, str]]) -> list[list[int]]:
    paras: list[list[int]] = []
    cur: list[int] = []
    for i, (_, _, text) in enumerate(lines):
        if text.strip():
            cur.append(i)
        elif cur:
            paras.append(cur)
            cur = []
    if cur:
        paras.append(cur)
    return paras


def _list_like(lines: list[tuple[int, int, str]], para: list[int]) -> bool:
    """Most lines short or numbered: a list of names, not running text."""
    short = sum(1 for i in para if len(lines[i][2].strip()) <= LIST_PARAGRAPH_LINE
                or LIST_NUMBER_RE.match(lines[i][2]))
    return short * 2 >= len(para)


def flagged_lines(body: str) -> list[tuple[int, int, str]]:
    """(start, end, reason) of whole lines to drop around flagged lines (see above)."""
    lines = _lines(body)
    nonempty = [i for i, (_, _, t) in enumerate(lines) if t.strip()]
    rank = {i: k for k, i in enumerate(nonempty)}
    reasons: dict[int, str] = {}

    def around(i: int, before: int, after: int, reason: str) -> None:
        k = rank[i]
        for j in nonempty[max(0, k - before): k + after + 1]:
            reasons.setdefault(j, reason)

    flagged = {offset for offset, _ in review_lines(body)}
    for i in nonempty:
        start, _, text = lines[i]
        if start in flagged or LATIN_CHILD_RE.search(text):
            around(i, FLAG_CONTEXT, FLAG_CONTEXT, "flagged")
        if MAIL_HEADER_RE.match(text):
            reasons[i] = "mail_header"
            for j in range(i + 1, min(i + 1 + MAIL_HEADER_LINES, len(lines))):
                if not lines[j][2].strip():
                    break
                reasons.setdefault(j, "mail_header")
        if SIGNATURE_RE.search(text):
            around(i, 0, SIGNATURE_LINES, "signature")
    para_of = {}
    paras = _paragraphs(lines)
    for p, para in enumerate(paras):
        for i in para:
            para_of[i] = p
    line_starts = [start for start, _, _ in lines]
    for m in CHILD_LIST_CLOSE_RE.finditer(body):
        i = bisect.bisect_right(line_starts, m.start()) - 1
        if i not in rank:
            continue
        span = [j for j in nonempty[max(0, rank[i] - CHILD_LIST_LINES): rank[i] + 1] if para_of.get(j) == para_of[i]]
        if body[lines[span[0]][0]: m.start()].count(",") >= 2:
            for j in span:
                reasons.setdefault(j, "child_list")
    results_left = 0
    for i in nonempty:
        text = lines[i][2]
        if RESULTS_HEADER_RE.search(text) and len(text.strip()) <= LIST_PARAGRAPH_LINE:
            results_left = RESULTS_LINES
            continue
        if PRIZE_QUOTE_RE.search(text) and len(text.strip()) <= PRIZE_LINE_MAX:
            reasons.setdefault(i, "winners_block")
            results_left = max(results_left, 2)
        elif results_left and len(text.strip()) <= PRIZE_LINE_MAX and (
                re.search(r"[“”\"‘’]", text) or "," in text or PRIZE_LABEL_RE.search(text)):
            reasons.setdefault(i, "winners_block")
            results_left -= 1
        else:
            results_left = 0
    for p, para in enumerate(paras):
        labels = [i for i in para if WINNERS_BLOCK_RE.search(lines[i][2])]
        if not labels:
            continue
        if len(para) > WINNERS_PARAGRAPH_MAX:
            for i in labels:
                around(i, WINNERS_CONTEXT, WINNERS_CONTEXT, "winners_block")
            continue
        for i in para:
            reasons.setdefault(i, "winners_block")
        # The list may be the next paragraph (the label ends its own) or the
        # one before (the label opens its own).
        if labels[-1] == para[-1] and p + 1 < len(paras) and len(paras[p + 1]) <= WINNERS_PARAGRAPH_MAX:
            for i in paras[p + 1]:
                reasons.setdefault(i, "winners_block")
        if labels[0] == para[0] and p > 0 and _list_like(lines, paras[p - 1]) \
                and len(paras[p - 1]) <= WINNERS_PARAGRAPH_MAX:
            for i in paras[p - 1]:
                reasons.setdefault(i, "winners_block")
    return [(lines[i][0], lines[i][1], reason) for i, reason in sorted(reasons.items())]


# Credit labels: a credit line goes whole, and inside a longer line the text
# from the label to the line's end goes ("... కృతజ్ఞతలు) సమర్పణ : <name>, <town>").
CREDIT_LABEL = (
    r"(?:సమర్పణ|సేకరణ|సంకలనం|సంకలనము|కూర్పు|అనువాదం|అనువాదము|స్వేచ్ఛానువాదం|తెలుగు\s*సేత|సహకారం"
    r"|రచన|రచయిత్రి|రచయిత|కథ|కవిత|బొమ్మలు|బొమ్మ|చిత్రాలు|చిత్రం|చిత్రీకరణ"
    r"|(?:presented|compiled|written|translated|drawn|illustrated)\s+by|drawings?|illustrations?)"
)
CREDIT_COLON_RE = re.compile(
    BEFORE + CREDIT_LABEL + r"(?:\s*(?:,|మరియు)\s*" + CREDIT_LABEL + r")*\s*(?:[:ః;]+|[-–]{1,2}(?=\s))\s*(?=\S)",
    re.IGNORECASE,
)
# "సమర్పణ <initials>. <name>, <town>", "సేకరణ, సమర్పణ శ్రీ <name>": a label
# without a colon, before initials or a title of address.
CREDIT_OPEN_RE = re.compile(
    r"^\s*[-–—(\[]*\s*" + CREDIT_LABEL + r"(?:\s*(?:,|మరియు)\s*" + CREDIT_LABEL + r")*\s+(?=" + _HON + r"|" + _INITIAL + r")",
    re.IGNORECASE,
)
DEFAULT_BYLINE_MAX = 80
# Words that end the names of places ("<name>, <town>pet", "... నగర్").
PLACE_SUFFIXES = (
    "పేట", "పేట్", "పురం", "పల్లి", "పల్లె", "గూడెం", "పాలెం", "వాడ", "పాడు", "నగర్", "నగరం", "బాద్", "బాదు",
    "పట్నం", "పట్టణం", "గుంట", "కోట", "కొండ", "గిరి", "వరం", "ూరు", "ూర్", "గుడి", "చెరువు", "కాలనీ",
    "జిల్లా", "మండలం", "గ్రామం", "సమితి", "సమితులు", "కేంద్రం",
)
PLACE_WORDS = {
    "హైదరాబాద్", "హైదరాబాదు", "సికింద్రాబాద్", "సికిందరాబాద్", "విజయవాడ", "గుంటూరు", "బెంగుళూరు", "బెంగళూరు",
    "చెన్నై", "మద్రాసు", "ముంబై", "బొంబాయి", "ఢిల్లీ", "పుట్టపర్తి", "విశాఖపట్నం", "విశాఖపట్టణం", "తిరుపతి",
    "నెల్లూరు", "కాకినాడ", "రాజమండ్రి", "రాజమహేంద్రవరం", "ఏలూరు", "ఒంగోలు", "కర్నూలు", "వరంగల్", "ఖమ్మం",
    "శ్రీకాకుళం", "అనంతపురం", "కడప", "చిత్తూరు", "నిజామాబాద్", "కరీంనగర్", "మెదక్", "నల్గొండ", "నల్లగొండ",
    "మహబూబ్‌నగర్", "అదిలాబాద్", "విజయనగరం", "తెలంగాణ", "ఆంధ్రప్రదేశ్", "కర్ణాటక", "తమిళనాడు", "ఒడిశా",
    "అమెరికా", "యు.ఎస్.ఎ", "కెనడా", "లండన్", "ఆస్ట్రేలియా", "సింగపూర్", "దుబాయ్", "జర్మనీ", "జపాన్", "ఇండియా",
    "hyderabad", "secunderabad", "vijayawada", "bangalore", "bengaluru", "chennai", "mumbai", "delhi",
    "puttaparthi", "visakhapatnam", "usa", "uk", "canada", "london", "australia", "singapore", "india",
}
# A name-first byline: "<name>, <place>[, <place>]", also "(<name>, <place>)",
# "- <name>, ...", "<name> : <place>." (a name of at most four words).
_NAME_PART = r"(?:" + _HON + r")?(?:" + _INITIAL + r"){0,4}" + _WORD2 + r"(?:\s+(?:" + _INITIAL + r"){0,2}" + _WORD2 + r"){0,3}"
NAME_FIRST_RE = re.compile(
    r"^\s*(?P<lead>[-–—]{1,2}|\()?\s*(?P<name>" + _NAME_PART + r")\s*(?P<sep>[,:])\s*(?P<rest>[^,:]+(?:,[^,:]+){0,3})$",
    re.IGNORECASE,
)
# "<initials>. <name>. <place>." and a lone "<initials>. <name>".
INITIALS_DOT_RE = re.compile(
    r"^\s*[-–—]?\s*(?:" + _HON + r")?(?:" + _INITIAL + r"){1,4}" + _WORD2 + r"(?:\s+" + _WORD2 + r"){0,2}"
    + r"\s*(?:[.,]\s*" + _WORD2 + r"(?:\s+" + _WORD2 + r"){0,2})?\s*[.,]?\s*$",
    re.IGNORECASE,
)
INITIALS_DOT_MAX = 60
# Roles that make "<name>, <role>" a byline ("<name>, (B.V. Guru)"), with
# the Telugu ones of BYLINE_ROLE_RE.
LATIN_ROLE_RE = re.compile(
    BEFORE + r"(?:B\.?\s*V\.?|guru|convener|co-?ordinator|teacher|student|principal|secretary|president"
    r"|member|volunteer|devotee)" + AFTER,
    re.IGNORECASE,
)
# "<name> <surname>, <place>." with no sign of a byline other than its shape:
# taken for one only on a line of its own after a blank line, with a name
# of rare words (verse and prose continue a paragraph).
LONE_BYLINE_MAX = 45
LONE_PART_WORDS = 2
# A name from the catalogue's review list (load_review_names) on a line of
# at most this length, with at most this many other words, is a byline.
REVIEW_LINE_MAX = 60
REVIEW_OTHER_WORDS = 3
# A byline printed at the end of another line, after a wide gap ("<title> -
# నాటిక          <name>, <town>.", "(... చదవండి.)          - <name>, <town>.") or
# after " - " near the end: the tail is read as a line of its own.
TAIL_GAP_RE = re.compile(r"\S(\s{6,}|\s[-–—]\s)(?=\S)")
TAIL_MAX = 50
# A sign-off with a name: "- ఆశీస్సులతో - <name>.", "ప్రేమతో, <name>".
SIGN_OFF_RE = re.compile(
    r"^\s*[-–—]*\s*(?:ఆశీస్సులతో|ఆశీర్వాదములతో|ఆశీర్వాదాలతో|ప్రేమతో|అభినందనలతో|శుభాకాంక్షలతో|నమస్కారములతో|నమస్కారాలతో"
    r"|భవదీయుడు|భవదీయురాలు|మీ\s*శ్రేయోభిలాషి|శ్రేయోభిలాషి)\s*[,:\-–—!]*\s*(?P<name>\S.*?)\s*[.!]?\s*$"
)
SIGN_OFF_NAME_MAX = 40
# "- <word> - <name>.": one or two words between two dashes, then a name.
DASH_WORDS_DASH_RE = re.compile(r"^\s*[-–—]\s*\S+(?:\s+\S+)?\s*[-–—]\s*(?P<name>[^-–—]{3,40}?)\s*\.?\s*$")
# "<name> (<role>), <place>." and "<name> (<role>)" at the end of a piece.
ROLE_BRACKET_RE = re.compile(
    r"^\s*[-–—]?\s*(?:" + _HON + r")?(?:" + _INITIAL + r"){0,3}" + _WORD2 + r"(?:\s+" + _WORD2 + r"){0,2}"
    r"\s*\([^()\d]{2,50}\)\s*(?:,\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r")?)?\s*\.?\s*$",
    re.IGNORECASE,
)
# A title of address and a name opening a piece ("శ్రీమతి <name>,"), with the
# short lines of roles under it, up to HEAD_HON_LINES non-empty lines.
HEAD_HON_RE = re.compile(
    r"^\s*(?:శ్రీమతి|శ్రీ|డా\s*॥|డా\.|డాక్టర్|ప్రొఫెసర్|ప్రొ\s*॥|sri|smt|dr|prof)\.?\s*(?:" + _INITIAL + r"){0,3}"
    + _WORD2 + r"(?:\s+(?:" + _INITIAL + r"){0,2}" + _WORD2 + r"){0,3}\s*,?\s*$",
    re.IGNORECASE,
)
HEAD_HON_LINES = 3
HEAD_ROLE_LINE_MAX = 60


class Places:
    """Place words, to tell a byline ("<name>, <town>.") from verse or prose
    with commas: the built-in list, the endings of place names, and the
    places the source prints in bylines (after a child's class or student
    marker, or after a detected author's name). Kept in memory only."""

    def __init__(self, words: set[str] = frozenset()):
        self.words = {w.lower() for w in PLACE_WORDS} | {w.lower() for w in words}

    def is_place_word(self, w: str) -> bool:
        lw = w.lower()
        return lw in self.words or (code_points(w) >= 4 and w.endswith(PLACE_SUFFIXES))

    def is_place(self, part: str) -> bool:
        part = part.strip(" .()[]-–—")
        if not part or "జిల్లా" in part or re.search(r"(?<!\d)[1-9]\d{2}\s?\d{3}(?!\d)", part):
            return bool(part)
        if _PLACE_KEY_RE.sub("", part).lower() in JOINED_PLACES:
            return True
        words = WORD_RE.findall(part)
        if not 1 <= len(words) <= 3 or re.search(r"\d", _PIN_SUFFIX_RE.sub("", part)):
            return False
        return any(self.is_place_word(w) for w in words)


# Place names written with dots ("యు.ఎస్.ఏ."), compared without dots and spaces.
_PLACE_KEY_RE = re.compile(r"[\s.\u200c\u200d]+")
JOINED_PLACES = {_PLACE_KEY_RE.sub("", w).lower() for w in (
    "యు.ఎస్.ఎ", "యు.ఎస్.ఏ", "యూ.ఎస్.ఏ", "యూ.ఎస్.ఎ", "యు.కె", "యూ.కే", "U.S.A", "U.K", "U.S",
)}

PLACE_MIN_COUNT = 2
PLACE_RARE_DF = 60
PLACE_MAX_DF = 800


def collect_places(texts: list[tuple[str, set[str]]], word_articles: dict) -> Places:
    """Places printed in bylines of the source (see Places)."""
    seen: dict[str, int] = {}
    for body, names in texts:
        for line in body.split("\n"):
            s = line.strip()
            if not s or len(s) > STUDENT_MAX_LINE:
                continue
            marker = GRADE_RE.search(s) or STUDENT_RE.search(s)
            if marker:
                parts = re.split(r"[,;]", s[marker.end():])
            elif "," in s and any(n and s.lstrip("-–— ").startswith(n) for n in names):
                parts = re.split(r"[,;]", s)[1:]
            else:
                continue
            for part in parts:
                part = part.strip(" .()-–")
                words = WORD_RE.findall(part)
                if 1 <= len(words) <= 3 and not re.search(r"\d", part):
                    for w in words:
                        if code_points(w) >= 3 and not is_stop(w):
                            seen[w] = seen.get(w, 0) + 1
        for m in re.finditer(r"(" + _TE_WORD + r"{3,})\s*జిల్లా", body):
            seen[m.group(1)] = seen.get(m.group(1), 0) + PLACE_MIN_COUNT
    keep = {
        w for w, n in seen.items()
        if word_articles.get(w, 0) <= PLACE_MAX_DF and (n >= PLACE_MIN_COUNT or word_articles.get(w, 0) <= PLACE_RARE_DF)
    }
    return Places(keep)


TAIL_NAME_PLACE_RE = re.compile(
    r"^\s*[-–—]?\s*(?:" + _HON + r")?(?:" + _INITIAL + r"){0,3}" + _WORD2 + r"(?:\s+(?:" + _INITIAL + r"){0,2}"
    + _WORD2 + r"){0,2}\s*(?:\(\s*" + _PLACE + r"\s*\)|,\s*" + _PLACE + r"(?:\s*,\s*" + _PLACE + r"){0,2})\s*\.?\s*$",
    re.IGNORECASE,
)


def _shaped_byline(s: str, places: Places, name_words: set[str], tail: bool = False) -> bool:
    """Is s (a stripped line, or the tail of one) a byline by its shape: a
    sign-off, "- <word> - <name>", "<name> (<role>)", "<initials>. <name>",
    or "<name>, <place>" with a place, a known name word, a role or a sign
    of a byline (a dash, initials, a title of address; at a line's tail
    the place it stands is the sign)?"""
    sign = SIGN_OFF_RE.match(s)
    if sign and len(sign.group("name")) <= SIGN_OFF_NAME_MAX and _significant_words(sign.group("name")) \
            and not SENTENCE_INSIDE_RE.search(sign.group("name")):
        return True
    m = DASH_WORDS_DASH_RE.match(s)
    if m and _significant_words(m.group("name")) and not only_stop_words(m.group("name")):
        return True
    if len(s) <= ROLE_LINE_MAX and ROLE_BRACKET_RE.match(s) and _significant_words(s.split("(")[0]):
        return True
    if tail and TAIL_NAME_PLACE_RE.match(s) and _significant_words(re.split(r"[,(]", s)[0]):
        return True
    if len(s) <= INITIALS_DOT_MAX and INITIALS_DOT_RE.match(s) and _significant_words(s):
        return True
    m = NAME_FIRST_RE.match(s.rstrip(" .)"))
    if not m:
        return False
    name = m.group("name")
    parts = [p for p in (q.strip(" .()[]") for q in m.group("rest").split(",")) if p]
    if not parts or any(len(WORD_RE.findall(p)) > DASH_LIST_PART_WORDS - 1 for p in parts):
        return False
    placed = places.is_place(parts[-1]) or any("జిల్లా" in p for p in parts)
    role = any(LATIN_ROLE_RE.search(p) or BYLINE_ROLE_RE.search(p) for p in parts)
    if only_stop_words(name) or not _significant_words(name):
        # "సత్య, హైదరాబాద్.": a given name that is also a holy word, before a place.
        return placed and m.group("sep") == "," and len(s) <= LONE_BYLINE_MAX and len(name.split()) <= 2
    if m.group("sep") == ":" and not placed:
        return False
    signed = tail or bool(m.group("lead")) or bool(re.match(r"\s*(?:" + _HON + r"|" + _INITIAL + r")", name, re.IGNORECASE))
    known = any(w in name_words for w in WORD_RE.findall(name))
    return placed or known or role or (signed and len(s) <= INITIALS_DOT_MAX)


def default_byline_edits(
    body: str,
    places: Places,
    name_words: set[str] = frozenset(),
    keep_line=None,
    word_articles: dict | None = None,
    name_seqs: set[tuple[str, ...]] = frozenset(),
) -> list[tuple[int, int, str]]:
    """(start, end, reason) of byline-shaped text to drop wherever it stands
    (a whole line, a credit from its label to the line's end, or a byline
    at the end of another line after a wide gap or " - ").

    name_words: words of names that must not stand in a byline (non-serial
    authors detected in the source, children's names, uncleared adults).
    keep_line: a test for lines that stay (the byline of the serial author
    the piece is credited to); every other byline goes.
    word_articles: in how many articles each word occurs (LONE_BYLINE_MAX).
    name_seqs: whole names of contributors the catalogue does not name
    (load_review_names): a short line or tail that holds one is a byline."""
    word_articles = word_articles or {}
    by_first: dict[str, list[tuple[str, ...]]] = {}
    for seq in name_seqs:
        by_first.setdefault(seq[0], []).append(seq)

    def named(s: str) -> bool:
        """s (at most REVIEW_LINE_MAX long) holds a review-list name with at
        most REVIEW_OTHER_WORDS other words, not followed by గారు (an adult
        named in running text, RUNNING_TEXT_NAMES)."""
        if not by_first or len(s) > REVIEW_LINE_MAX:
            return False
        found = [m for m in WORD_RE.finditer(s) if code_points(m.group(0)) >= 3 and not is_stop(m.group(0))]
        words = [m.group(0) for m in found]
        for i, w in enumerate(words):
            for seq in by_first.get(w, ()):
                n = len(seq)
                if tuple(words[i:i + n]) == seq and len(words) - n <= REVIEW_OTHER_WORDS \
                        and not re.match(r"\s*గార", s[found[i + n - 1].end():]):
                    return True
        return False

    out: list[tuple[int, int, str]] = []
    lines = _lines(body)
    nonempty = [k for k, (_, _, t) in enumerate(lines) if t.strip()]
    head = set(nonempty[:HEAD_HON_LINES])
    last = nonempty[-1] if nonempty else None
    head_block = False
    for k, (start, end, text) in enumerate(lines):
        s = text.strip()
        if not s:
            continue
        if head_block:
            # The roles under "శ్రీమతి <name>," at the top, to a line that ends a sentence.
            if len(s) <= HEAD_ROLE_LINE_MAX and not SENTENCE_INSIDE_RE.search(s):
                out.append((start, end, "byline_default"))
                head_block = s.endswith((",", ";", "-", "–"))
                continue
            head_block = False
        if not has_content(s) or (keep_line and keep_line(s)):
            continue
        if k in head and HEAD_HON_RE.match(s) and s.endswith(",") and _significant_words(s):
            out.append((start, end, "byline_default"))
            head_block = True
            continue
        if len(s) <= DEFAULT_BYLINE_MAX and (CREDIT_OPEN_RE.match(s) or CREDIT_COLON_RE.match(s.lstrip("-–—([ "))):
            out.append((start, end, "byline_default"))
            continue
        label = CREDIT_COLON_RE.search(text) or CREDIT_OPEN_RE.search(text)
        if label:
            # Inside a longer line: from the label to the line's end.
            stop = start + len(text.rstrip())
            if stop > start + label.start():
                out.append((start + label.start(), stop, "credit_cut"))
            continue
        gaps = list(TAIL_GAP_RE.finditer(text))
        if gaps:
            gap = gaps[-1]
            rest = text[gap.end(1):].strip()
            wide = not gap.group(1).strip()
            if (rest and len(rest) <= TAIL_MAX and has_content(text[: gap.start(1)])
                    and (wide or re.search(r"[,(]", rest)) and not (keep_line and keep_line(rest))
                    and (_shaped_byline(rest, places, name_words, tail=True) or named(rest))):
                out.append((start + gap.start(1), start + len(text.rstrip()), "tail_byline"))
                continue
        if len(s) > DEFAULT_BYLINE_MAX:
            continue
        if _shaped_byline(s, places, name_words) or named(s):
            out.append((start, end, "byline_default"))
            continue
        m = NAME_FIRST_RE.match(s.rstrip(" .)"))
        if not m or m.group("sep") != "," or not _significant_words(m.group("name")):
            continue
        parts = [p for p in (q.strip(" .()[]") for q in m.group("rest").split(",")) if p]
        words = _significant_words(m.group("name"))
        # "<name> <surname>, <place>." on a line of its own after a blank line,
        # or closing the piece: one of its words (or the place) is not common.
        before = lines[k - 1][2].strip() if k else ""
        if ((not before or k == last) and len(s) <= LONE_BYLINE_MAX and s.endswith(".")
                and 1 <= len(parts) <= 2 and all(len(WORD_RE.findall(p)) <= LONE_PART_WORDS for p in parts)
                and 2 <= len(words) <= 3 and not re.search(r"\d", s)
                and any(word_articles.get(w, 0) <= COMMON_WORD_DF for w in words + _significant_words(parts[-1]))):
            out.append((start, end, "byline_default"))
    return out


# Why lines were dropped (manifest counts): byline_lines' reasons, then the
# rules above.
DROP_REASONS = (
    "name", "dash", "grade", "student", "child", "age", "byline", "neighbour", "competition", "protected",
    "serial_elsewhere", "flagged", "mail_header", "signature", "winners_block", "byline_default", "credit_cut",
    "name_line", "child_list", "tail_byline", "residue", "child_piece",
)
# A piece that keeps less than HEAVY_DROP_SHARE of its text (and had at least
# HEAVY_DROP_MIN_CHARS) is listed for review: did anything of value go?
HEAVY_DROP_SHARE = 0.5
HEAVY_DROP_MIN_CHARS = 200


def combine_drops(drops: list[tuple[int, int, str]]) -> tuple[list[tuple[int, int]], dict[str, int]]:
    """The merged (start, end) spans of all drops, and how many places each
    reason dropped (a place two rules drop counts once, under the first;
    a cut inside a dropped line is not counted)."""
    first: dict[tuple[int, int], str] = {}
    for s, e, reason in drops:
        first.setdefault((s, e), reason)
    counts: dict[str, int] = {}
    counted: list[tuple[int, int]] = []
    for (s, e), reason in sorted(first.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        if any(a <= s and e <= b for a, b in counted):
            continue
        counted.append((s, e))
        counts[reason] = counts.get(reason, 0) + 1
    return merge_spans(list(first)), counts


def name_line_drops(body: str, blanker: NameBlanker) -> list[tuple[int, int, str]]:
    """Lines where a name that is not blanked (a common word or a section
    title the author tagger took for a name) stands as a byline would
    (in_byline_position)."""
    out: list[tuple[int, int, str]] = []
    if not blanker.patterns:
        return out
    for start, end, text in _lines(body):
        t = text.strip()
        if not t or len(t) > NEIGHBOUR_MAX_CHARS:
            continue
        if any(not p.blank and in_byline_position(t, p) for _, _, p in blanker.spans(t, active_only=False)):
            out.append((start, end, "name_line"))
    return out


# (Initials without the spaces after them, so that no run of spaces can be
# split two ways: the pattern must not backtrack.)
_RESIDUE_RE = re.compile(r"(?:" + BLANK + r"|(?:సిహెచ్|హెచ్|ఎక్స్|డబ్ల్యు|డబ్ల్యూ|జెడ్|క్యూ|[" + TE
                         + r"]{1,3}|Ch|[A-Z])[.॥]|[\s.,;:()\[\]\-–—!?'\"‘’“”॥|]|\d)*")


def residue_edits(body: str) -> list[tuple[int, int, str]]:
    """Lines that blanking left with nothing but blanks, initials and
    punctuation ("… <I>.", what remains of a byline): dropped."""
    return [(start, end, "") for start, end, text in _lines(body)
            if BLANK in text and _RESIDUE_RE.fullmatch(text)]


def marked_lines(body: str, spans: list[tuple[int, int]]) -> list[list]:
    """[text, dropped] for each non-empty line of body (review.html)."""
    return [[text.strip(), any(s < end and start < e for s, e in spans)]
            for start, end, text in _lines(body) if text.strip()]


def withheld_title(kind: str, title: str | None, series: str | None, protection: Protection) -> str:
    """The title a withheld piece is shown with: its section's name (see
    Protection.public_title), else a generic label (WITHHELD_TITLES)."""
    if kind == "protected":
        shown = protection.public_title(title, series)
        if shown and shown != BLANK:
            return shown
    return WITHHELD_TITLES.get(kind, WITHHELD_TITLES["protected"])


def review_html(pages: list[dict], data_version: str) -> str:
    """review.html, for the person who confirms the export: every heavy drop
    with its lines (the dropped ones struck through) and the serial authors
    named. It holds source text: it stays in the git-ignored export folder
    and is never loaded, published or committed."""
    esc = html.escape
    out = [
        "<!DOCTYPE html>",
        '<html lang="te"><head><meta charset="utf-8"><title>Privacy review ' + esc(data_version) + "</title>",
        "<style>body{font-family:sans-serif;max-width:60rem;margin:2rem auto;line-height:1.5}"
        "del{color:#a00}section{border-top:1px solid #ccc;margin-top:1.5rem}</style></head><body>",
        "<h1>Privacy review, export " + esc(data_version) + "</h1>",
        "<p>Local only: this page holds text from the source. Do not share, publish or commit it. "
        "Struck-through lines are not exported. When the list is fine, load with "
        "<code>node scripts/load-d1.mjs --remote --reviewed=" + esc(data_version) + "</code>.</p>",
    ]
    for page in pages:
        if "serial_authors" in page:
            out.append("<section><h2>Serial authors named (" + str(len(page["serial_authors"])) + ")</h2><ul>")
            out += ["<li>" + esc(name) + "</li>" for name in page["serial_authors"]]
            out.append("</ul></section>")
            continue
        out.append("<section><h2>" + esc(page["article"]) + " · " + esc(page.get("title") or "") + "</h2>")
        out.append("<p>Edition " + esc(page["edition"]) + ", page " + esc(str(page.get("page") or "?")) + "</p><p>")
        out += [("<del>" + esc(text) + "</del>" if dropped else esc(text)) + "<br>" for text, dropped in page["lines"]]
        out.append("</p></section>")
    out.append("</body></html>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- local names
#
# The search repo's catalogue/authors.local.json (git-ignored, on the
# editor's machine) lists adults who are not cleared to be named. When it
# exists the export reads it and blanks every one of its names and aliases
# everywhere, also as "<initial>. <name word>" and "<name word> గారు". The
# names stay in memory: they are never written to the export, the manifest
# or the review list.
LOCAL_AUTHORS = Path("catalogue") / "authors.local.json"


def load_local_entries(path: Path | None) -> list[tuple[list[str], str]]:
    """(spellings, place) of each person authors.local.json hides
    ("visibility": "hidden"; names are shown by default, and its "review"
    entries only merge spellings)."""
    if not path or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise SystemExit(f"--local-authors {path}: not readable JSON ({err.__class__.__name__})")
    authors = data.get("authors") if isinstance(data, dict) else data
    entries: list[tuple[list[str], str]] = []
    for author in authors if isinstance(authors, list) else []:
        if isinstance(author, dict) and author.get("visibility") == "hidden":
            names = [clean_name(n) for n in [author.get("name"), *_alias_names(author.get("aliases") or [])]
                     if isinstance(n, str) and clean_name(n)]
            place = author.get("place") if isinstance(author.get("place"), str) else ""
            if names:
                entries.append((names, clean_name(place)))
    return entries


def load_local_names(path: Path | None) -> list[str]:
    return [name for names, _ in load_local_entries(path) for name in names]


# The catalogue's review list (catalogue/out/authors_review.csv, git-ignored,
# built from the source by the catalogue): contributors it does not name.
# Their names (two or more words) mark a byline wherever they stand as one
# (REVIEW_LINE_MAX), even when every word is common. Bodies of committees
# and trusts the list holds (INSTITUTION_WORDS) are not people and stay.
REVIEW_CSV = Path("catalogue") / "out" / "authors_review.csv"
INSTITUTION_WORDS = {
    "సమితి", "సమితులు", "సంస్థ", "సంస్థలు", "సంస్థల", "ట్రస్ట్", "మండలి", "సంఘం", "కేంద్రం", "విద్యాలయం",
    "పాఠశాల", "ఆశ్రమం", "ఆర్గనైజేషన్", "ఆర్గనైజేషన్స్", "సేవాదళ్", "samithi", "samiti", "trust",
    "organisation", "organisations", "organization", "organizations",
}


def load_review_names(path: Path | None, serial_words: set[str] = frozenset()) -> set[tuple[str, ...]]:
    """The significant words of each name (and variant) of a contributor
    with status "review": two or more words, not all a serial author's, no
    institution word."""
    out: set[tuple[str, ...]] = set()
    if not path or not path.is_file():
        return out
    import csv

    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("status") != "review":
                continue
            names = [row.get("name") or ""] + [v for v in re.split(r"\s*[|;]\s*", row.get("name_variants") or "") if v]
            for name in names:
                words = tuple(_significant_words(clean_name(re.split(r"[,(]", name)[0])))
                if (len(words) >= 2 and not all(w in serial_words for w in words)
                        and not any(w.lower() in INSTITUTION_WORDS for w in words)):
                    out.add(words)
    return out


# A near miss of an uncleared adult's name (one letter apart after folding)
# is blanked where it stands as theirs: after initials ("<I>. <name>"), or
# before their place ("<name> (<town>)", "<name>, <town>"). Only for name
# words of at least this many code points.
LOCAL_NEAR_MIN_CODEPOINTS = 5


def local_name_patterns(names: list[str], word_articles: dict | None = None) -> list[NamePattern]:
    """Patterns for uncleared adults, on folded text (see fold): every
    spelling with all its words, each significant word after initials or
    before గారు, and a significant word on its own where it is not a common
    word (in at most COMMON_WORD_DF articles of the source; word_articles)."""
    word_articles = word_articles or {}
    folded_df: dict[str, int] = {}
    for w, n in word_articles.items():
        fw = fold(w)
        folded_df[fw] = folded_df.get(fw, 0) + n
    sources: set[tuple] = set()
    extra: dict[str, re.Pattern] = {}
    for name in names:
        words, significant = name_forms_of(name)
        words, significant = tuple(map(fold, words)), tuple(map(fold, significant))
        if not significant:
            continue
        if len(words) >= 2:
            sources.add(words)
        if len(significant) >= 2:
            sources.add(significant)
        for w in significant:
            if code_points(w) < 3:
                continue
            extra.setdefault("i:" + w, re.compile(BEFORE + r"(?:" + _INITIAL + r"){1,4}" + re.escape(w)))
            extra.setdefault("g:" + w, re.compile(BEFORE + re.escape(w) + r"\s*(?=గర(?:ు|ి|ికి|ిని|ితొ)?(?![" + TE + r"]))"))
            if folded_df.get(w, 0) <= COMMON_WORD_DF:
                extra.setdefault("w:" + w, re.compile(BEFORE + re.escape(w)
                                                      + r"(?:" + "|".join(map(fold, NAME_CASE_ENDINGS)) + r")?" + AFTER))
    patterns = []
    for words in sorted(sources, key=lambda w: (-sum(map(len, w)), w)):
        body = NAME_SEP.join(re.escape(w) for w in words)
        patterns.append(NamePattern(len(patterns), words, re.compile(BEFORE + body), False))
    for key in sorted(extra):
        patterns.append(NamePattern(len(patterns), (key,), extra[key], False))
    return patterns


_NEAR_INITIALS_RE = re.compile(BEFORE + r"(?:" + _INITIAL + r"){1,4}(" + _TE_WORD + r"{3,})")
_NEAR_PLACE_RE = re.compile(BEFORE + r"(" + _TE_WORD + r"{3,})[ \t]*[,(][ \t]*(" + _TE_WORD + r"{2,}(?:[ \t]+"
                            + _TE_WORD + r"{2,})?)")


class RegexBlanker(NameBlanker):
    """A NameBlanker over arbitrary regexes. A pattern is tried only when its
    first word is in the text as a substring (also glued to another word).
    guard: a function giving spans that are never blanked (serial authors)."""

    def __init__(self, patterns: list[NamePattern], guard=None):
        super().__init__(patterns)
        self.guard = guard

    def spans(self, text: str, active_only: bool = True) -> list[tuple[int, int, NamePattern]]:
        if not text or not self.patterns:
            return []
        keep = self.guard(text) if self.guard else []
        out = []
        for p in self.patterns:
            first = p.words[0]
            if (first[2:] if first[:2] in ("i:", "g:", "w:") else first) not in text:
                continue
            for m in p.regex.finditer(text):
                if m.end() > m.start() and not any(a < m.end() and m.start() < b for a, b in keep):
                    out.append((m.start(), m.end(), p))
        return out


class LocalBlanker(RegexBlanker):
    """Uncleared adults (authors.local.json): local_name_patterns matched on
    the folded text, and near misses (within_one_edit of a name word of
    LOCAL_NEAR_MIN_CODEPOINTS or more) after initials or before the
    person's place. Spans are mapped back to the original text."""

    def __init__(self, entries: list[tuple[list[str], str]], word_articles: dict | None = None, guard=None):
        super().__init__(local_name_patterns([n for names, _ in entries for n in names], word_articles), guard)
        self.near: list[tuple[set, set]] = []  # (folded name words, folded place words)
        for names, place in entries:
            words = {fold(w) for n in names for w in name_forms_of(n)[1] if code_points(w) >= LOCAL_NEAR_MIN_CODEPOINTS}
            if words:
                self.near.append((words, {fold(w) for w in WORD_RE.findall(place) if code_points(w) >= 3}))
        self.near_pattern = NamePattern(-1, ("near",), _NEAR_INITIALS_RE, False)

    def spans(self, text: str, active_only: bool = True) -> list[tuple[int, int, NamePattern]]:
        if not text or not (self.patterns or self.near):
            return []
        folded, where = fold_with_map(text)
        keep = self.guard(text) if self.guard else []
        found: list[tuple[int, int, NamePattern]] = []
        for p in self.patterns:
            first = p.words[0]
            if (first[2:] if first[:2] in ("i:", "g:", "w:") else first) not in folded:
                continue
            found += [(m.start(), m.end(), p) for m in p.regex.finditer(folded) if m.end() > m.start()]
        if self.near:
            for m in _NEAR_INITIALS_RE.finditer(folded):
                w = m.group(1)
                if any(within_one_edit(w, n) for names, _ in self.near for n in names):
                    found.append((m.start(), m.end(), self.near_pattern))
            for m in _NEAR_PLACE_RE.finditer(folded):
                w, place = m.group(1), set(WORD_RE.findall(m.group(2)))
                if any(place & places and any(within_one_edit(w, n) for n in names) for names, places in self.near):
                    found.append((m.start(1), m.end(1), self.near_pattern))
        out = []
        for s, e, p in found:
            s, e = where[s], where[e]
            if not any(a < e and s < b for a, b in keep):
                out.append((s, e, p))
        return out


# ---------------------------------------------------------------- child name sequences
#
# A child's name found by the rules (see child_name_parts) is also blanked
# as a whole sequence wherever it occurs, however common its words are:
# "<surname> <name>", "<initials>. <name>" and "<name> <name>", also glued
# ("సాయి<name>") or over a line break, and with or without a word such as
# "సాయి" inside it. A sequence of words that are all common (in more than
# COMMON_WORD_DF articles) is not blanked: in protected pieces the line
# rules also take verse for names. Single common words are not blanked
# either (they would cut ordinary text); rare ones are (WordBlanker).
SEQUENCE_MIN_CODEPOINTS = 5
# Whole words only (not "<word>" inside a longer one), but also glued to a
# name piece in front ("సాయి<name>") and with a case ending after ("<name>కు").
SEQUENCE_TAIL = "(?:" + "|".join(sorted(NAME_CASE_ENDINGS, key=len, reverse=True)) + ")?" + AFTER
_WORD_CHAR_RE = re.compile("[" + _WORD_CHARS + "]")
_GLUE_PIECES = tuple(sorted(NAME_PARTS, key=len, reverse=True))


def sequence_head_ok(text: str, start: int) -> bool:
    """A name sequence starts a word, or follows a name piece it is glued to."""
    return start == 0 or not _WORD_CHAR_RE.match(text[start - 1]) or text[:start].endswith(_GLUE_PIECES)


def sequence_patterns(parts, approved: Approved, word_articles: dict | None = None) -> list[NamePattern]:
    word_articles = word_articles or {}
    sources: set[tuple] = set()

    def add(words: tuple) -> None:
        if len(words) < 2 or sum(code_points(w) for w in words) < SEQUENCE_MIN_CODEPOINTS:
            return
        if not any(code_points(w) >= 3 for w in words):
            return
        if all(word_articles.get(w, 0) > COMMON_WORD_DF for w in words if code_points(w) >= 3):
            return
        sources.add(words)

    for part in parts:
        if part in approved:
            continue
        everything = tuple(name_words(part))
        words = tuple(w for w in everything if not is_stop(w))
        for form in {everything, words}:
            add(form)
        for a, b in zip(words, words[1:]):
            if code_points(a) >= 2 and code_points(b) >= 3:
                add((a, b))
    patterns = []
    for words in sorted(sources, key=lambda w: (-sum(map(len, w)), w)):
        if Approved.__contains__(approved, " ".join(words)):
            continue
        body = r"[\s.॥\-–]*".join(re.escape(w) for w in words)
        patterns.append(NamePattern(len(patterns), words, re.compile(body + SEQUENCE_TAIL), False))
    return patterns


class SequenceBlanker(RegexBlanker):
    """Children's name sequences (sequence_patterns), as whole words."""

    def spans(self, text: str, active_only: bool = True) -> list[tuple[int, int, NamePattern]]:
        return [(s, e, p) for s, e, p in super().spans(text, active_only) if sequence_head_ok(text, s)]


# ---------------------------------------------------------------- contacts

# Contact details are never exported, whatever the options. E-mail
# addresses and UPI ids ("<handle>@<domain or bank>"); phone and account
# numbers: nine or more digits in groups, one of them at least four long
# (a phone number such as "0NN-NNNN NNNN"; not a date or "10 11 12 13"), or six
# or more after a phone label; bank details (IFSC, account number, "Name of
# the Bank", "Branch Name", "Account Holder", a long number next to
# "బ్యాంక్"). A line
# with bank details is dropped; so is a short line with any other detail
# (an address or contact block); in a longer line only the detail is cut.
AT_HANDLE_RE = re.compile(r"[A-Za-z0-9._%+\-]+\s?@\s?[A-Za-z0-9\-]+(?:\s?\.\s?[A-Za-z0-9\-]+)*")
LONG_NUMBER_RE = re.compile(r"(?<!\d)\+?\d[\d \-]{7,}\d(?!\d)")
PHONE_LABEL_RE = re.compile(
    BEFORE + r"(?:ఫోన్|ఫోను|సెల్|మొబైల్|ఫ్యాక్స్|phone|ph|tel|telephone|cell|mobile|mob|fax|whats\s?app)\.?\s*"
    + r"(?:no\.?|నెం\.?|నంబరు)?\s*[:.\-–]?\s*\+?\d[\d \-/,]{4,}\d",
    re.IGNORECASE,
)
BANK_RE = re.compile(
    BEFORE + r"(?:IFSC|MICR|SWIFT|A/?c\.?\s*No|Account\s*(?:No|Number))|ఖాతా\s*(?:నెం|నంబరు|సంఖ్య)|అకౌంట్"
    + r"|" + BEFORE + r"(?:Name\s*of\s*(?:the\s*)?Bank|Branch\s*(?:Name|Code)|(?:A/?c\.?|Account)\s*Holder)"
    + r"|(?<!\d)\d{5,}(?!\d)[^\n\d]{0,15}(?:బ్యాంక్|బ్యాంకు|Bank)"
    + r"|(?:బ్యాంక్|బ్యాంకు|Bank)[^\n\d]{0,40}?(?:నెం|నంబరు|No)\s*\.?\s*[:\-]?\s*\d{5,}"
    + r"|" + BEFORE + r"[A-Z]{4}0[A-Z0-9]{6}" + AFTER,
    re.IGNORECASE,
)
# A home address: a flat or door number ("F<n>, <letter> Block, <apartments>,",
# "H.No. <n>-<n>-<n>", "నెం. <n>-<block>, <colony>, <city>-<PIN>"), and the short
# address lines just after it, up to the one with the postal code
# ("<area>, <locality>,", "<city> - 100 001.").
ADDRESS_RE = re.compile(
    r"(?<![A-Za-z0-9])F\s*\d{1,3}\s*,|(?<![A-Za-z])[A-Z]\s*-?\s*Block(?![A-Za-z])"
    r"|(?<![A-Za-z])(?i:flat|h|d|door|plot|house)\s*\.?\s*(?i:no)\s*[.:]?\s*\d"
    r"|(?<![A-Za-z])(?:Flat|FLAT)\s*-?\s*\d{1,4}\s*[,/]"
    r"|(?:ఇంటి|ఇం|డో|ప్లాట్|ఫ్లాట్)\s*\.?\s*నెం|(?<![" + TE + r"])నెం\s*\.?\s*\d+\s*-\s*\w"
    r"|(?<![" + TE + r"])(?:ఫ్లాట్|ఎఫ్)\s*-?\s*\d{1,3}\s*,"
    r"|(?<![" + TE + r"])(?:ఎ|బి|సి|డి|ఇ|ఎఫ్|జి)\s*-?\s*బ్లాక్(?![" + TE + r"])"
)
PIN_LINE_RE = re.compile(r"[-–,]\s*[1-9]\d{2}\s?\d{3}\s*\.?\s*$")
ADDRESS_FOLLOW_LINES = 3
ADDRESS_LINE_MAX = 60
CONTACT_LINE_MAX = 120
CONTACT_KINDS = ("email", "phone", "bank", "address")


def contact_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, kind) of each contact detail in text; kind is one of CONTACT_KINDS."""
    found = [(m.start(), m.end(), "email") for m in AT_HANDLE_RE.finditer(text)]
    found += [(m.start(), m.end(), "phone") for m in PHONE_LABEL_RE.finditer(text)]
    for m in LONG_NUMBER_RE.finditer(text):
        groups = re.findall(r"\d+", m.group(0))
        if sum(len(g) for g in groups) >= 9 and max(len(g) for g in groups) >= 4:
            found.append((m.start(), m.end(), "phone"))
    found += [(m.start(), m.end(), "bank") for m in BANK_RE.finditer(text)]
    found += [(m.start(), m.end(), "address") for m in ADDRESS_RE.finditer(text)]
    # one detail found by two patterns (a label and its number) counts once
    out: list[tuple[int, int, str]] = []
    for span in sorted(found, key=lambda x: (x[0], -x[1])):
        if out and span[1] <= out[-1][1]:
            continue
        out.append(span)
    return out


def contact_edits(text: str) -> tuple[list[tuple[int, int, str]], dict[str, int]]:
    """Edits (for apply_edits) that take every contact detail out of text,
    and how many of each kind there were (plus "lines" dropped)."""
    edits: list[tuple[int, int, str]] = []
    counts = {kind: 0 for kind in CONTACT_KINDS}
    counts["lines"] = 0
    pos = 0
    address_left = 0  # short address lines still expected after a house number
    for line in text.split("\n"):
        found = contact_spans(line)
        size = len(line.strip())
        if found:
            for _, _, kind in found:
                counts[kind] += 1
            if size <= CONTACT_LINE_MAX or any(kind == "bank" for _, _, kind in found):
                edits.append((pos, min(pos + len(line) + 1, len(text)), ""))
                counts["lines"] += 1
            else:
                edits.extend((pos + s, pos + e, "") for s, e in merge_spans([(s, e) for s, e, _ in found]))
            if any(kind == "address" for _, _, kind in found) and not PIN_LINE_RE.search(line):
                address_left = ADDRESS_FOLLOW_LINES
        elif address_left and size:
            if size <= ADDRESS_LINE_MAX and (line.rstrip().endswith(",") or PIN_LINE_RE.search(line)):
                edits.append((pos, min(pos + len(line) + 1, len(text)), ""))
                counts["address"] += 1
                counts["lines"] += 1
                address_left = 0 if PIN_LINE_RE.search(line) else address_left - 1
            else:
                address_left = 0
        pos += len(line) + 1
    return edits, counts


def without_contacts(text: str | None) -> tuple[str | None, list[str]]:
    """Text with its contact details cut out (titles, catalogue text), and their kinds."""
    found = contact_spans(text) if text else []
    if not found:
        return text, []
    out, _ = apply_edits(text, [(s, e, "") for s, e in merge_spans([(s, e) for s, e, _ in found])])
    return out.strip(), [kind for _, _, kind in found]


# The edition's front matter (article_builder.py): the contents list, which
# names every contributor, children included, and the masthead. Its
# contents are in the catalogue, so its text is not exported.
FRONT_MATTER_IDS = frozenset({"00_front_matter"})


# ---------------------------------------------------------------- article view
#
# /api/article/:id shows a piece as text only when that text is reliably the
# piece's own, whole and cleanly decoded; otherwise the site opens the PDF
# (README, "Article view"). The index cuts articles by page: a body is every
# block of the pages from the contents page's start page to the next entry's,
# so pieces that share a page share a body, and a piece that runs on past its
# last page leaves its tail at the top of the next piece's body. Every rule
# below is a reason NOT to show the text; the thresholds come from the
# distribution over the full archive (manifest article_view.distribution).

# Front/back matter and the whole-edition fallback (article_builder.py).
SPECIAL_ARTICLE_IDS = frozenset({"00_front_matter", "99_back_matter", "00_full_edition"})
READ_REASONS = ("withheld", "low_quality", "no_text")
QUALITY_REPORT = Path("archive") / "quality_report.json"
# Shown text (after the scrub) shorter than this is a caption, a drawing's
# label or a fragment: two or three sentences at most (archive, cut text: 75
# pieces under 100 characters, 21 from 100 to 199, then 21 from 200 to 249,
# 24 to 299 and 71 to 399).
READ_MIN_CHARS = 200
# The privacy scrub may drop lines; a piece that kept less than this share of
# its characters reads as a cut-up text (archive: 131 pieces under 0.8, 14
# of them under 0.5; 179 from 0.8 to 0.9, the rest above).
READ_MIN_KEPT = 0.8
# Names the scrub replaced with "…" in the piece, at most: a text with more
# gaps reads badly (archive: 1,872 pieces with none, 392 one, 115 two, 54
# three, 91 more).
READ_MAX_BLANKS = 3
# Decoding slips in the shown text: at most this many, and at most this many
# per 1,000 Telugu letters (see garbles(); archive: 2,379 pieces with none,
# 125 with one, 20 with more; a single slip in a short piece is rate > 0.5).
READ_MAX_GARBLES = 1
READ_MAX_GARBLE_RATE = 0.5
# The title must start within this many letters (Telugu letters, Latin
# letters and digits) of the body's start, or open a heading line further in.
TITLE_HEAD_KEYS = 120
# Text before a heading that is still a label (a section name over the title,
# "మీ పేజి :"), not the previous piece's tail: at most this many letters, and
# no line ending a sentence.
LABEL_MAX_KEYS = 30
_SENTENCE_END_RE = re.compile(r"[.?!।॥)\"”’]\s*$")
_CLOSED_END_RE = re.compile(r"(?:[.?!।॥)\]\"”’»…:;]|సమాప్తం|సశేషం|శాంతిః)\s*$")
_SIGN_OFF_END_RE = re.compile(r"^\s*[-–—]\s*\S.{0,30}$")
_KEY_DROP_RE = re.compile(r"[^\u0c00-\u0c7fA-Za-z0-9]+")

TE_LETTER = r"[\u0c00-\u0c7f]"
# Leftover glyph bytes (qa_metrics.py in the search repo): Latin-1, Latin
# extended, Greek, maths and symbol-font characters touching a Telugu letter.
# Curly quotes are left out: "‘సాయి’కి" (quote, then a case ending) is how
# the magazine prints a quoted word (334 of 400 such hits in the archive).
_GLYPH_CLASS = r"[\u0080-\u00bf\u00c0-\u024f\u0370-\u03ff\u2200-\u22ff\uf000-\uf0ff]"
_CONTROL_CLASS = r"[\x00-\x08\x0b-\x1f\x7f\ue000-\uefff\uf100-\uf8ff]"
GARBLE_RE = re.compile(
    rf"(?<={TE_LETTER}){_GLYPH_CLASS}|{_GLYPH_CLASS}(?={TE_LETTER})"
    # one Latin letter inside a Telugu word (a loanword "EAMCETలో" is a run)
    rf"|(?<={TE_LETTER})[A-Za-z](?={TE_LETTER})"
    rf"|(?<={TE_LETTER}){_CONTROL_CLASS}|{_CONTROL_CLASS}(?={TE_LETTER})"
    # ళ-vattu after another consonant (a misread Anu 6 glyph), X్X్X
    r"|[\u0c15-\u0c32\u0c34-\u0c39][\u0c3e-\u0c4c\u0c55\u0c56]*\u0c4d\u0c33"
    r"|([\u0c15-\u0c39])\u0c4d\1\u0c4d\1"
    # a vowel sign or virama cut off from its consonant (at a word's start)
    r"|(?:^|(?<=[\s\u200c\u200d.,;:!?\-—–\"'()]))[\u0c3e-\u0c4d\u0c55\u0c56\u0c01-\u0c03]",
    re.MULTILINE,
)


# Titles are compared on their letters only, with vowel length, ఱ/ర and
# థ/ధ folded (the contents page and the page heading often differ there).
_HEAD_FOLD = {**_FOLD, ord("\u0c25"): "\u0c27"}


def text_key(text: str | None) -> str:
    """Letters and digits only (Telugu, Latin), Latin lower-cased: for comparing titles."""
    return _KEY_DROP_RE.sub("", text or "").lower()


def head_key(text: str | None) -> str:
    """text_key, folded for comparing a title with a heading."""
    return text_key(text).translate(_HEAD_FOLD)


def _key_map(text: str) -> tuple[str, list[int]]:
    """head_key(text) and, for each of its characters, the offset in text."""
    chars, where = [], []
    for i, ch in enumerate(text):
        if not _KEY_DROP_RE.match(ch):
            f = ch.lower().translate(_HEAD_FOLD)
            if f:
                chars.append(f)
                where.append(i)
    return "".join(chars), where


def garbles(text: str) -> int:
    """Decoding slips: leftover glyph bytes, control or private-use characters
    and impossible sign sequences next to Telugu letters."""
    return sum(1 for _ in GARBLE_RE.finditer(text or ""))


def telugu_letters(text: str) -> int:
    return sum(1 for ch in text or "" if "\u0c00" <= ch <= "\u0c7f")


HEADING_SIMILARITY = 0.8


def find_heading(title: str | None, body: str, lines_only: bool = False) -> tuple[int, int, bool] | None:
    """Where the piece's own heading is in its body: (start of its line,
    letters before it, at the top?). None: not found.

    The title (its first 16 letters, compared on head_key) either starts
    within TITLE_HEAD_KEYS letters of the body's start, or opens a heading
    line: a line that is not much more than the title. Otherwise the first
    heading-sized line that reads like the title (difflib ratio at least
    HEADING_SIMILARITY: "సంక్రాంతి సంబరం" for "సంక్రాంతి సంభరం"). A title of
    two or three letters must be a line of its own. lines_only: heading
    lines only, also at the top."""
    tk = head_key(title)
    if len(tk) < 2:
        return None
    key, where = _key_map(body)
    if len(tk) >= 4:
        needle = tk[:16]
        pos = key.find(needle)
        while pos != -1:
            at = where[pos]
            line_start = body.rfind("\n", 0, at) + 1
            line_end = body.find("\n", at)
            line_key = head_key(body[line_start:line_end if line_end != -1 else len(body)])
            heading_line = line_key.startswith(needle) and len(line_key) <= len(tk) + 12
            if heading_line or (pos <= TITLE_HEAD_KEYS and not lines_only):
                return line_start, pos, pos <= TITLE_HEAD_KEYS
            pos = key.find(needle, pos + 1)
    offset = 0
    seen = 0
    for line in body.split("\n"):
        line_key = head_key(line)
        if line_key and (line_key == tk or (
                len(tk) >= 6 and len(tk) // 2 <= len(line_key) <= len(tk) + 12
                and difflib.SequenceMatcher(None, line_key, tk, autojunk=False).ratio() >= HEADING_SIMILARITY)):
            return offset, seen, seen <= TITLE_HEAD_KEYS
        seen += len(line_key)
        offset += len(line) + 1
    return None


def heading_of(titles, body: str, lines_only: bool = False) -> tuple[int, int, bool] | None:
    """find_heading with the first of several spellings of a title that is found."""
    for title in titles:
        found = find_heading(title, body, lines_only)
        if found:
            return found
    return None


def label_only(prefix: str) -> bool:
    """Text before a heading that is a label over it, not another piece's tail."""
    if len(text_key(prefix)) > LABEL_MAX_KEYS:
        return False
    return not any(_SENTENCE_END_RE.search(line) for line in prefix.split("\n") if line.strip())


@dataclass
class Segment:
    """How the index cut one article out of its edition's pages."""

    group: tuple = ()  # pieces with the same body (their pages are the same), itself included
    overlap: bool = False  # its pages overlap another piece's without the same body: no clean cut
    spills: bool = False  # the next page does not open with the next piece's heading (or a label over it)
    next_group: tuple = ()  # the pieces that start on the next page


def segments(arts: list[tuple[str, str, int | None, int | None, str]]) -> dict[str, Segment]:
    """Per article id of ONE edition: (id, title, start page, end page, source body)."""
    normal = [a for a in arts if a[0] not in SPECIAL_ARTICLE_IDS]
    out = {a[0]: Segment() for a in arts}
    same: dict[str, list[str]] = {}
    for a in normal:
        if a[4].strip():
            same.setdefault(a[4], []).append(a[0])
    for a in normal:
        seg = out[a[0]]
        group = same.get(a[4], []) if a[4].strip() else []
        if len(group) > 1:
            seg.group = tuple(group)
        if a[2] and a[3]:
            for b in normal:
                if b is not a and b[0] not in group and b[2] and b[3] and a[2] <= b[3] and b[2] <= a[3]:
                    seg.overlap = True
                    break
    starts: dict[int, list] = {}
    for a in arts:
        if a[0] not in FRONT_MATTER_IDS and a[2]:
            starts.setdefault(int(a[2]), []).append(a)

    def opens_cleanly(group: list) -> bool:
        if any(b[0] in SPECIAL_ARTICLE_IDS for b in group):
            return False
        found = [f for f in (find_heading(b[1], b[4]) for b in group) if f]
        return bool(found) and label_only(group[0][4][:min(f[0] for f in found)])

    for a in normal:
        nxt = starts.get(int(a[3]) + 1) if a[3] else None
        if nxt:
            out[a[0]].next_group = tuple(b[0] for b in nxt)
            out[a[0]].spills = not opens_cleanly(nxt)
    return out


ITEM_RE = re.compile(
    r"^\s*(?:\(?\d{1,3}\s*[.)]|[\u0c05-\u0c14]\s*[.)]|[A-Za-z]\s*[.)]|[-–•●*]\s)"  # 1. 2) (3) అ) a. - •
    r"|^\s*[^\s:ః.]{1,20}(?:\s[^\s:ః.]{1,20})?\s*[:ః]"  # a label or speaker: up to two words and a colon
)
VERSE_END_RE = re.compile(r"(?:॥|।|\|\|)\s*$")
_INNER_SENTENCE_RE = re.compile(r"[.?!।]\s+\S")
_FOLIO_RE = re.compile(r"^\s*\d{1,3}\s*$")
_MONTHS = ("జనవరి|ఫిబ్రవరి|మార్చి|ఏప్రిల్|ఏప్రియల్|మే|జూన్|జూలై|జులై|ఆగస్టు|ఆగష్టు|ఆగస్ట్|సెప్టెంబర్|సెప్టెంబరు|"
           "అక్టోబర్|అక్టోబరు|నవంబర్|నవంబరు|డిసెంబర్|డిసెంబరు")
_FOOTER_RE = re.compile(r"^\s*(?:\d{1,3}\s+)?(?:" + _MONTHS + r")\s*[-,]?\s*\d{4}(?:\s+\d{1,3})?\s*$")
_TE_COMBINING = re.compile(r"^[\u0c00-\u0c04\u0c3c\u0c3e-\u0c56\u0c62\u0c63]")
_WORD_TAIL_RE = re.compile(r"([\u0c00-\u0c7f\u200c\u200d]+|[A-Za-z]+)(-?)$")
_WORD_HEAD_RE = re.compile(r"^([\u0c00-\u0c7f\u200c\u200d]+|[A-Za-z]+)")


_ORNAMENT_RE = re.compile(r"^[A-Za-z](?:\s+[A-Za-z])*$")


def furniture(line: str) -> bool:
    """Page furniture, not text: a page number, a month-and-year footer, a
    line without a letter or digit, single Latin letters (an ornament font:
    "V", "P P P P")."""
    return bool(_FOLIO_RE.match(line) or _FOOTER_RE.match(line) or _ORNAMENT_RE.match(line)
                or not re.search(r"[\u0c00-\u0c7fA-Za-z0-9]", line))


# Running heads and feet ("సత్యసాయి బాలవికాస్", "ప్రత్యేక సంచిక 2025"): a
# short line on at least this many of an edition's page ranges, and on at
# least this share of them.
RUNNING_LINE_MAX = 40
RUNNING_MIN_PIECES = 3
RUNNING_MIN_SHARE = 0.25


def _line_norm(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


def running_lines(bodies) -> set[str]:
    """The running heads and feet of ONE edition, from its articles' bodies
    (a body is the text of the article's pages; same bodies count once)."""
    distinct = {b for b in bodies if b.strip()}
    seen: dict[str, int] = {}
    for body in distinct:
        for line in {_line_norm(line) for line in body.split("\n")}:
            if line and code_points(line) <= RUNNING_LINE_MAX:
                seen[line] = seen.get(line, 0) + 1
    need = max(RUNNING_MIN_PIECES, RUNNING_MIN_SHARE * len(distinct))
    return {line for line, n in seen.items() if n >= need}


def midline_words(texts) -> set[str]:
    """Words seen inside a line (not first or last on it): whole words, never
    the halves of a word that a line break cut."""
    out: set[str] = set()
    for text in texts:
        for line in text.split("\n"):
            words = WORD_RE.findall(line)
            out.update(words[1:-1])
    return out


def _joint(left: str, right: str, words: set[str]) -> tuple[str, str]:
    """How two lines of one paragraph meet: (left, separator). The separator
    is a space, or nothing where the line break cut a word (a vowel sign
    opens the next line, or the halves make a word seen whole elsewhere while
    one of them is not a word); a hyphen at the break goes when the halves
    make a known word."""
    if _TE_COMBINING.match(right):
        return left, ""
    tail, head = _WORD_TAIL_RE.search(left), _WORD_HEAD_RE.match(right)
    if tail and head:
        a, hyphen, b = tail.group(1), tail.group(2), head.group(1)
        if a + b in words and (hyphen or not (a in words and b in words)):
            return (left[: tail.start(2)], "") if hyphen else (left, "")
        if hyphen and a[-1:].isascii():
            return left, ""  # "well-" + "known": the hyphen stays
    return left, " "


def keep_lines(lines: list[str]) -> bool:
    """Verse or a list: lines are kept as printed."""
    if len(lines) < 2:
        return False
    if sum(1 for line in lines if ITEM_RE.match(line)) * 5 >= len(lines) * 3:
        return True
    lengths = [code_points(line) for line in lines]
    return (sum(lengths) / len(lengths) <= 40 and max(lengths) <= 60
            and not any(_INNER_SENTENCE_RE.search(line) for line in lines))


def same_heading(line: str, title: str | None) -> bool:
    """A line that only repeats the title (the heading the site shows anyway)."""
    lk, tk = head_key(line), head_key(title)
    if not lk or not tk:
        return False
    if lk == tk or (lk.startswith(tk) and len(lk) <= len(tk) + 2):
        return True
    return len(tk) >= 6 and abs(len(lk) - len(tk)) <= 3 and \
        difflib.SequenceMatcher(None, lk, tk, autojunk=False).ratio() >= HEADING_SIMILARITY


def paragraphs(body: str, title: str | None, words: set[str],
               running: set[str] = frozenset()) -> tuple[list[str], str]:
    """Display paragraphs from a (scrubbed, cut) body, and the same text with
    each joined line break put back, for the privacy checks.

    Blank lines part paragraphs; the lines of one are joined (_joint), except
    verse and lists, whose lines stay apart ("\n" inside the paragraph;
    render with white-space: pre-line), and before a list item, a label or
    after a verse end. Page furniture, the edition's running heads and feet
    (running_lines) and a first line that only repeats the title are left
    out."""
    shown: list[str] = []
    check: list[str] = []
    for block in re.split(r"\n[ \t]*\n", body):
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in block.split("\n")]
        lines = [line for line in lines if line and not furniture(line) and line not in running]
        if not shown and lines and same_heading(lines[0], title):
            lines = lines[1:]
        if not lines:
            continue
        if keep_lines(lines):
            shown.append("\n".join(lines))
            check.append("\n".join(lines))
            continue
        text = mark = lines[0]
        for prev, line in zip(lines, lines[1:]):
            if ITEM_RE.match(line) or VERSE_END_RE.search(prev):
                text, mark = text + "\n" + line, mark + "\n" + line
                continue
            # The decision depends only on the end of the left text, the same in both.
            text, sep = _joint(text, line, words)
            mark, _ = _joint(mark, line, words)
            text += sep + line
            mark += ("\n" if sep else "") + line
        shown.append(text)
        check.append(mark)
    return shown, "\n\n".join(check)


def load_quality(path: Path | None) -> dict[str, str] | None:
    """Edition id -> status from the search repo's archive/quality_report.json
    ("indexed-good", "indexed-degraded", ...). None: no report."""
    if not path or not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(e.get("edition_id")): str(e.get("status")) for e in data.get("editions") or [] if isinstance(e, dict)}


def load_series_refs(path: Path | None) -> dict[str, tuple[str, str, str | None]]:
    """Catalogue article ref -> (series id, name, gloss), from catalogue.json."""
    if not path or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for ser in data.get("series") or [] if isinstance(data, dict) else []:
        if not isinstance(ser, dict) or not isinstance(ser.get("id"), str) or not isinstance(ser.get("name"), str):
            continue
        gloss = ser.get("gloss") if isinstance(ser.get("gloss"), str) else None
        for entry in ser.get("entries") or []:
            if isinstance(entry, dict) and isinstance(entry.get("ref"), str):
                out.setdefault(entry["ref"], (ser["id"], ser["name"], gloss))
    return out


# Checks that keep a piece's text off the article view, by the reason shown.
# The first reason that has a check holding wins (withheld, then no_text,
# then low_quality).
VIEW_CHECKS = {
    "withheld": ("front_matter", "withheld_piece", "scrub_dropped", "scrub_blanked", "privacy_recheck"),
    "no_text": ("short",),
    "low_quality": ("not_a_piece", "no_quality_report", "edition_not_in_report", "edition_degraded",
                    "needs_review", "shared_pages", "runs_on", "no_heading", "ends_open", "continued_inside",
                    "other_answers", "magazine_notice", "garbled"),
}
# The indexer's review flags (qa_metrics.article_review_flags) that mean the
# text itself is doubtful; empty_body is "short" anyway, author_uncertain is
# not about the text.
DOUBT_FLAGS = frozenset({"unmapped_glyph", "glyph_split_matra", "layout_gap", "toc_mismatch", "unreadable_flags"})
_BUCKETS = {
    "garbles": (0, 1, 2, 3, 4, 5),
    "garbles_per_1000_letters": (0, 0.25, 0.5, 1, 2),
    "kept_share": (0.5, 0.6, 0.7, 0.8, 0.9, 0.95),
    "blanks_added": (0, 1, 2, 3, 5, 10),
    "chars_shown": (50, 100, 200, 300, 500, 1000),
}


def new_view_stats() -> dict:
    return {"reasons": {"readable": 0, **{r: 0 for r in READ_REASONS}},
            "checks": {c: 0 for cs in VIEW_CHECKS.values() for c in cs},
            "only_check": {c: 0 for cs in VIEW_CHECKS.values() for c in cs},
            "distribution": {name: {} for name in _BUCKETS}}


def _bucket(name: str, value: float) -> str:
    edges = _BUCKETS[name]
    if name in ("kept_share", "chars_shown"):  # [lo, hi)
        lo = None
        for edge in edges:
            if value < edge:
                return f"<{edge}" if lo is None else f"{lo}-{edge}"
            lo = edge
        return f">={edges[-1]}"
    for edge in edges:  # counts and rates: exact for the first edge, then (lo, hi]
        if value <= edge:
            return str(edge) if edge == edges[0] or name == "garbles" else f"<={edge}"
    return f">{edges[-1]}"


def sorted_buckets(name: str, dist: dict) -> dict:
    """A distribution's buckets in the order of their edges."""
    order = {}
    for i, edge in enumerate(_BUCKETS[name]):
        for label in (str(edge), f"<{edge}", f"<={edge}"):
            order.setdefault(label, 2 * i)
        for label in (f">={edge}", f">{edge}"):
            order.setdefault(label, 2 * i + 1)
    for label in dist:
        if "-" in label:  # "lo-hi": just under hi
            order[label] = order.get(f"<{label.split('-')[1]}", 0)
    return {k: dist[k] for k in sorted(dist, key=lambda k: (order.get(k, 99), k))}


def view_reason(checks: list[str]) -> str | None:
    for reason, names in VIEW_CHECKS.items():
        if any(c in checks for c in names):
            return reason
    return None


def count_view(stats: dict, reason: str | None, checks: list[str], measures: dict | None) -> None:
    stats["reasons"][reason or "readable"] += 1
    for c in checks:
        stats["checks"][c] += 1
    if len(checks) == 1:
        stats["only_check"][checks[0]] += 1
    if measures:
        for name, value in measures.items():
            dist = stats["distribution"][name]
            key = _bucket(name, value)
            dist[key] = dist.get(key, 0) + 1


def piece_text(article_id: str, seg: Segment, items: dict) -> tuple[str | None, str | None]:
    """The piece's own text, cut from its scrubbed body: (text, None), or
    (None, the check that fails). items: article id -> (spellings of its
    title, scrubbed body, withheld?) for the pieces of one edition.

    The text starts at the piece's heading (what comes before it is the
    previous piece's tail or a label). Pieces that share their pages are
    cut at each other's heading lines, which must all be found. A piece
    whose tail runs on to the next page (the next page does not open with
    the next piece's heading) is not cut at all: what is at the top of that
    page may as well be a "continued from" part of any other piece."""
    titles, body, _ = items[article_id]
    if seg.overlap:
        return None, "shared_pages"
    if seg.group:
        heads = {}
        for mid in seg.group:
            found = heading_of(items[mid][0], body, lines_only=True) if mid in items else None
            if not found:
                return None, "shared_pages"
            heads[mid] = found[0]
        if len(set(heads.values())) != len(heads):
            return None, "shared_pages"
        later = [h for h in heads.values() if h > heads[article_id]]
        if later:
            return body[heads[article_id]:min(later)], None  # the next piece on the page follows
        text = body[heads[article_id]:]
    else:
        found = heading_of(titles, body)
        if not found:
            return None, "no_heading"
        text = body[found[0]:]
    if seg.spills:
        return None, "runs_on"
    return text, None


def ends_closed(paras: list[str]) -> bool:
    """The shown text ends the way a piece ends: a sentence end, a closing
    bracket or quote, a closing word, a short sign-off ("- సంపాదకులు"), or
    verse or a list (lines kept as printed). Otherwise it stops
    mid-sentence: the rest is elsewhere."""
    if not paras:
        return False
    last = paras[-1].split("\n")
    return bool(_CLOSED_END_RE.search(last[-1]) or _SIGN_OFF_END_RE.match(last[-1])) or keep_lines(last)


# A line that heads or closes a puzzle's answers ("జవాబులు 13 పేజిలో",
# "17వ పేజీ లోని ... జవాబులు"): answers are printed on another piece's page.
ANSWERS_LINE_MAX = 80
ANSWERS_LINE_RE = re.compile(
    r"^\W{0,3}జవాబు|జవాబు(?:లు)?\W{0,3}$"  # a line that opens or closes with "answers"
    r"|(?:పేజ|పుట)\S*.{0,30}జవాబు|జవాబు\S*\s*:?\s*\d{1,3}\s*(?:వ\s*)?(?:పేజ|పుట)"  # "answers on page 13"
)
ANSWERS_TITLE_RE = re.compile(r"క్విజ్|quiz|జవాబు|ప్రశ్న|పజిల్|puzzle|నుడికట్టు|పదబంధ|చెప్పుకోండి|పోటీ|ఆట", re.IGNORECASE)


# The magazine's own notices (subscriptions, how to pay), printed in a gap
# of whatever page has room ("చందాదారులకు సూచన", "Annual subscription").
NOTICE_RE = re.compile(r"subscription|చందా|మనీ\s*ఆర్డర్|money\s*order|\bD\.\s*D\.", re.IGNORECASE)


def continued_into(arts: list, segs: dict[str, Segment], words: set[str], running: set[str]) -> set[str]:
    """Pieces of ONE edition (arts as for segments()) that may hold the rest
    of the piece before them: that piece's source text stops mid-sentence
    (ends_closed), so its tail is printed further on, most likely on the
    next page, under or beside the next piece."""
    out: set[str] = set()
    for a in arts:
        if a[0] in SPECIAL_ARTICLE_IDS or not a[4].strip():
            continue
        paras, _ = paragraphs(a[4], a[1], words, running)
        if paras and not ends_closed(paras):
            out.update(segs[a[0]].next_group)
    return out


def article_view(article_id: str, kind: str | None, status: str | None, flags: set[str], body: str,
                 text: str | None, cut_check: str | None, title: str | None, source_text: str, words: set[str],
                 stats: dict, running: set[str] = frozenset(),
                 continued: bool = False) -> tuple[str | None, list[str], list[str], str]:
    """(reason or None when the text is shown, the checks that hold,
    paragraphs, the text the privacy checks read).

    body and title are the scrubbed ones, text the piece's own text cut from
    the body (piece_text; None with cut_check, the check that failed),
    source_text the source body, for how much the scrub took out.
    Paragraphs are returned only when the text is shown."""
    checks: list[str] = []
    if article_id in FRONT_MATTER_IDS:
        checks.append("front_matter")
    elif article_id in SPECIAL_ARTICLE_IDS:
        checks.append("not_a_piece")
    if kind:
        checks.append("withheld_piece")
    has_source = bool(source_text.strip())
    kept = len(body.strip()) / max(1, len(source_text.strip()))
    blanks = max(0, body.count(BLANK) - source_text.count(BLANK))
    if has_source and kept < READ_MIN_KEPT and not checks:
        checks.append("scrub_dropped")
    if blanks > READ_MAX_BLANKS:
        checks.append("scrub_blanked")
    if article_id in FRONT_MATTER_IDS or kind:
        count_view(stats, view_reason(checks), checks, None)
        return view_reason(checks), checks, [], ""
    if status is None:
        checks.append("no_quality_report")
    elif status == "missing":
        checks.append("edition_not_in_report")
    elif status != "indexed-good":
        checks.append("edition_degraded")
    if flags & DOUBT_FLAGS:
        checks.append("needs_review")
    if cut_check:
        checks.append(cut_check)
    if continued:
        checks.append("continued_inside")
    paras, check_text = paragraphs(body if text is None else text, title, words, running)
    shown = "\n".join(paras)
    n_garbles = garbles(shown)
    letters = telugu_letters(shown)
    rate = n_garbles * 1000 / letters if letters else 0.0
    if n_garbles > READ_MAX_GARBLES or rate > READ_MAX_GARBLE_RATE:
        checks.append("garbled")
    if len(shown) < READ_MIN_CHARS:
        checks.append("short")
    elif not cut_check and not ends_closed(paras):
        checks.append("ends_open")
    if not ANSWERS_TITLE_RE.search(title or "") and any(
            len(line) <= ANSWERS_LINE_MAX and ANSWERS_LINE_RE.search(line) for p in paras for line in p.split("\n")):
        checks.append("other_answers")
    if any(NOTICE_RE.search(p) for p in paras):
        checks.append("magazine_notice")
    reason = view_reason(checks)
    measures = None
    if has_source and article_id not in SPECIAL_ARTICLE_IDS:
        measures = {"garbles": n_garbles, "garbles_per_1000_letters": rate, "kept_share": kept,
                    "blanks_added": blanks, "chars_shown": len(shown)}
    count_view(stats, reason, checks, measures)
    return reason, checks, ([] if reason else paras), ("" if reason else check_text)


# ---------------------------------------------------------------- writer


@dataclass
class SqlWriter:
    max_bytes: int
    statements: list[str] = field(default_factory=list)

    def insert_rows(self, table: str, columns: list[str], rows: list[list]):
        prefix = f"INSERT INTO {table} ({', '.join(columns)}) VALUES\n"
        batch: list[str] = []
        size = len(prefix.encode())
        for row in rows:
            values = "(" + ", ".join(sql_literal(v) for v in row) + ")"
            vsize = len(values.encode()) + 2
            if batch and size + vsize > self.max_bytes:
                self.statements.append(prefix + ",\n".join(batch) + ";")
                batch, size = [], len(prefix.encode())
            if size + vsize > self.max_bytes:
                raise ValueError(f"row too large for one statement in {table}; use insert_long")
            batch.append(values)
            size += vsize
        if batch:
            self.statements.append(prefix + ",\n".join(batch) + ";")

    def insert_long(self, table: str, columns: list[str], row: list, long_col: str, key_col: str):
        """Inserts a row whose long_col is too big, then appends the rest in chunks."""
        idx = columns.index(long_col)
        text = row[idx]
        budget = self.max_bytes - 200
        chunks = _chunks(text, budget // 2)  # '' escaping can double the size
        first = list(row)
        first[idx] = chunks[0]
        values = "(" + ", ".join(sql_literal(v) for v in first) + ")"
        self.statements.append(f"INSERT INTO {table} ({', '.join(columns)}) VALUES\n{values};")
        key = row[columns.index(key_col)]
        for chunk in chunks[1:]:
            self.statements.append(
                f"UPDATE {table} SET {long_col} = {long_col} || {sql_literal(chunk)} "
                f"WHERE {key_col} = {sql_literal(key)};"
            )

    def text(self) -> str:
        return "\n".join(self.statements) + "\n"


def _chunks(text: str, max_bytes: int) -> list[str]:
    out, cur, size = [], [], 0
    for ch in text:
        n = len(ch.encode())
        if size + n > max_bytes and cur:
            out.append("".join(cur))
            cur, size = [], 0
        cur.append(ch)
        size += n
    out.append("".join(cur))
    return out


# ---------------------------------------------------------------- export


def fts_rowids(conn: sqlite3.Connection, table: str, cols: str) -> dict:
    """Source FTS rowid per row, so ties in rank keep the Python order."""
    try:
        return {tuple(r[1:]): r[0] for r in conn.execute(f"SELECT rowid, {cols} FROM {table}")}
    except sqlite3.OperationalError:
        return {}


def public_article_ids(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """(edition id, source article id) -> the public article id of the export
    and of /api/article/:id: "<edition id>-aNN", NN counting the edition's
    articles from 01 (two digits at least: "a07", "a100") in the order of the
    source's articles_body_fts rowid (the indexer's insert order; an article
    missing there comes last), then articles.rowid.

    The ONE rule for these ids. The search repo's catalogue copies it
    (catalogue/build_catalogue.py, export_article_ids, the "aid" of each
    entry) and its tests check the two agree on the real index;
    privacy_sweep.py keeps its own copy on purpose (it shares no code with
    the exporter). The ids are positional: re-indexing an edition (the
    indexer deletes and re-inserts its articles) can renumber it, so links
    to /article/<id> hold for one data_version."""
    order = fts_rowids(conn, "articles_body_fts", "edition_id, article_id")
    rows = sorted(conn.execute("SELECT rowid, edition_id, id FROM articles"),
                  key=lambda r: (r[1], order.get((r[1], r[2]), 10**12), r[0]))
    out: dict[tuple[str, str], str] = {}
    count: dict[str, int] = {}
    for _, edition_id, article_id in rows:
        count[edition_id] = count.get(edition_id, 0) + 1
        out[(edition_id, article_id)] = f"{edition_id}-a{count[edition_id]:02d}"
    return out


def load_issues(path: Path | None) -> dict[str, dict]:
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["id"]: item for item in data}


_REF_LETTERS = str.maketrans("0123456789abcdef", "bcdfghjklmnpqrst")


def article_ref(edition_id: str, article_id: str) -> str:
    """The catalogue's opaque article reference (build_catalogue.article_ref):
    sha1("<edition id>/<article id>"), first 10 hex digits as letters."""
    return hashlib.sha1(f"{edition_id}/{article_id}".encode("utf-8")).hexdigest()[:10].translate(_REF_LETTERS)


# Neutral marker for a bylined piece whose author is not named (decision D);
# the same word the catalogue uses for its "individual contributions".
INDIVIDUAL = "individual"


@dataclass
class Allowlist:
    """Serial authors who may be named (decision D), from --authors-allowlist.

    names: every accepted spelling (display name and aliases).
    display: spelling -> the name to show.
    refs: catalogue article ref -> display names credited there.
    individual_refs: catalogue refs of unnamed individual contributions.
    """

    source: str = "none"
    names: set = field(default_factory=set)
    display: dict = field(default_factory=dict)
    refs: dict = field(default_factory=dict)
    individual_refs: set = field(default_factory=set)
    skipped: int = 0

    def __bool__(self) -> bool:
        return bool(self.names)


def _alias_names(aliases) -> list[str]:
    out = []
    for alias in aliases if isinstance(aliases, list) else [aliases]:
        if isinstance(alias, str):
            out.append(alias)
        elif isinstance(alias, dict) and isinstance(alias.get("name"), str):
            out.append(alias["name"])
    return out


def load_allowlist(path: Path | None) -> Allowlist:
    """A plain list (one name per line, # comments), or the catalogue's
    catalogue.json (ssbm-extraction-index-search/catalogue/out), whose
    "authors" are the serial authors it names.

    From the catalogue only documented fields are read: authors[].name,
    .aliases (strings or {"name": ...}), .entries[].ref, and, from schema 3,
    contributions[].entries[].ref (unnamed individual contributions). An
    author marked as not named ("author": null, a "contribution" marker, a
    "visibility" other than public, or "serial": false) is skipped, so a
    newer schema can only make the list shorter.
    """
    allow = Allowlist()
    if not path:
        return allow
    text = path.read_text(encoding="utf-8")
    if not text.lstrip().startswith("{"):
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                allow.names.add(clean_name(line))
                allow.display[clean_name(line)] = clean_name(line)
        allow.source = f"list:{len(allow.names)}"
        return allow
    data = json.loads(text)
    authors = data.get("authors") if isinstance(data, dict) else None
    if not isinstance(authors, list):
        raise SystemExit(f"--authors-allowlist {path}: no 'authors' list (expected the catalogue's catalogue.json)")
    named = 0
    for author in authors:
        if not isinstance(author, dict) or not isinstance(author.get("name"), str) or not clean_name(author["name"]):
            allow.skipped += 1
            continue
        if (
            ("author" in author and author["author"] is None)
            or author.get("contribution")
            or author.get("visibility") not in (None, "public")
            or author.get("serial") is False
        ):
            allow.skipped += 1
            continue
        display = clean_name(author["name"])
        named += 1
        for name in [author["name"], *_alias_names(author.get("aliases", []))]:
            if clean_name(name):
                allow.names.add(clean_name(name))
                allow.display.setdefault(clean_name(name), display)
        for entry in author.get("entries", []) if isinstance(author.get("entries"), list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("ref"), str):
                allow.refs.setdefault(entry["ref"], set()).add(display)
    for group in data.get("contributions", []) if isinstance(data.get("contributions"), list) else []:
        for entry in group.get("entries", []) if isinstance(group, dict) and isinstance(group.get("entries"), list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("ref"), str):
                allow.individual_refs.add(entry["ref"])
    allow.source = f"catalogue:{named}"
    return allow


def marker_lines(body: str) -> list[str]:
    """Lines of children's bylines: a school grade, a student or group
    marker, a child's title or an age, and the short line next to one that
    byline_lines drops with it ("<name>,")."""
    return [
        body[start:end]
        for start, end, reason in byline_lines(body, set())
        if reason in CHILD_ANCHORS or reason == "neighbour"
    ]


def prepare_names(
    conn: sqlite3.Connection,
    rows: list,
    all_names: set[str],
    allowlist: Approved,
    word_editions: dict[str, set] | None = None,
    open_titles: set = frozenset(),
) -> list[NamePattern]:
    """Name patterns, with how often each occurs and whether it is blanked.

    rows: (rowid, edition_id, id, title, series, start, end, body) of the
    exported articles. Names that are really common words, common phrases
    or recurring section titles are not blanked (see COMMON_WORD_ARTICLES),
    nor is a "name" that is the whole title of a piece whose title is shown
    (open_titles: word tuples of those titles; the author tagger takes some
    titles for names).
    word_editions, if given, is filled with the editions each word occurs in.
    """
    patterns = build_name_patterns(all_names, allowlist)
    blanker = NameBlanker(patterns)
    word_articles: dict[str, int] = {}
    for _, edition_id, _, title, series, _, _, body in rows:
        text = "\n".join((clean_text(title), clean_text(series), clean_text(body)))
        for word in set(WORD_RE.findall(text)):
            word_articles[word] = word_articles.get(word, 0) + 1
            if word_editions is not None:
                word_editions.setdefault(word, set()).add(edition_id)
        seen = set()
        for _, _, p in blanker.spans(text, active_only=False):
            p.occurrences += 1
            p.editions.add(edition_id)
            seen.add(p.index)
        for i in seen:
            patterns[i].articles += 1
        for line in marker_lines(clean_text(body)):
            for _, _, p in blanker.spans(line, active_only=False):
                p.on_marker_line = True
    title_editions: dict[tuple, set] = {}

    def add_title(edition_id: str, text: str | None) -> None:
        words = WORD_RE.findall(clean_text(text))[:12]
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                title_editions.setdefault(tuple(words[i:j]), set()).add(edition_id)

    for _, edition_id, _, title, series, _, _, _ in rows:
        add_title(edition_id, title)
        add_title(edition_id, series)
    for edition_id, text in conn.execute(
        "SELECT edition_id, text FROM catalog_entries WHERE kind IN ('heading', 'series')"
    ):
        add_title(edition_id, text)
    for p in patterns:
        if p.single and p.articles > COMMON_WORD_ARTICLES:
            p.blank, p.reason = False, "common_word_name"
        elif len(title_editions.get(p.words, ())) >= TITLE_PHRASE_EDITIONS or p.words in open_titles:
            p.blank, p.reason = False, "title_phrase_name"
        elif (
            not p.single
            and len(p.editions) > FREQUENT_EDITIONS
            and all(
                word_articles.get(w, 0) > max(COMMON_PHRASE_WORD_ARTICLES, COMMON_PHRASE_FACTOR * p.articles)
                for w in p.words
                if code_points(w) >= 3 and not is_stop(w)
            )
        ):
            p.blank, p.reason = False, "common_phrase_name"
    return patterns


class YearIds:
    """year * ID_STRIDE + n, n counting from 1 within each year."""

    def __init__(self):
        self.next: dict[int, int] = {}

    def take(self, year: int) -> int:
        n = self.next.get(year, 0) + 1
        if n >= ID_STRIDE:
            raise SystemExit(f"more than {ID_STRIDE - 1} rows in {year}; raise ID_STRIDE here and in search.ts")
        self.next[year] = n
        return year * ID_STRIDE + n


def export(args) -> dict:
    src = Path(args.source).resolve()
    conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    normalize = load_normalizer(Path(args.search_repo)) if args.search_repo else None
    issues = load_issues(None if args.no_issues_json else Path(args.issues_json))
    # Named authors and series: the catalogue's catalogue.json (names shown:
    # every adult it names; credits follow its article refs).
    if args.catalogue_json:
        series_path = Path(args.catalogue_json)
    else:
        series_path = Path(args.search_repo) / "catalogue" / "out" / "catalogue.json" if args.search_repo else None
    allowlist = load_allowlist(series_path if series_path and series_path.is_file() else None)
    approved = Approved(allowlist.names, allowlist.display)
    config = (Path(args.catalogue_config) if args.catalogue_config
              else Path(args.search_repo) / "catalogue" / "series.json" if args.search_repo else None)
    protection = load_protection(config) if config else default_protection()
    scrub = not args.keep_bylines
    # Adults named in running text: the catalogue's switch, unless overridden.
    setting = running_text_setting(config)
    if args.running_text_adults:
        adults, adults_from = args.running_text_adults, "command line"
    elif setting:
        adults, adults_from = RUNNING_TEXT_NAMES[setting], "series.json"
    else:
        adults, adults_from = "keep", "default"
    args.running_text_adults = adults

    stats: dict = {"warnings": []}
    warn = stats["warnings"].append

    # Uncleared adults (the search repo's git-ignored catalogue/authors.local.json).
    if args.local_authors:
        local_path = Path(args.local_authors)
        if not local_path.is_file():
            raise SystemExit(f"--local-authors {local_path}: no such file")
    else:
        local_path = Path(args.search_repo) / LOCAL_AUTHORS if args.search_repo else None
    local_loaded = bool(local_path and local_path.is_file())
    local_entries = load_local_entries(local_path) if scrub and local_loaded else []
    local_names = [name for names, _ in local_entries for name in names]
    if scrub and not local_loaded:
        warn(f"no {LOCAL_AUTHORS}: the people it hides are not blanked; load-d1.mjs refuses a remote load")
    # The catalogue's review list (git-ignored): names that mark a byline.
    if args.review_csv:
        review_path = Path(args.review_csv)
        if not review_path.is_file():
            raise SystemExit(f"--review-csv {review_path}: no such file")
    else:
        review_path = Path(args.search_repo) / REVIEW_CSV if args.search_repo else None
    review_loaded = bool(review_path and review_path.is_file())
    if scrub and not review_loaded:
        warn(f"no {REVIEW_CSV}: bylines of contributors the catalogue does not name are found by shape only")

    # Editions
    editions = {}
    dropped_editions = 0
    for eid, title, pdf_path, year, month in conn.execute(
        "SELECT id, title, pdf_path, publish_year, publish_month FROM editions "
        "ORDER BY publish_year, publish_month, id"
    ):
        site = issues.get(eid)
        if issues and not site:
            dropped_editions += 1
            continue
        slug = None
        if site:
            slug = site.get("slug")
            year = year or site.get("year")
            month = month if month is not None else site.get("month")
        if not slug and pdf_path:
            slug = re.split(r"[\\/]", pdf_path)[-1].removesuffix(".pdf")
        if not slug or not SLUG_RE.match(slug):
            m = EDITION_ID_RE.match(eid)
            slug = m.group(2) if m else None
        if not year or not slug or not SLUG_RE.match(slug):
            dropped_editions += 1
            warn(f"edition {eid}: no usable year/slug; skipped")
            continue
        editions[eid] = [eid, int(year), month, slug, clean_text(title) or eid]
    if dropped_editions:
        warn(f"{dropped_editions} edition(s) not in the site catalogue or without year/slug were skipped")
    if issues:
        missing = sorted(set(issues) - set(editions))
        stats["site_editions_without_search_data"] = len(missing)

    # Detected author names: per article (line rule) and overall (blanking).
    names_by_article: dict[tuple[str, str], set[str]] = {}
    all_names: set[str] = set()
    for edition_id, article_id, authors_json in conn.execute(
        "SELECT edition_id, id, authors_json FROM articles"
    ):
        try:
            authors = json.loads(authors_json or "[]")
        except json.JSONDecodeError:
            authors = []
        for name in authors:
            if isinstance(name, str) and clean_name(name):
                names_by_article.setdefault((edition_id, article_id), set()).add(clean_name(name))
                all_names.add(clean_name(name))
    for edition_id, article_id, text in conn.execute(
        "SELECT edition_id, article_id, text FROM catalog_entries WHERE kind = 'author'"
    ):
        if clean_name(text or ""):
            all_names.add(clean_name(text))
            if article_id:
                names_by_article.setdefault((edition_id, article_id), set()).add(clean_name(text))

    # Page blocks for the page map.
    blocks_by_page: dict[tuple[str, int], list[str]] = {}
    for edition_id, page_number, blocks_json in conn.execute(
        "SELECT edition_id, page_number, blocks_json FROM pages"
    ):
        if edition_id not in editions:
            continue
        try:
            blocks = json.loads(blocks_json or "[]")
        except json.JSONDecodeError:
            blocks = []
        blocks_by_page[(edition_id, page_number)] = [
            b.get("text") or "" for b in blocks if isinstance(b, dict)
        ][:12]

    # Articles, in the source FTS order (chronological), with year-major ids.
    order = fts_rowids(conn, "articles_body_fts", "edition_id, article_id")
    rows = [
        r
        for r in conn.execute(
            "SELECT rowid, edition_id, id, title, series, start_page, end_page, body FROM articles"
        )
        if r[1] in editions
    ]
    rows.sort(key=lambda r: (editions[r[1]][1], order.get((r[1], r[2]), 10**12), r[0]))

    # Article view (README, "Article view"): the indexer's review flags, the
    # quality report's edition status, how cleanly each piece was cut out of
    # its pages, and the catalogue's series.
    columns = {r[1] for r in conn.execute("PRAGMA table_info(articles)")}
    review_flags: dict[tuple[str, str], set[str]] = {}
    if "review_flags_json" in columns:
        for edition_id, article_id, flags_json in conn.execute(
            "SELECT edition_id, id, review_flags_json FROM articles"
        ):
            try:
                flags = json.loads(flags_json or "[]")
            except json.JSONDecodeError:
                flags = ["unreadable_flags"]
            review_flags[(edition_id, article_id)] = {f for f in flags if isinstance(f, str)}
    if args.quality_report:
        quality_path = Path(args.quality_report)
        if not quality_path.is_file():
            raise SystemExit(f"--quality-report {quality_path}: no such file")
    else:
        quality_path = Path(args.search_repo) / QUALITY_REPORT if args.search_repo else None
    quality = load_quality(quality_path)
    if quality is None:
        warn(f"no {QUALITY_REPORT}: no article is shown as text (article view)")
    series_refs = load_series_refs(series_path)
    by_edition: dict[str, list] = {}
    for _, edition_id, article_id, title, _, start, end, body in rows:
        by_edition.setdefault(edition_id, []).append(
            (article_id, clean_text(title), start, end, clean_text(body)))
    segs = {edition_id: segments(arts) for edition_id, arts in by_edition.items()}
    running = {edition_id: running_lines(a[4] for a in arts) for edition_id, arts in by_edition.items()}
    continued: set[tuple[str, str]] = set()  # filled once the words are known (continued_into)

    # Children's pieces (piece_kind; nothing is withheld whole), how many
    # articles each word is in, and children's names to blank wherever they
    # occur, from the source text before any scrubbing; front matter
    # included, as its contents list names children.
    withheld: dict[tuple[str, str], str] = {}  # (edition, article) -> piece_kind
    word_articles: dict[str, int] = {}
    texts = []
    for _, edition_id, article_id, title, series, _, _, body in rows:
        text = clean_text(body)
        kind = None
        if scrub and article_id not in FRONT_MATTER_IDS:
            lines, ends = paragraph_ends(text)
            kind = piece_kind(clean_text(title), clean_text(series) or None, lines, protection, ends,
                              names_by_article.get((edition_id, article_id), set()))
            if kind:
                withheld[(edition_id, article_id)] = kind
        for word in set(WORD_RE.findall(text)):
            word_articles[word] = word_articles.get(word, 0) + 1
        texts.append((text, kind))

    words_whole = midline_words(text for text, _ in texts)
    for edition_id, arts in by_edition.items():
        continued.update((edition_id, article_id) for article_id in continued_into(
            arts, segs[edition_id], words_whole, running[edition_id]))
    word_editions: dict[str, set] = {}
    # Names shown: no detected author name is blanked as such (the blanker
    # stays for the checks, empty).
    patterns: list[NamePattern] = []
    blanker = NameBlanker(patterns)

    child_parts: list[str] = []
    child_words: set[str] = set()
    article_child_words: dict[tuple[str, str], set[str]] = {}
    places = Places()
    byline_words: set[str] = set()
    review_names: set[tuple[str, ...]] = set()
    if scrub:
        serial_words = {w for name in approved.names for w in WORD_RE.findall(name)}
        review_names = load_review_names(review_path, serial_words) if review_loaded else set()
        title_keys = {section_key(r[3]) for r in rows
                      if withheld.get((r[1], r[2])) not in ("children", "competition")} - {""}
        for (_, edition_id, article_id, *_rest), (text, kind) in zip(rows, texts):
            parts = child_name_parts(text, kind, protection, approved, word_articles, title_keys)
            child_parts += parts
            # In the piece itself a child's name goes even when it is a commoner word.
            own = {w for part in parts for w in WORD_RE.findall(part)
                   if code_points(w) >= 3 and not is_stop(w) and w not in serial_words
                   and word_articles.get(w, 0) <= ARTICLE_CHILD_WORD_ARTICLES and not w[0].islower()
                   and w.capitalize() not in LATIN_NOT_NAMES}
            if own:
                article_child_words[(edition_id, article_id)] = own
        child_words = child_name_words(child_parts, word_articles, serial_words)
        places = collect_places(
            [(text, names_by_article.get((r[1], r[2]), set())) for r, (text, _) in zip(rows, texts)], word_articles)
        # Words of children's names and of the people authors.local.json hides.
        byline_words = child_words | {
            w for part in child_parts for w in _significant_words(part) if word_articles.get(w, 0) <= COMMON_WORD_DF
        } | {w for name in local_names for w in _significant_words(name)}
    child_blanker = WordBlanker(child_words)
    sequence_blanker = SequenceBlanker(sequence_patterns(set(child_parts), approved, word_articles), approved.spans_in)
    local_blanker = LocalBlanker(local_entries, word_articles, approved.spans_in)

    def scrub_inline(text: str, piece: str | None = None):
        """Inline children's names, rare child-context words, children's name
        sequences and the names authors.local.json hides; piece: piece_kind.
        (text, count, offset map)."""
        maps = []
        count = 0
        own_blanks = [m.start() for m in re.finditer(BLANK, text)]
        for _ in range(6):
            edits = inline_edits(text, approved, word_articles, adults=args.running_text_adults, piece=piece)
            if not edits:
                break
            text, n, remap = inline_blank(text, edits)
            maps.append(remap)
            count += n
        # Blanking one name can free a word boundary for another ("<name>…").
        for _ in range(3):
            changed = 0
            for counter, word_blanker in (("child_words_blanked", child_blanker),
                                          ("child_sequences_blanked", sequence_blanker),
                                          ("local_names_blanked", local_blanker)):
                text, n, remap = word_blanker.blank_with_map(text)
                maps.append(remap)
                privacy[counter] += n
                changed += n
            count += changed
            if not changed:
                break

        def remap_all(offset: int) -> int:
            for m in maps:
                offset = m(offset)
            return offset

        if count:
            text, remap = tidy_blanks(text, {remap_all(i) for i in own_blanks})
            maps.append(remap)
        return text, count, remap_all

    def scrub_text(text: str | None) -> tuple[str | None, int, int]:
        """A title, series or catalogue text: (text, detected names blanked, others blanked)."""
        if not text:
            return text, 0, 0
        new, n1 = blanker.blank(text)
        new, n2, _ = scrub_inline(new)
        return new, n1, n2

    def name_editions(name: str) -> int:
        """At most how many editions a name occurs in (editions holding all its words)."""
        words = [w for w in WORD_RE.findall(name) if code_points(w) >= 2]
        found = None
        for w in words:
            found = set(word_editions.get(w, ())) if found is None else found & word_editions.get(w, set())
        return len(found or ())

    ids = YearIds()
    public_ids = public_article_ids(conn)
    row_ids: dict[tuple[str, str], int] = {}
    article_rows = []
    views: dict[str, list] = {}  # public id -> article_view row (paragraphs as a list until written)
    view_inputs: list[tuple] = []
    view_check_text: dict[str, str] = {}  # public id -> the shown text with its line breaks, for the checks
    view_stats = new_view_stats()
    review: list[dict] = []
    review_pages: list[dict] = []  # for review.html (local only)
    privacy = {
        "lines_dropped": {reason: 0 for reason in DROP_REASONS},
        "child_rule_pieces": {kind: 0 for kind in PIECE_KINDS},
        "articles_changed": 0,
        "names_blanked": 0,
        "titles_changed": 0,
        "catalog_entries_dropped": 0,
        "catalog_entries_changed": 0,
        "contact_details": {**{kind: 0 for kind in CONTACT_KINDS}, "lines": 0},
        "names_blanked_inline": 0,
        "titles_withheld": 0,
        "child_words": len(child_words),
        "child_words_blanked": 0,
        "child_sequences": len(sequence_blanker.patterns),
        "child_sequences_blanked": 0,
        "local_names_blanked": 0,
        "heavy_drops": 0,
        "running_text_adults": args.running_text_adults,
        "running_text_policy": {"adults": args.running_text_adults, "from": adults_from,
                                "series_json": setting},
    }
    own_residual: dict[str, tuple] = {}  # public id -> (the piece's own child-word blanker, its body)
    # Withheld titles of withheld pieces, for their catalogue headings.
    public_titles: dict[tuple[str, str], str | None] = {}
    credits = {"serial": 0, INDIVIDUAL: 0, "none": 0}
    refs_seen: set[str] = set()
    pages_total = pages_located = 0
    for (_, edition_id, article_id, title, series, start, end, body), (_, kind) in zip(rows, texts):
        year = editions[edition_id][1]
        body = clean_text(body)
        source_text = body
        page_blocks = []
        if start and end and end >= start:
            for page in range(int(start), int(end) + 1):
                page_blocks.append((page, blocks_by_page.get((edition_id, page), [])))
        starts = page_starts_for(body, page_blocks, normalize)
        pages_total += len(page_blocks)
        pages_located += len(starts)
        if start:
            # The body opens on the article's first page.
            if starts and starts[0][0] == int(start):
                starts[0][1] = 0
            else:
                starts.insert(0, [int(start), 0])
        if kind:
            # A children's, competition, child's or parent's piece: searchable,
            # with the child rules for its kind (nothing is withheld whole).
            privacy["child_rule_pieces"][kind] += 1
        contact, found = contact_edits(body)
        if contact:
            body, remap = apply_edits(body, contact)
            starts = [[p, remap(o)] for p, o in starts]
        for k, n in found.items():
            privacy["contact_details"][k] += n
        title, cut_title = without_contacts(clean_text(title))
        series, cut_series = without_contacts(clean_text(series) or None)
        series = series or None
        for k in cut_title + cut_series:
            privacy["contact_details"][k] += 1
        ref = ids.take(year)
        public_id = article_id if args.keep_source_ids else public_ids[(edition_id, article_id)]
        detected = names_by_article.get((edition_id, article_id), set())
        # Names shown: the authors the catalogue names (every adult it can
        # tell apart, catalogue.json) are credited by name; a byline the
        # catalogue does not name (a child, someone hidden) is only marked as
        # an individual contribution.
        cref = article_ref(edition_id, article_id)
        refs_seen.add(cref)
        if allowlist.refs:
            serial = sorted(allowlist.refs.get(cref, ()))
        else:
            serial = sorted({approved.display_for(n) for n in detected if n in approved})
        drops = []
        if scrub:
            changed = False
            drops = child_drops(body, kind, protection)
            if drops:
                edits, counts = combine_drops(drops)
                for reason, n in counts.items():
                    privacy["lines_dropped"][reason] += n
                before = body
                body, remap = apply_edits(body, [(s, e, "") for s, e in edits])
                starts = [[p, remap(o)] for p, o in starts]
                changed = True
                kept_share = len(body.strip()) / max(1, len(before.strip()))
                if len(before.strip()) >= HEAVY_DROP_MIN_CHARS and kept_share < HEAVY_DROP_SHARE:
                    privacy["heavy_drops"] += 1
                    review.append({"edition": edition_id, "article": public_id,
                                   "page": int(start) if start else None, "reason": "heavy_drop",
                                   "kept_percent": int(kept_share * 100)})
                    review_pages.append({"article": public_id, "edition": edition_id, "title": None,
                                         "page": int(start) if start else None, "lines": marked_lines(before, edits)})
            body, inline_n, remap = scrub_inline(body, kind)
            if inline_n:
                privacy["names_blanked_inline"] += inline_n
                starts = [[p, remap(o)] for p, o in starts]
                changed = True
            own_blanker = WordBlanker(article_child_words.get((edition_id, article_id), set()))
            body, own_n, remap = own_blanker.blank_with_map(body)
            if own_n:
                privacy["child_words_blanked"] += own_n
                starts = [[p, remap(o)] for p, o in starts]
                changed = True
            own_residual[public_id] = (own_blanker, body)
            for _ in range(3):
                # Lines left with only blanks and initials go, and a line the
                # blanks made into a child's byline; that can bring other
                # lines together, so the inline rules look again.
                residue = residue_edits(body) + [
                    (s, e, "") for s, e, reason in child_drops(body, None, protection)
                    if reason in CHILD_ANCHORS + ("student",)]
                if not residue:
                    break
                body, remap = apply_edits(body, [(s, e, "") for s, e in merge_spans([(s, e) for s, e, _ in residue])])
                starts = [[p, remap(o)] for p, o in starts]
                privacy["lines_dropped"]["residue"] += len(residue)
                for blank_more in (lambda t: scrub_inline(t, kind), own_blanker.blank_with_map):
                    body, n, remap = blank_more(body)
                    if n:
                        privacy["names_blanked_inline"] += n
                        starts = [[p, remap(o)] for p, o in starts]
            privacy["articles_changed"] += changed
            # A children's piece shows its section's name, as its own title
            # may name the child ("నా బొమ్మ-<name>, <town>").
            new_title = withheld_title("protected", title, series, protection) if kind == "children" else title
            if kind == "children" and new_title == WITHHELD_TITLES["protected"]:
                new_title = WITHHELD_TITLES["children"]
            withheld_t = new_title != title
            source_title = title
            new_title, n1, n3 = scrub_text(new_title)
            if child_byline_line(new_title):
                new_title, n1 = WITHHELD_TITLES["child"], n1 + 1
            if kind == "children" and BLANK in new_title:
                new_title = WITHHELD_TITLES["children"]
            elif not has_content(new_title):
                # Nothing of the title is left (a name, or words the rules
                # took for one): listed, so a person can restore a title.
                review.append({"edition": edition_id, "article": public_id,
                               "page": int(start) if start else None, "reason": "blank_title"})
                review_pages.append({"article": public_id, "edition": edition_id, "title": new_title,
                                     "page": int(start) if start else None,
                                     "lines": [[clean_text(source_title or ""), True]]})
            new_series, n2, n4 = scrub_text(series)
            if n1 or n2 or n3 or n4 or withheld_t:
                privacy["titles_changed"] += 1
                privacy["titles_withheld"] += withheld_t
                privacy["names_blanked"] += n1 + n2
                privacy["names_blanked_inline"] += n3 + n4
            title, series = new_title, new_series
            public_titles[(edition_id, article_id)] = title if withheld_t else None
            if review_pages and review_pages[-1]["article"] == public_id:
                review_pages[-1]["title"] = title
        if serial:
            credit, credit_names = "serial", json.dumps(serial, ensure_ascii=False)
        elif detected or drops or cref in allowlist.individual_refs:
            credit, credit_names = INDIVIDUAL, None
        else:
            credit, credit_names = None, None
        credits[credit or "none"] += 1
        row_ids[(edition_id, article_id)] = ref
        # Article view (decided after this loop, when every scrubbed body is known).
        view_title = None if not has_content(title or "") else title
        ser = series_refs.get(cref)
        if ser and scrub:
            name, n1, n2 = scrub_text(ser[1])
            ser = ser if not (n1 or n2) and has_content(name or "") else None
        views[public_id] = [
            public_id, edition_id, int(start) if start else 1, int(end) if end else None, view_title,
            ser[0] if ser else None, ser[1] if ser else None, ser[2] if ser else None,
            credit, credit_names, 0, None, [],
        ]
        view_inputs.append((public_id, edition_id, article_id, kind, body, source_text, view_title,
                            (clean_text(source_title if scrub else title), view_title or "")))
        article_rows.append(
            [
                ref,
                edition_id,
                public_id,
                title,
                series,
                start,
                end,
                json.dumps(starts, separators=(",", ":")) if starts else None,
                body,
                credit,
                credit_names,
                0,
            ]
        )
    # Article view: each piece's own text, cut from the scrubbed bodies of its
    # edition (piece_text), and whether it is shown (article_view).
    items: dict[str, dict] = {}
    for public_id, edition_id, article_id, kind, body, _, view_title, titles in view_inputs:
        items.setdefault(edition_id, {})[article_id] = (titles, body, article_id in FRONT_MATTER_IDS)
    art_index = {row[2]: row for row in article_rows}
    for public_id, edition_id, article_id, kind, body, source_text, view_title, _ in view_inputs:
        text, cut_check = None, None
        if article_id not in SPECIAL_ARTICLE_IDS:
            text, cut_check = piece_text(article_id, segs.get(edition_id, {}).get(article_id, Segment()),
                                         items[edition_id])
        reason, _, paras, check_text = article_view(
            article_id, None, None if quality is None else quality.get(edition_id, "missing"),
            review_flags.get((edition_id, article_id), set()), body, text, cut_check, view_title, source_text,
            words_whole, view_stats, running.get(edition_id, set()), (edition_id, article_id) in continued)
        view = views[public_id]
        view[10], view[11], view[12] = (0, reason, []) if reason else (1, None, paras)
        art_index[public_id][11] = view[10]
        if not reason:
            view_check_text[public_id] = check_text
    if allowlist.refs:
        unmatched = len(set(allowlist.refs) - refs_seen)
        if unmatched:
            warn(f"{unmatched} named-author article ref(s) in catalogue.json match no exported article "
                 "(catalogue built from another database?)")

    # Catalogue, in the source FTS order, with year-major ids.
    order = fts_rowids(conn, "catalog_fts", "entry_id")
    cat_rows = [
        r
        for r in conn.execute(
            "SELECT rowid, id, edition_id, article_id, kind, text, page, series_number FROM catalog_entries"
        )
        if r[2] in editions
    ]
    cat_rows.sort(key=lambda r: (editions[r[2]][1], order.get((r[1],), 10**12), r[0]))
    cat_ids = YearIds()
    catalog = []
    authors_skipped = 0
    for _, entry_id, edition_id, article_id, kind, text, page, series_number in cat_rows:
        text, cut = without_contacts(clean_text(text))
        for k in cut:
            privacy["contact_details"][k] += 1
        if kind not in ("heading", "author", "series") or not text.strip():
            continue
        if kind == "author" and not args.unsafe_include_all_authors:
            # The authors the catalogue names, under the name it shows, and
            # only where it credits them (it names no child).
            shown = approved.display_for(text)
            if shown and allowlist.refs and article_id:
                if shown not in allowlist.refs.get(article_ref(edition_id, article_id), ()):
                    shown = None
            if not shown:
                authors_skipped += 1
                continue
            text = shown
        elif scrub and kind != "author":
            if child_byline_line(text):
                privacy["catalog_entries_dropped"] += 1
                continue
            withheld_t = public_titles.get((edition_id, article_id)) if kind == "heading" and article_id else None
            if withheld_t is None and kind == "heading" and protection.section(text, None):
                # A contents heading of a protected section without its article.
                withheld_t = withheld_title("protected", text, None, protection)
            if withheld_t is not None:
                # A withheld piece's heading is withheld like its title.
                if withheld_t == BLANK:
                    privacy["catalog_entries_dropped"] += 1
                    continue
                if withheld_t != text:
                    text = withheld_t
                    privacy["catalog_entries_changed"] += 1
            new_text, n, n2 = scrub_text(text)
            if n or n2:
                if not has_content(new_text):
                    privacy["catalog_entries_dropped"] += 1
                    continue
                privacy["catalog_entries_changed"] += 1
                privacy["names_blanked"] += n
                privacy["names_blanked_inline"] += n2
                text = new_text
        catalog.append(
            [
                cat_ids.take(editions[edition_id][1]),
                entry_id,
                edition_id,
                row_ids.get((edition_id, article_id)) if article_id else None,
                kind,
                text,
                page,
                series_number,
            ]
        )
    conn.close()

    # Sanity checks on what is exported: no contact detail, and (scrubbed)
    # no grade line, child's byline, blank-able name or withheld body left.
    def view_texts(view: list) -> list[str]:
        """The article view's own texts: title, series name and gloss, and the
        paragraphs with their joined line breaks put back (paragraphs())."""
        return [view[4] or "", view[6] or "", view[7] or "", "\n" + view_check_text.get(view[0], "")]

    residual_contacts = sum(
        len(contact_spans(text or "")) for row in article_rows for text in (row[8], row[3], row[4])
    ) + sum(len(contact_spans(row[5])) for row in catalog) + sum(
        len(contact_spans(text)) for view in views.values() for text in view_texts(view)[:3])
    privacy["residual_contact_details"] = residual_contacts
    if residual_contacts:
        raise SystemExit(f"{residual_contacts} contact detail(s) left in the export; fix export_d1.py")
    if scrub:
        checks = {
            "child_byline_titles": lambda t: 0 if t.startswith("\n") else int(child_byline_line(t)),
            "blanked_names": lambda t: len(blanker.spans(t)),
            "child_words": lambda t: len(child_blanker.spans(t)),
            "inline_names": lambda t: len(inline_edits(t, approved, word_articles, adults=args.running_text_adults)),
            "child_sequences": lambda t: len(sequence_blanker.spans(t)),
            "local_names": lambda t: len(local_blanker.spans(t)),
            "child_byline_lines": lambda t: sum(1 for line in t.split("\n") if child_byline_line(line))
            if t.startswith("\n") else 0,
        }
        # The paragraphs join lines (and some words a line break cut): the
        # same checks again on what the article view shows. Anything found
        # keeps the piece's text off the view (the body was clean, so this
        # can only come from a join).
        index = {row[2]: row for row in article_rows}
        for public_id, view in views.items():
            if not view[12]:
                continue
            shown = "\n" + view_check_text[public_id]
            display = "\n".join(view[12])
            own = own_residual.get(public_id)
            fired = [name for name, count in checks.items() if count(shown)]
            if own and (own[0].spans(shown) or own[0].spans(display)):
                fired.append("own_child_words")
            if contact_spans(display):
                fired.append("contacts")
            for name in fired:
                by_check = view_stats.setdefault("privacy_recheck_by_check", {})
                by_check[name] = by_check.get(name, 0) + 1
            if fired:
                view[10], view[11], view[12] = 0, "withheld", []
                index[public_id][11] = 0
                view_check_text.pop(public_id, None)
                view_stats["reasons"]["readable"] -= 1
                view_stats["reasons"]["withheld"] += 1
                view_stats["checks"]["privacy_recheck"] += 1
                view_stats["only_check"]["privacy_recheck"] += 1
        # (where, text): an article's body, title and series, a catalogue
        # entry's text, the article view's texts.
        exported = [(row[2], text) for row in article_rows for text in (row[3], row[4] or "")]
        exported += [(f"catalog:{row[1]}", row[5]) for row in catalog if row[4] != "author"]
        exported += [(row[2], "\n" + row[8]) for row in article_rows]  # bodies, marked by a leading newline
        exported += [(f"view:{public_id}", text) for public_id, view in views.items() for text in view_texts(view)]
        residual = {}
        residual_where: dict[str, list[str]] = {}
        for check, count in checks.items():
            residual[check] = 0
            for where, text in exported:
                n = count(text) if text else 0
                if n:
                    residual[check] += n
                    residual_where.setdefault(check, []).append(where)
        residual["own_child_words"] = sum(len(b.spans(text)) for b, text in own_residual.values()) + sum(
            len(own_residual[pid][0].spans("\n".join(view[12]))) for pid, view in views.items()
            if view[12] and pid in own_residual)
        residual["view_contact_details"] = sum(len(contact_spans("\n".join(v[12]))) for v in views.values())
        reasons: dict[str, int] = {}
        for item in review:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        privacy.update(
            {
                "name_patterns": sum(1 for p in patterns if p.blank),
                "name_patterns_not_blanked": {
                    "common_word_name": sum(1 for p in patterns if p.reason == "common_word_name"),
                    "common_phrase_name": sum(1 for p in patterns if p.reason == "common_phrase_name"),
                    "title_phrase_name": sum(1 for p in patterns if p.reason == "title_phrase_name"),
                },
                "residual": residual,
                "review_items": len(review),
                "review_reasons": reasons,
                "titles_blank": sum(1 for row in article_rows if not has_content(row[3] or "")),
                "local_authors": {"loaded": local_loaded, "names": len(local_names)},
                "review_names": {"loaded": review_loaded, "names": len(review_names)},
            }
        )
        left = {k: v for k, v in residual.items() if v}
        if left:
            raise SystemExit("privacy scrub left " + ", ".join(
                f"{v} {k.replace('_', ' ')} (in {', '.join(sorted(set(residual_where.get(k, [])))[:8])})"
                for k, v in left.items()) + "; fix export_d1.py before importing")

    # SQL
    writer = SqlWriter(args.max_statement_bytes)
    writer.insert_rows("editions", ["id", "year", "month", "slug", "title"], list(editions.values()))
    art_cols = ["id", "edition_id", "article_id", "title", "series", "start_page", "end_page", "page_starts", "body",
                "credit", "credit_names", "readable"]
    view_cols = ["id", "edition_id", "page", "page_end", "title", "series_id", "series_name", "series_gloss",
                 "credit", "credit_names", "readable", "reason", "paragraphs"]
    view_rows = [view[:12] + [json.dumps(view[12], ensure_ascii=False, separators=(",", ":")) if view[12] else None]
                 for view in views.values()]
    for table, cols, table_rows, long_col, key_col in (
        ("articles", art_cols, article_rows, "body", "id"),
        ("article_view", view_cols, view_rows, "paragraphs", "id"),
    ):
        small = []
        for row in table_rows:
            values = "(" + ", ".join(sql_literal(v) for v in row) + ")"
            if len(values.encode()) + 400 > args.max_statement_bytes:
                writer.insert_rows(table, cols, small)
                small = []
                writer.insert_long(table, cols, row, long_col, key_col)
            else:
                small.append(row)
        writer.insert_rows(table, cols, small)
    writer.insert_rows(
        "catalog",
        ["id", "entry_id", "edition_id", "article_ref", "kind", "text", "page", "series_number"],
        catalog,
    )
    data_sql = writer.text()
    data_version = hashlib.sha256(data_sql.encode()).hexdigest()[:12]

    authors_policy = (
        "all-UNSAFE-local-only"
        if args.unsafe_include_all_authors
        else (f"names-shown-{allowlist.source}" if allowlist else "names-shown-none")
    )
    meta = {
        "data_version": data_version,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest()[:16],
        "editions": str(len(editions)),
        "articles": str(len(article_rows)),
        "catalog": str(len(catalog)),
        "fulltext": "fts5-words" if args.no_trigram else "fts5-trigram",
        "id_stride": str(ID_STRIDE),
        "authors": authors_policy,
        "bylines": "kept-UNSAFE-local-only" if args.keep_bylines else "scrubbed",
        "article_ids": "source-UNSAFE-local-only" if args.keep_source_ids else "opaque",
        "readable": str(view_stats["reasons"]["readable"]),
    }
    meta_writer = SqlWriter(args.max_statement_bytes)
    meta_writer.insert_rows("meta", ["key", "value"], [[k, v] for k, v in meta.items()])
    data_sql += meta_writer.text()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "01_tables.sql": (SCHEMA_DIR / "tables.sql").read_text(encoding="utf-8"),
        "02_data.sql": data_sql,
        "03_fts.sql": render_template("fts.sql", args.pgsz),
    }
    trigram_path = out / "04_fts_trigram.sql"
    if args.no_trigram:
        if trigram_path.exists():
            trigram_path.unlink()
    else:
        files["04_fts_trigram.sql"] = render_template("fts_trigram.sql", args.pgsz)
    for name, text in files.items():
        # open() rather than write_text(newline=...), which needs Python 3.10.
        with open(out / name, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    unsafe = [
        flag
        for flag, on in (
            ("--unsafe-include-all-authors", args.unsafe_include_all_authors),
            ("--keep-bylines", args.keep_bylines),
            ("--keep-source-ids", args.keep_source_ids),
        )
        if on
    ]
    largest = max(len(s.encode()) for s in writer.statements) if writer.statements else 0
    stats.update(
        {
            "meta": meta,
            "unsafe_options": unsafe,
            "files": {name: len(text.encode()) for name, text in files.items()},
            "files_sha256": {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()},
            "statements": len(writer.statements) + len(meta_writer.statements),
            "largest_statement_bytes": largest,
            "pgsz": args.pgsz,
            "page_map": {"pages": pages_total, "located": pages_located},
            "author_entries_skipped": authors_skipped,
            "privacy": privacy if scrub else None,
            "contact_details": {**privacy["contact_details"], "left": privacy["residual_contact_details"]},
            "protection": protection.source,
            "named_authors": {
                "source": allowlist.source,
                "names": len(allowlist.names),
                "skipped_not_named": allowlist.skipped,
                "article_refs": len(allowlist.refs),
                "individual_refs": len(allowlist.individual_refs),
            },
            "credits": credits,
            "article_view": {
                "rules": {"min_chars": READ_MIN_CHARS, "min_kept_share": READ_MIN_KEPT,
                          "max_blanks_added": READ_MAX_BLANKS, "max_garbles": READ_MAX_GARBLES,
                          "max_garbles_per_1000_letters": READ_MAX_GARBLE_RATE, "title_head_letters": TITLE_HEAD_KEYS,
                          "label_max_letters": LABEL_MAX_KEYS, "heading_similarity": HEADING_SIMILARITY,
                          "running_line_max": RUNNING_LINE_MAX, "running_min_pieces": RUNNING_MIN_PIECES,
                          "running_min_share": RUNNING_MIN_SHARE, "answers_line_max": ANSWERS_LINE_MAX},
                "quality_report": None if quality is None else str(quality_path),
                "series_source": str(series_path) if series_refs else None,
                "series_refs": len(series_refs),
                "with_series": sum(1 for v in views.values() if v[5]),
                **view_stats,
                "distribution": {name: sorted_buckets(name, dist) for name, dist in view_stats["distribution"].items()},
            },
        }
    )
    if largest > 100_000:
        raise SystemExit(f"statement of {largest} bytes exceeds D1's 100 KB limit")
    review_path = out / "privacy_review.json"
    html_path = out / "review.html"
    if scrub:
        review_doc = {
            "about": "What a person confirms before a public import (see worker/README.md, 'Withheld by "
                     "default'). heavy_drop: the export removed more than half of this piece's text; check "
                     "in review.html (local only) that nothing of value went. blank_title: nothing of the "
                     "title is left. serial_authors: the serial authors this export names. No text or name "
                     "is copied here.",
            "data_version": data_version,
            "items": review,
        }
        review_text = json.dumps(review_doc, indent=1, ensure_ascii=False) + "\n"
        with open(review_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(review_text)
        # load-d1.mjs ties a reviewer's confirmation to this exact list.
        stats["privacy_review_sha256"] = hashlib.sha256(review_text.encode("utf-8")).hexdigest()
        with open(html_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(review_html(review_pages, data_version))
    else:
        for path in (review_path, html_path):
            if path.exists():
                path.unlink()
    (out / "manifest.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return stats


def build_check_db(out: Path, target: Path) -> dict:
    """Loads the export into a fresh SQLite file to verify it and measure it."""
    if target.exists():
        target.unlink()
    conn = sqlite3.connect(target)
    for name in ("01_tables.sql", "02_data.sql", "03_fts.sql", "04_fts_trigram.sql"):
        path = out / name
        if path.exists():
            conn.executescript(path.read_text(encoding="utf-8"))
    conn.commit()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    rows = {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
    for fts in ("catalog_fts", "catalog_kind_fts", "articles_fts", "articles_body_fts"):
        if fts in rows:
            conn.execute(f"INSERT INTO {fts}({fts}) VALUES ('integrity-check')")
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.close()
    return {"path": str(target), "bytes": page_size * page_count, "rows": rows, "total_rows": sum(rows.values())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="path to ssbm_archive.db (opened read-only)")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output directory (default: worker/.d1-export)")
    ap.add_argument("--issues-json", default=str(DEFAULT_ISSUES_JSON),
                    help="site catalogue (src/data/issues.json); editions not listed there are skipped")
    ap.add_argument("--no-issues-json", action="store_true", help="export every edition in the database")
    ap.add_argument("--search-repo", default=str(DEFAULT_SEARCH_REPO),
                    help="ssbm-extraction-index-search checkout (for telugu_normalize; optional)")
    ap.add_argument("--catalogue-config",
                    help="the catalogue's series.json, for its protected sections and competition labels "
                         "(default: <search-repo>/catalogue/series.json, else a built-in copy)")
    ap.add_argument("--local-authors",
                    help="people to hide everywhere (\"visibility\": \"hidden\"; default: "
                         "<search-repo>/catalogue/authors.local.json; git-ignored, on the editor's machine)")
    ap.add_argument("--review-csv",
                    help="the catalogue's review list: names of contributors it does not name mark bylines "
                         "(default: <search-repo>/catalogue/out/authors_review.csv; git-ignored)")
    ap.add_argument("--running-text-adults", choices=RUNNING_TEXT_ADULTS,
                    help="adults named in running text: keep or blank (names after a title of address and "
                         "before గారు). Default: the catalogue's settings.running_text_names in series.json "
                         "(children_and_hidden = keep, unnamed = blank), else keep. An override is recorded "
                         "in the manifest, and load-d1.mjs refuses a remote load that differs from series.json")
    ap.add_argument("--quality-report",
                    help="the search repo's per-edition quality report, for the article view (default: "
                         "<search-repo>/archive/quality_report.json; without it no article is shown as text)")
    ap.add_argument("--catalogue-json",
                    help="the catalogue (catalogue/out/catalogue.json): the authors it names are credited by "
                         "name, and the article view names its series (default: <search-repo>/catalogue/out/"
                         "catalogue.json)")
    ap.add_argument("--unsafe-include-all-authors", action="store_true",
                    help="LOCAL PARITY CHECKS ONLY: export every author entry (includes children's bylines)")
    ap.add_argument("--keep-bylines", action="store_true",
                    help="LOCAL PARITY CHECKS ONLY: no byline removal or name blanking")
    ap.add_argument("--keep-source-ids", action="store_true",
                    help="LOCAL PARITY CHECKS ONLY: export the source article ids (built from titles)")
    ap.add_argument("--no-trigram", action="store_true",
                    help="skip the trigram index (substring search then finds word beginnings only)")
    ap.add_argument("--pgsz", type=int, default=DEFAULT_PGSZ,
                    help=f"FTS5 page size in bytes (default {DEFAULT_PGSZ})")
    ap.add_argument("--max-statement-bytes", type=int, default=DEFAULT_MAX_STATEMENT_BYTES)
    ap.add_argument("--check-db", help="also load the export into this SQLite file and verify it")
    ap.add_argument("--no-sweep", action="store_true",
                    help="skip the independent privacy sweep (scripts/privacy_sweep.py); load-d1.mjs then "
                         "refuses a remote load")
    args = ap.parse_args(argv)

    if not 64 <= args.pgsz <= 65536:
        ap.error("--pgsz must be 64..65536")
    if not 10_000 <= args.max_statement_bytes <= 100_000:
        ap.error("--max-statement-bytes must be 10000..100000")
    if args.unsafe_include_all_authors or args.keep_bylines or args.keep_source_ids:
        print("WARNING: this export may contain children's names. Local parity checks only; "
              "load-d1.mjs refuses to load it remotely.", file=sys.stderr)

    stats = export(args)
    out = Path(args.out)
    sweep_path = out / "sweep.json"
    if sweep_path.exists():
        sweep_path.unlink()  # an old sweep never vouches for a new export
    if args.check_db:
        stats["check_db"] = build_check_db(out, Path(args.check_db))
        (out / "manifest.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    meta = stats["meta"]
    print(f"Exported {meta['editions']} editions, {meta['articles']} articles, {meta['catalog']} catalogue entries")
    print(f"  data_version={meta['data_version']} authors={meta['authors']} bylines={meta['bylines']} "
          f"article_ids={meta['article_ids']}")
    print(f"  page map: {stats['page_map']['located']}/{stats['page_map']['pages']} pages located; "
          f"author entries skipped: {stats['author_entries_skipped']}")
    p = stats["privacy"]
    if p:
        d = p["lines_dropped"]
        w = p["child_rule_pieces"]
        print(f"  privacy (names shown; nothing withheld whole): child rules for {w['children']} children's / "
              f"{w['competition']} competition / {w['child']} child's / {w['parent']} parent's pieces; "
              f"children's titles replaced {p['titles_withheld']}")
        print("  privacy: lines dropped " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in d.items() if v)
              + f"; in {p['articles_changed']} articles")
        print(f"  privacy: blanked {p['names_blanked']} detected name(s) ({p['name_patterns']} patterns), "
              f"{p['names_blanked_inline']} inside lines, and {p['child_words_blanked']} child-name words, "
              f"{p['child_sequences_blanked']} child-name sequences, {p['local_names_blanked']} hidden people's names; "
              f"running text adults: {p['running_text_adults']} (from {p['running_text_policy']['from']}); "
              f"hidden list (authors.local.json) "
              f"{'loaded' if p['local_authors']['loaded'] else 'MISSING'}")
        print("  privacy residual (must be 0): "
              + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in p["residual"].items()))
        print(f"  privacy review: {p['review_items']} item(s) in privacy_review.json "
              f"{json.dumps(p['review_reasons'], sort_keys=True)} (see review.html); titles left blank "
              f"{p['titles_blank']}")
    cd = stats["contact_details"]
    print(f"  contact details cut: {cd['email']} e-mail/UPI, {cd['phone']} phone/account number, "
          f"{cd['bank']} bank detail, {cd['address']} house address ({cd['lines']} lines dropped); "
          f"left (must be 0): {cd['left']}")
    al, cr = stats["named_authors"], stats["credits"]
    print(f"  authors: catalogue {al['source']} ({al['names']} spellings, {al['article_refs']} article refs); "
          f"articles credited by name {cr['serial']}, unnamed individual contributions {cr['individual']}, "
          f"no byline {cr['none']}")
    total = sum(stats["files"].values())
    print(f"  SQL: {total / 1e6:.1f} MB in {stats['statements']} statements "
          f"(largest {stats['largest_statement_bytes']} bytes); FTS5 pgsz {stats['pgsz']}")
    av = stats["article_view"]
    print("  article view: shown as text " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in av["reasons"].items())
          + "; checks " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in av["checks"].items() if v)
          + f"; with a series {av['with_series']}")
    if "check_db" in stats:
        c = stats["check_db"]
        print(f"  check DB: {c['bytes'] / 1e6:.1f} MB, {c['total_rows']} rows in all tables (integrity OK)")
    for w in stats["warnings"]:
        print(f"  warning: {w}")
    status = 0
    if not args.no_sweep and not stats["unsafe_options"]:
        # A second, independent look (its own reference sets and patterns);
        # load-d1.mjs needs its sweep.json, matching and clean, before a remote load.
        cmd = [sys.executable, str(Path(__file__).with_name("privacy_sweep.py")), args.source, "--dir", str(out),
               "--search-repo", args.search_repo or ""]
        if args.local_authors:
            cmd += ["--local-authors", args.local_authors]
        if args.review_csv:
            cmd += ["--review-csv", args.review_csv]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        status = result.returncode
        if status:
            print("  the privacy sweep found something (sweep.json lists the articles); fix the rules and re-export",
                  file=sys.stderr)
    print(f"Files in {out}. Load into the LOCAL D1 with: npm run d1:load:local")
    return 1 if status else 0


if __name__ == "__main__":
    raise SystemExit(main())
