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

Children's names must not appear in public output, and the catalogue cannot
yet tell a child's byline from an adult contributor's. So by default:
  * catalogue entries of kind "author" are NOT exported
    (--authors-allowlist FILE exports only names listed there, one per line);
  * byline lines are removed from article bodies: lines equal to a detected
    author name of that article, short dash-led lines ("- name, town.")
    anywhere in an article, and lines with a school grade ("9వ తరగతి",
    "7th class");
  * detected author names are blanked ("…") wherever they occur: bodies,
    titles, series and catalogue text. Names found in many editions (serial
    contributors, or a common word tagged as a name) are not blanked but
    are listed for review;
  * catalogue entries that carry a school grade are dropped.
This is pattern-based and cannot catch everything, so the export also lists
what a person should check (privacy_review.json), and
`load-d1.mjs --remote` refuses to load an export with open review items
unless it is given --reviewed.

--unsafe-include-all-authors, --keep-bylines and --keep-source-ids exist
only for local parity checks against the Python search; load-d1.mjs never
loads such an export into a remote database.

Usage:
  python scripts/export_d1.py path/to/ssbm_archive.db
  python scripts/export_d1.py path/to/ssbm_archive.db --check-db /tmp/check.sqlite
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import importlib.util
import json
import re
import sqlite3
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


def page_for(starts: list[list[int]], offset: int, fallback):
    page = fallback
    for p, o in starts:
        if o <= offset:
            page = p
        else:
            break
    return page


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

ORDINALS = "ఒకటవ|రెండవ|మూడవ|నాల్గవ|నాలుగవ|ఐదవ|అయిదవ|ఆరవ|ఏడవ|ఎనిమిదవ|తొమ్మిదవ|పదవ"
# A school grade: "9వ తరగతి", "10 వ. తరగతిలో", "పదవ తరగతి", "8వ క్లాసు",
# "7th class", "VII Std". A bare "తరగతి" ("class") is ordinary text.
GRADE_RE = re.compile(
    r"(?:\d{1,2}\s*(?:వ\.?|th|st|nd|rd)?\s*\.?\s*|(?:" + ORDINALS + r")\s*)(?:తరగతి|క్లాసు|క్లాస్|క్లాస)"
    + "|" + BEFORE + r"(?:\d{1,2}\s*(?:st|nd|rd|th)?|[IVX]{1,4})\s*\.?\s*(?:class|std)" + AFTER,
    re.IGNORECASE,
)
# A student byline: "బాలవికాస్ విద్యార్థిని", "విద్యార్థి, <town>",
# "గ్రూప్-9" (Balvikas group). Not "విద్యార్థిగా" ("as a student"), which is running text.
STUDENT_RE = re.compile(
    r"బాలవికాస్?\s*(?:విద్యార్థి(?:ని|నీ)?(?![" + TE + r"])|గ్రూప[్ు]|group)"
    + r"|[,(:]\s*(?:పూర్వ)?విద్యార్థి(?:ని|నీ)?\s*[,.)]"
    + r"|(?:పూర్వ)?విద్యార్థి(?:ని|నీ)?\s*,"
    + r"|(?:గ్రూప[్ు]|" + BEFORE + r"group)\s*[-–]?\s*\d",
    re.IGNORECASE,
)
STUDENT_MAX_LINE = 90
# Wider net for the review list, on short lines only (long lines are
# running text): any form of "class" or "student", or an age ("12 సం॥").
REVIEW_CLASS_RE = re.compile(r"తరగతి|విద్యార్థి|" + BEFORE + r"(?:class|std)" + AFTER, re.IGNORECASE)
REVIEW_AGE_RE = re.compile(r"\d{1,2}\s*(?:సంవత్సరా|సం॥|సం\.|ఏళ్ల|ఏండ్ల|years)", re.IGNORECASE)
REVIEW_MAX_LINE = 50
# Short dash-led attribution line, as in author_tagger._DASH_AUTHOR.
DASH_BYLINE_RE = re.compile(r"^\s*[-–—]{1,2}\s*([^\n\-–—]{2,60}?)\s*\.?\s*$")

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
    "sai", "baba", "sathya", "satya", "swami", "bhagawan", "bhagavan", "sri", "shirdi",
}
BYLINE_WORDS = {
    "బాలవికాస్", "బాలవికాస", "గ్రూప్", "విద్యార్థి", "విద్యార్థిని", "విద్యార్థులు", "తరగతి", "సం",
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
# blanked, listed for review.
TITLE_PHRASE_EDITIONS = 2
# Locations listed per name that is not blanked.
REVIEW_LOCATIONS_PER_NAME = 3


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


def build_name_patterns(names: set[str], allowed: set[str]) -> list[NamePattern]:
    """Regexes for detected names. Initials and spacing may vary ("కె.రమేష్",
    "కె. రమేష్"); the last word of a multi-word name may carry a Telugu case
    ending ("రమేష్‌కు"), and the first may be glued to the word before it
    (the PDF text layer sometimes loses the space). A one-word name must
    match a whole word."""
    def forms(name: str) -> tuple[tuple, tuple]:
        words = name_words(name)
        return tuple(words), tuple(w for w in words if code_points(w) >= 3 and not is_stop(w))

    approved = {form for name in allowed for form in forms(name) if form}
    sources: dict[tuple, bool] = {}
    for name in names:
        if clean_name(name) in allowed:
            continue
        words, significant = forms(name)
        if not significant or sum(code_points(w) for w in significant) < 4:
            continue
        if words in approved or significant in approved:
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
            text, remap = apply_edits(text, [(s, e, BLANK) for s, e in spans])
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


def byline_lines(body: str, names: set[str], name_forms: set[tuple] = frozenset()) -> list[tuple[int, int, str]]:
    """(start, end, reason) of whole lines to drop; end includes the newline.

    names: detected author names of this article (exact line match).
    name_forms: word tuples of every detected name; a short line that opens
    with one ("<name>, <town>.") is a byline.
    """
    drops = []
    pos = 0
    for line in body.split("\n"):
        start, end = pos, pos + len(line)
        pos = end + 1
        if not line.strip():
            continue
        reason = None
        if (names and clean_name(line) in names) or (
            name_forms and len(line.strip()) <= NAME_LINE_MAX and tuple(name_words(line)) in name_forms
        ):
            reason = "name"
        elif GRADE_RE.search(line):
            reason = "grade"
        elif len(line.strip()) <= STUDENT_MAX_LINE and STUDENT_RE.search(line):
            reason = "student"
        else:
            m = DASH_BYLINE_RE.match(line)
            if m and not only_stop_words(m.group(1)):
                reason = "dash"
        if reason:
            drops.append((start, min(end + 1, len(body)), reason))
    return drops


def review_lines(body: str) -> list[tuple[int, str]]:
    """(offset, reason) of lines a person should look at."""
    out = []
    pos = 0
    for line in body.split("\n"):
        if len(line.strip()) <= REVIEW_MAX_LINE:
            if REVIEW_CLASS_RE.search(line):
                out.append((pos, "short_line_with_class_or_student"))
            elif REVIEW_AGE_RE.search(line):
                out.append((pos, "short_line_with_age"))
        pos += len(line) + 1
    return out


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


def load_issues(path: Path | None) -> dict[str, dict]:
    if not path or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["id"]: item for item in data}


def load_allowlist(path: Path | None) -> set[str]:
    if not path:
        return set()
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(clean_name(line))
    return names


def prepare_names(conn: sqlite3.Connection, rows: list, all_names: set[str], allowlist: set[str]) -> list[NamePattern]:
    """Name patterns, with how often each occurs and whether it is blanked.

    rows: (rowid, edition_id, id, title, series, start, end, body) of the
    exported articles. Names that are really common words, common phrases
    or recurring section titles are not blanked (see COMMON_WORD_ARTICLES).
    """
    patterns = build_name_patterns(all_names, allowlist)
    blanker = NameBlanker(patterns)
    word_articles: dict[str, int] = {}
    for _, edition_id, _, title, series, _, _, body in rows:
        text = "\n".join((clean_text(title), clean_text(series), clean_text(body)))
        for word in set(WORD_RE.findall(text)):
            word_articles[word] = word_articles.get(word, 0) + 1
        seen = set()
        for _, _, p in blanker.spans(text, active_only=False):
            p.occurrences += 1
            p.editions.add(edition_id)
            seen.add(p.index)
        for i in seen:
            patterns[i].articles += 1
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
        elif len(title_editions.get(p.words, ())) >= TITLE_PHRASE_EDITIONS:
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
    allowlist = load_allowlist(Path(args.authors_allowlist) if args.authors_allowlist else None)
    scrub = not args.keep_bylines

    stats: dict = {"warnings": []}
    warn = stats["warnings"].append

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

    patterns = prepare_names(conn, rows, all_names, allowlist) if scrub else []
    blanker = NameBlanker(patterns)
    name_forms = {p.words for p in patterns if p.blank}
    unblanked_seen: dict[int, int] = {}

    def review_name(p: NamePattern, location: dict) -> None:
        n = unblanked_seen.get(p.index, 0)
        unblanked_seen[p.index] = n + 1
        if n < REVIEW_LOCATIONS_PER_NAME:
            review.append({**location, "reason": p.reason, "name": p.index,
                           "name_editions": len(p.editions), "name_occurrences": p.occurrences})

    ids = YearIds()
    per_edition: dict[str, int] = {}
    article_ref: dict[tuple[str, str], int] = {}
    article_rows = []
    review: list[dict] = []
    privacy = {
        "lines_dropped": {"name": 0, "dash": 0, "grade": 0, "student": 0},
        "articles_changed": 0,
        "names_blanked": 0,
        "titles_changed": 0,
        "catalog_entries_dropped": 0,
        "catalog_entries_changed": 0,
    }
    pages_total = pages_located = 0
    for _, edition_id, article_id, title, series, start, end, body in rows:
        year = editions[edition_id][1]
        body = clean_text(body)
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
        title, series = clean_text(title), clean_text(series) or None
        ref = ids.take(year)
        per_edition[edition_id] = per_edition.get(edition_id, 0) + 1
        public_id = article_id if args.keep_source_ids else f"{edition_id}-a{per_edition[edition_id]:02d}"
        if scrub:
            changed = False
            drops = byline_lines(body, names_by_article.get((edition_id, article_id), set()), name_forms)
            if drops:
                for _, _, reason in drops:
                    privacy["lines_dropped"][reason] += 1
                body, remap = apply_edits(body, [(s, e, "") for s, e, _ in drops])
                starts = [[p, remap(o)] for p, o in starts]
                changed = True
            body, blanked, remap = blanker.blank_with_map(body)
            if blanked:
                privacy["names_blanked"] += blanked
                starts = [[p, remap(o)] for p, o in starts]
                changed = True
            privacy["articles_changed"] += changed
            new_title, n1 = blanker.blank(title)
            if GRADE_RE.search(new_title):
                new_title, n1 = BLANK, n1 + 1
            new_series, n2 = blanker.blank(series) if series else (series, 0)
            if n1 or n2:
                privacy["titles_changed"] += 1
                privacy["names_blanked"] += n1 + n2
            title, series = new_title, new_series
            fallback = int(start) if start else None
            for offset, reason in review_lines(body):
                review.append({"edition": edition_id, "article": public_id,
                               "page": page_for(starts, offset, fallback), "reason": reason})
            for s, _, p in sorted(blanker.spans(body, active_only=False), key=lambda x: x[0]):
                if not p.blank:
                    review_name(p, {"edition": edition_id, "article": public_id,
                                    "page": page_for(starts, s, fallback)})
        article_ref[(edition_id, article_id)] = ref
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
            ]
        )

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
        text = clean_text(text)
        if kind not in ("heading", "author", "series") or not text.strip():
            continue
        if kind == "author" and not args.unsafe_include_all_authors:
            if clean_name(text) not in allowlist:
                authors_skipped += 1
                continue
        elif scrub and kind != "author":
            if GRADE_RE.search(text):
                privacy["catalog_entries_dropped"] += 1
                continue
            new_text, n = blanker.blank(text)
            if n:
                if not has_content(new_text):
                    privacy["catalog_entries_dropped"] += 1
                    continue
                privacy["catalog_entries_changed"] += 1
                privacy["names_blanked"] += n
                text = new_text
            for _, _, p in blanker.spans(text, active_only=False):
                if not p.blank:
                    review_name(p, {"edition": edition_id, "catalog": kind, "page": page})
        catalog.append(
            [
                cat_ids.take(editions[edition_id][1]),
                entry_id,
                edition_id,
                article_ref.get((edition_id, article_id)) if article_id else None,
                kind,
                text,
                page,
                series_number,
            ]
        )
    conn.close()

    # Sanity checks on what is exported: no grade line and no blanked-name
    # pattern may be left.
    if scrub:
        residual_grade = sum(
            1 for row in article_rows for line in row[8].split("\n") if GRADE_RE.search(line)
        ) + sum(1 for row in article_rows if GRADE_RE.search(row[3] or "") or GRADE_RE.search(row[4] or ""))
        residual_grade += sum(1 for row in catalog if row[4] != "author" and GRADE_RE.search(row[5]))
        residual_names = sum(
            len(blanker.spans(text))
            for row in article_rows
            for text in (row[8], row[3], row[4] or "")
        ) + sum(len(blanker.spans(row[5])) for row in catalog if row[4] != "author")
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
                "residual": {"grade_lines": residual_grade, "blanked_names": residual_names},
                "review_items": len(review),
                "review_reasons": reasons,
            }
        )
        if residual_grade or residual_names:
            raise SystemExit(f"privacy scrub left {residual_grade} grade line(s) and "
                             f"{residual_names} name(s); fix export_d1.py before importing")

    # SQL
    writer = SqlWriter(args.max_statement_bytes)
    writer.insert_rows("editions", ["id", "year", "month", "slug", "title"], list(editions.values()))
    art_cols = ["id", "edition_id", "article_id", "title", "series", "start_page", "end_page", "page_starts", "body"]
    small = []
    for row in article_rows:
        values = "(" + ", ".join(sql_literal(v) for v in row) + ")"
        if len(values.encode()) + 400 > args.max_statement_bytes:
            writer.insert_rows("articles", art_cols, small)
            small = []
            writer.insert_long("articles", art_cols, row, "body", "id")
        else:
            small.append(row)
    writer.insert_rows("articles", art_cols, small)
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
        else (f"allowlist:{len(allowlist)}" if allowlist else "none")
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
        }
    )
    if largest > 100_000:
        raise SystemExit(f"statement of {largest} bytes exceeds D1's 100 KB limit")
    review_path = out / "privacy_review.json"
    if scrub:
        review_doc = {
            "about": "Places to check by hand before a public import: open the edition at the page "
                     "and look for a child's name. No text is copied here. 'name' numbers the "
                     "detected name pattern (the same number is the same name).",
            "data_version": data_version,
            "items": review,
        }
        review_path.write_text(json.dumps(review_doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    elif review_path.exists():
        review_path.unlink()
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
    ap.add_argument("--authors-allowlist", help="file of approved author names, one per line")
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
    args = ap.parse_args(argv)

    if args.authors_allowlist and args.unsafe_include_all_authors:
        ap.error("--authors-allowlist and --unsafe-include-all-authors are exclusive")
    if not 64 <= args.pgsz <= 65536:
        ap.error("--pgsz must be 64..65536")
    if not 10_000 <= args.max_statement_bytes <= 100_000:
        ap.error("--max-statement-bytes must be 10000..100000")
    if args.unsafe_include_all_authors or args.keep_bylines or args.keep_source_ids:
        print("WARNING: this export may contain children's names. Local parity checks only; "
              "load-d1.mjs refuses to load it remotely.", file=sys.stderr)

    stats = export(args)
    out = Path(args.out)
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
        print(f"  privacy: lines dropped {d['name']} name / {d['dash']} dash / {d['grade']} grade / "
              f"{d['student']} student, "
              f"in {p['articles_changed']} articles; {p['names_blanked']} name(s) blanked "
              f"({p['name_patterns']} patterns); titles changed {p['titles_changed']}; catalogue entries "
              f"dropped {p['catalog_entries_dropped']}, changed {p['catalog_entries_changed']}")
        print(f"  privacy residual (must be 0): grade lines {p['residual']['grade_lines']}, "
              f"blanked names {p['residual']['blanked_names']}")
        nb = p["name_patterns_not_blanked"]
        print(f"  privacy review: {p['review_items']} item(s) in privacy_review.json "
              f"{json.dumps(p['review_reasons'], sort_keys=True)}; names not blanked: "
              f"{nb['common_word_name']} common word, {nb['common_phrase_name']} common phrase, "
              f"{nb['title_phrase_name']} section title")
    total = sum(stats["files"].values())
    print(f"  SQL: {total / 1e6:.1f} MB in {stats['statements']} statements "
          f"(largest {stats['largest_statement_bytes']} bytes); FTS5 pgsz {stats['pgsz']}")
    if "check_db" in stats:
        c = stats["check_db"]
        print(f"  check DB: {c['bytes'] / 1e6:.1f} MB, {c['total_rows']} rows in all tables (integrity OK)")
    for w in stats["warnings"]:
        print(f"  warning: {w}")
    print(f"Files in {out}. Load into the LOCAL D1 with: npm run d1:load:local")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
