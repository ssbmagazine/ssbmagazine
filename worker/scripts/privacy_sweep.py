#!/usr/bin/env python3
"""Independent privacy sweep of a D1 export (worker/.d1-export).

export_d1.py scrubs names with its own rules and checks its own work. This
script checks the result a second way, with its own reference sets and its
own patterns, and shares no code with the exporter. It loads the export's
01_tables.sql and 02_data.sql into an in-memory SQLite database and looks
in every exported text (titles, series, bodies, credit names, catalogue
entries, and the article view's titles, series and paragraphs) for:

  child_names     names the catalogue review lists with child markers
                  (catalogue/out/authors_review.csv, local only), outside
                  an adult's context ("శ్రీమతి <name>", "<name> గారు")
  local_names     uncleared adults (catalogue/authors.local.json, local
                  only): any two neighbouring words of a name or alias,
                  compared with vowel length, ఱ/ర and joiners folded; and
                  near misses (one letter apart, folded) of a name word
                  after initials or before the person's place
  marker_pairs    two rare words that stand before a child marker in the
                  source ("<name> <name>, 7వ తరగతి", "B.V. student")
  marker_lines    short exported lines that still read as a child's
                  byline (a class or "B.V. student" next to a rare word)
  child_named     a word left before "అనే <child>" ("<name> అనే అబ్బాయి",
                  "... అనే విద్యార్థికి"): a rare one anywhere, any one in
                  a Balvikas guru's or parent's account
  kin_named       a rare word right after a writer's own child or
                  relative, bracketed or ending at a comma or full stop
                  ("మా అమ్మాయి <name>.", "మా పిల్లలు (<name>, ...")
  child_lists     a list of rare words closed by "మొదలైన ... పిల్లలు"
                  (the closer a word of its own: not "అటువంటి")
  parent_pieces   a piece signed by a parent ("<name>, పేరెంట్, <town>",
                  read in the source) whose text is exported (body or
                  article view paragraphs)
  bylines         a name from the catalogue's review list (people it does
                  not name, catalogue/out/authors_review.csv; not its
                  committees, trusts and the Guru mantra) where a byline
                  stands: a short line, or the end of a line after a wide
                  gap or " - ", with little else on it
  prize_titles    a short line with a prize and a quoted title ("మొదటి
                  బహుమతి “<title>” ..."): competition entries' titles
  contacts        e-mail addresses, phone and bank numbers, bank labels,
                  and long numbers that stand next to a phone or bank
                  label in the source

It writes sweep.json next to the export: the export's data_version, the
SHA-256 of 02_data.sql, how large each reference set was, the number of
findings of each kind and the article ids (never the text or the names).
load-d1.mjs refuses a remote load unless sweep.json matches the export,
was made with the uncleared-adults list, and has no findings.

Usage:
  python3 scripts/privacy_sweep.py <path to ssbm_archive.db> [--dir .d1-export]
      [--search-repo ../../ssbm-extraction-index-search] [--local-authors PATH]
      [--review-csv PATH]

Exit status: 0 when nothing was found, 1 when something was (or on error).
Standard library only; runs on Python 3.9+.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

WORKER = Path(__file__).resolve().parent.parent
DEFAULT_DIR = WORKER / ".d1-export"
DEFAULT_SEARCH_REPO = WORKER.parent.parent / "ssbm-extraction-index-search"

TOKEN_RE = re.compile(r"[\u0c00-\u0c7f]+|[A-Za-z]+")
# A word in more source articles than this is a common word.
COMMON = 40
# A word in at most this many source articles is rare enough to be a name.
RARE = 3
SHORT_LINE = 80
ADULT_BEFORE = {"శ్రీమతి", "శ్రీ", "డా", "డాక్టర్", "ప్రొఫెసర్", "Sri", "Shri", "Smt", "Dr", "Mrs", "Mr", "Prof"}
ADULT_AFTER = re.compile(r"^గార(?:ు|ి|ికి|ిని|ితో|ూ)$")
HONORIFIC_RE = re.compile(
    r"^(?:శ్రీమతి|శ్రీ|డా\s*॥|డా\.|డాక్టర్|కుమారి|చి\s*॥|ప్రొ\s*॥|ప్రొఫెసర్|Sri|Smt\.?|Dr\.?|Kumari)\s*"
)
CHILD_MARKER_RE = re.compile(
    r"\d{1,2}\s*\.?\s*(?:వ|వ\.)?\s*తరగతి|\d{1,2}\s*(?:st|nd|rd|th)?\s*class\b"
    r"|B\.?\s*V\.?\s*student|బాలవికాస్\s*విద్యార్[థధ]ి|\(\s*(?:1[0-7]|[1-9])\s*సం",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+\s?@\s?[A-Za-z0-9\-]+(?:\s?\.\s?[A-Za-z]{2,})+")
UPI_RE = re.compile(r"\b[A-Za-z0-9.\-_]{3,}@(?:ok[a-z]+|ybl|paytm|upi|axl|ibl|sbi|apl)\b", re.IGNORECASE)
MOBILE_RE = re.compile(r"(?<![\d])(?:\+?91[\s\-]?)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)")
LANDLINE_RE = re.compile(r"(?<![\d])0\d{2,4}[\s\-]\d{6,8}(?!\d)")
IFSC_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])")
BANK_LABEL_RE = re.compile(
    r"Name\s*of\s*(?:the\s*)?Bank|Branch\s*(?:Name|Code)|Account\s*(?:No|Number|Holder)|A/c\.?\s*(?:No|Holder)"
    r"|ఖాతా\s*(?:నెం|నంబరు|సంఖ్య)|అకౌంట్",
    re.IGNORECASE,
)
CONTACT_LABEL_RE = re.compile(
    r"ఫోన్|ఫోను|సెల్|మొబైల్|phone|ph\.|tel|cell|mobile|whats\s?app|ఖాతా|అకౌంట్|A/c|Account|IFSC|బ్యాంక్|బ్యాంకు",
    re.IGNORECASE,
)
LONG_DIGITS_RE = re.compile(r"\d[\d \-]{4,}\d")
# Words before a school's name are not a child's name ("<name> <name> స్కూలు").
SCHOOL_WORDS = {"స్కూలు", "స్కూల్", "పాఠశాల", "పాఠశాలలో", "విద్యాలయం", "విద్యాలయ", "కళాశాల", "School", "school",
                "College", "college", "Vidyalaya"}


def norm(text: str | None) -> str:
    text = unicodedata.normalize("NFC", text or "")
    return text.replace("\u200c", "").replace("\u200d", "").replace("\u00a0", " ")


# Long and short vowels, and ఱ/ర, folded together: a name spelt "<name>" and
# with a long vowel is one name here.
FOLDS = {"\u0c3e": "", "\u0c40": "\u0c3f", "\u0c42": "\u0c41", "\u0c47": "\u0c46", "\u0c4b": "\u0c4a",
         "\u0c06": "\u0c05", "\u0c08": "\u0c07", "\u0c0a": "\u0c09", "\u0c0f": "\u0c0e", "\u0c13": "\u0c12",
         "\u0c31": "\u0c30"}


def folded(word: str) -> str:
    return "".join(FOLDS.get(ch, ch) for ch in word)


def one_apart(a: str, b: str) -> bool:
    """At most one letter added, dropped or changed."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) < len(b):
        a, b = b, a
    for i in range(len(b)):
        if a[i] != b[i]:
            return a[i + 1:] == b[i + 1:] if len(a) == len(b) else a[i + 1:] == b[i:]
    return True


def tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(norm(text))


def code_points(word: str) -> int:
    return len(word)


def digits_only(text: str) -> str:
    return re.sub(r"\D", "", text)


class Corpus:
    """The exported texts as token streams, with a word-pair index (of
    folded words with fold=True)."""

    def __init__(self, docs: list[tuple[str, str]], fold: bool = False):
        self.docs = docs  # (article or edition id, text)
        self.toks = [[folded(t) for t in tokens(text)] if fold else tokens(text) for _, text in docs]
        self.pairs: dict[tuple[str, str], list[tuple[int, int]]] = collections.defaultdict(list)
        for d, toks in enumerate(self.toks):
            for i in range(len(toks) - 1):
                self.pairs[(toks[i], toks[i + 1])].append((d, i))

    def adult_context(self, d: int, i: int, n: int) -> bool:
        toks = self.toks[d]
        before = toks[i - 1] if i > 0 else ""
        after = toks[i + n] if i + n < len(toks) else ""
        return before in ADULT_BEFORE or bool(ADULT_AFTER.match(after))

    def find(self, words: tuple[str, ...], adults_ok: bool) -> set[str]:
        """Ids of the docs where words occur in a row (outside an adult's
        context when adults_ok)."""
        found = set()
        for d, i in self.pairs.get(words[:2], ()):
            if tuple(self.toks[d][i:i + len(words)]) != words:
                continue
            if adults_ok and self.adult_context(d, i, len(words)):
                continue
            found.add(self.docs[d][0])
        return found


def load_export(export_dir: Path) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    for name in ("01_tables.sql", "02_data.sql"):
        db.executescript((export_dir / name).read_text(encoding="utf-8"))
    return db


def export_docs(db: sqlite3.Connection) -> list[tuple[str, str]]:
    docs = []
    for aid, title, series, body, names in db.execute(
        "SELECT article_id, title, coalesce(series, ''), body, coalesce(credit_names, '') FROM articles"
    ):
        docs += [(aid, title), (aid, series), (aid, body), (aid, names)]
    for ref, eid, text in db.execute(
        "SELECT (SELECT article_id FROM articles a WHERE a.id = c.article_ref), c.edition_id, c.text FROM catalog c"
    ):
        docs.append((ref or eid, text))
    for aid, title, series, gloss, names, paragraphs in view_rows(db):
        docs += [(aid, title or ""), (aid, series or ""), (aid, gloss or ""), (aid, names or ""),
                 (aid, view_text(paragraphs))]
    return docs


def view_rows(db: sqlite3.Connection) -> list[tuple]:
    """The article view's rows (article_view; none in an older export)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'article_view'").fetchone():
        return []
    return db.execute(
        "SELECT id, title, series_name, series_gloss, credit_names, paragraphs FROM article_view"
    ).fetchall()


def view_text(paragraphs: str | None) -> str:
    """The article view's paragraphs (a JSON list) as one text; anything
    that is not a list of strings is swept as it is."""
    if not paragraphs:
        return ""
    try:
        items = json.loads(paragraphs)
    except ValueError:
        return paragraphs
    if not isinstance(items, list):
        return paragraphs
    return "\n\n".join(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False) for p in items)


def word_articles(source: sqlite3.Connection) -> collections.Counter:
    df: collections.Counter = collections.Counter()
    for (body,) in source.execute("SELECT body FROM articles"):
        df.update(set(tokens(body)))
    return df


def strip_honorifics(name: str) -> str:
    name = norm(name).strip(" .,-–")
    prev = None
    while prev != name:
        prev = name
        name = HONORIFIC_RE.sub("", name).strip(" .,-–")
    return re.sub(r"\s*గారు$", "", name)


def name_like(seq: tuple[str, ...], df: collections.Counter) -> bool:
    """Words that read as a person's name rather than a phrase: one of them
    rare (in at most RARE source articles), or none of them common.
    ("సత్యసాయి <word>" and "<word> సమితి" are names of groups.)"""
    counts = [df.get(w, 0) for w in seq if code_points(w) >= 2]
    return bool(counts) and any(code_points(w) >= 3 for w in seq) and (min(counts) <= RARE or max(counts) <= COMMON)


def name_sequences(name: str, df: collections.Counter) -> set[tuple[str, ...]]:
    """The whole name and each pair of neighbouring words that read as a name."""
    toks = tuple(tokens(strip_honorifics(name)))
    out = set()
    if len(toks) >= 2:
        out.add(toks)
    out.update(zip(toks, toks[1:]))
    return {s for s in out if name_like(s, df)}


def serial_words(catalogue: Path | None) -> set[str]:
    if not catalogue or not catalogue.is_file():
        return set()
    data = json.loads(catalogue.read_text(encoding="utf-8"))
    words = set()
    for author in data.get("authors", []):
        names = [author.get("name") or ""]
        for alias in author.get("aliases") or []:
            names.append(alias.get("name", "") if isinstance(alias, dict) else str(alias))
        for name in names:
            words.update(tokens(strip_honorifics(name)))
    return words


def review_children(path: Path | None, df: collections.Counter, serial: set[str]) -> set[tuple[str, ...]]:
    if not path or not path.is_file():
        return set()
    out = set()
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            child = row.get("child_markers") not in ("", "0", None) or (row.get("why_not_published") or "").startswith(
                "appears in a protected"
            )
            if not child:
                continue
            names = [row.get("name") or ""] + [v for v in re.split(r"\s*[|;]\s*", row.get("name_variants") or "") if v]
            for name in names:
                for seq in name_sequences(name, df):
                    if not all(w in serial for w in seq):
                        out.add(seq)
    return out


def local_names(path: Path | None, df: collections.Counter) -> set[tuple[str, ...]] | None:
    """Folded word sequences of uncleared adults' names (see folded)."""
    people = local_people(path)
    if people is None:
        return None
    out = set()
    for names, _ in people:
        for name in names:
            toks = tuple(folded(t) for t in tokens(strip_honorifics(name)))
            if len(toks) >= 2:
                out.add(toks)
            out.update((a, b) for a, b in zip(toks, toks[1:]) if code_points(a) >= 2 and code_points(b) >= 2)
    return out


def local_people(path: Path | None) -> list[tuple[list[str], str]] | None:
    """(names and aliases, place) of each uncleared adult, or None without the file."""
    if not path or not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    authors = data.get("authors") if isinstance(data, dict) else data
    out = []
    for author in authors or []:
        if not isinstance(author, dict):
            continue
        names = [author.get("name") or ""]
        for alias in author.get("aliases") or []:
            names.append(alias.get("name", "") if isinstance(alias, dict) else str(alias))
        out.append(([n for n in names if n], author.get("place") or ""))
    return out


NEAR_MIN = 5
INITIAL_WORD_RE = re.compile(r"(?:^|[^\u0c00-\u0c7fA-Za-z])(?:[\u0c00-\u0c7f]{1,4}|[A-Z])\s*\.\s*([\u0c00-\u0c7f]{3,})")
WORD_PLACE_RE = re.compile(r"([\u0c00-\u0c7f]{3,})\s*[,(]\s*([\u0c00-\u0c7f]{2,})")


def local_near_misses(text: str, people: list[tuple[list[str], str]]) -> bool:
    """A word one letter from an uncleared adult's name word (folded), after
    initials or before their place."""
    for names, place in people:
        words = {folded(t) for n in names for t in tokens(strip_honorifics(n)) if code_points(t) >= NEAR_MIN}
        places = {folded(t) for t in tokens(place) if code_points(t) >= 3}
        if not words:
            continue
        for m in INITIAL_WORD_RE.finditer(text):
            if any(one_apart(folded(m.group(1)), w) for w in words):
                return True
        for m in WORD_PLACE_RE.finditer(text):
            if folded(m.group(2)) in places and any(one_apart(folded(m.group(1)), w) for w in words):
                return True
    return False


# Children named in running text, found independently of the exporter.
KID_RE = (r"(?:అబ్బాయి|అమ్మాయి|పాప|బాబు|పిల్లవాడు|పిల్లవాడి|పిల్లలు|పిల్ల|చిన్నారి|చిన్నారు|బాలిక|బాలుడు|కుర్రవాడు"
          r"|కుర్రాడు|విద్యార్థి|విద్యార్ధి|విద్యార్థు|విద్యార్ధు|బిడ్డ|మనవడు|మనవరాలు)")
ANE_RE = re.compile(r"([\u0c00-\u0c7f]{2,})[’”\"']?\s*(?:అనే|అన్న)\s+(?:ఒక\s+|ఒకే\s+|మా\s+|మన\s+)?" + KID_RE)
REAL_RE = re.compile(r"బాలవికాస|బాల\s*వికాస|గురువు|తల్లిదండ్రులు|తల్లితండ్రులు|పేరెంట్|మా\s*పిల్లల|మా\s*క్లాసు|నా\s*క్లాసు")
# "మా చెల్లెలు <name>," / "మా పిల్లలు (<name>": the kin word ends there
# ("పాపాలు", sins, is not "పాప"), and the name is bracketed or ends at a
# comma, full stop or bracket (a story's "తన పిల్లలు <verb>" is not one).
# Someone else's (వాళ్ళ, వారి, తన) only bracketed or in a list: a myth's
# "వారి కుమారుడు <name>." is not a child of the writer's.
KIN_SWEEP_RE = re.compile(
    r"(?:^|[^\u0c00-\u0c7f])(?P<whose>మా|నా|వాళ్ళ|వాళ్ల|వారి|తన)\s+(?:పిల్లలు|చెల్లెలు|చెల్లి|తమ్ముడు|కూతురు|కూతుర్లు"
    r"|కుమార్తె|కుమారుడు|కొడుకు|అమ్మాయి|అబ్బాయి|బాబు|పాప|మనవడు|మనవరాలు)(?![\u0c00-\u0c7f])\s*"
    r"(?:ఇద్దరు|ముగ్గురు)?\s*(\(?)\s*([\u0c00-\u0c7f]{3,})(?:\s+([\u0c00-\u0c7f]{3,}))?\s*([,.)]?)"
)
VERBISH = ("ాడు", "ారు", "ింది", "ంది", "ుతూ", "తాడు", "తుంది", "తారు", "ాను", "ాము", "లేదు", "డం", "గా", "లో", "ము")
LIST_CLOSE_RE = re.compile(r"(?<![\u0c00-\u0c7f])(?:మొదలైన|మొదలగు|వంటి|తదితర)\s+(?:\S+\s+){0,2}?(?:పిల్లలు|విద్యార్థులు|చిన్నారులు|బాలలు)")
PARENT_PART_RE = re.compile(r"^(?:బాలవికాస్\s*)?(?:పేరెంట్|పేరెంట్స్|parents?)$", re.IGNORECASE)
PRIZE_TITLE_RE = re.compile(r"బహుమతి\S*\s*[:\-–ః]?\s*[“\"‘']")
TAIL_RE = re.compile(r"\S(?:\s{6,}|\s[-–—]\s)(\S.*)$")
STOP = {"సాయి", "బాబా", "స్వామి", "శ్రీ", "భగవాన్", "సత్యసాయి", "ఆ", "ఈ", "ఒక", "ఆమె", "అతను"}
# Committees and trusts on the review list are not people.
INSTITUTION = {"సమితి", "సమితులు", "సంస్థ", "సంస్థలు", "సంస్థల", "ట్రస్ట్", "మండలి", "సంఘం", "కేంద్రం", "విద్యాలయం",
               "పాఠశాల", "ఆశ్రమం", "ఆర్గనైజేషన్", "సేవాదళ్", "samithi", "samiti", "trust", "organisation",
               "organization"}
# Nor is the Guru mantra ("తస్మై శ్రీ గురవే నమః"), which the list holds once.
PRAYER = {"గురవే", "నమః", "గురవేనమః"}


def review_bylines(path: Path | None, serial: set[str]) -> dict[str, list[tuple[str, ...]]]:
    """Names (two or more words) of the people the catalogue lists for
    review and does not name, by their first word."""
    out: dict[str, list[tuple[str, ...]]] = collections.defaultdict(list)
    if not path or not path.is_file():
        return out
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("status") != "review":
                continue
            names = [row.get("name") or ""] + [v for v in re.split(r"\s*[|;]\s*", row.get("name_variants") or "") if v]
            for name in names:
                toks = tuple(tokens(strip_honorifics(re.split(r"[,(]", name)[0])))
                if len(toks) >= 2 and any(code_points(t) >= 3 for t in toks) and not all(t in serial for t in toks) \
                        and not any(t.lower().rstrip("s") in INSTITUTION or t.lower() in INSTITUTION for t in toks) \
                        and not any(t in PRAYER for t in toks) \
                        and toks not in out[toks[0]]:
                    out[toks[0]].append(toks)
    return out


def byline_hit(text: str, names: dict[str, list[tuple[str, ...]]]) -> bool:
    """A review-list name where a byline stands: a short line, or a line's
    tail after a wide gap or " - ", with at most 3 other words and no గారు."""
    for line in text.split("\n"):
        spots = [line] if len(line.strip()) <= 60 else []
        tail = TAIL_RE.search(line)
        if tail and len(tail.group(1).strip()) <= 50:
            spots.append(tail.group(1))
        for spot in spots:
            toks = tokens(spot)
            for i, t in enumerate(toks):
                for seq in names.get(t, ()):
                    if tuple(toks[i:i + len(seq)]) != seq:
                        continue
                    after = toks[i + len(seq)] if i + len(seq) < len(toks) else ""
                    if len(toks) - len(seq) <= 3 and not ADULT_AFTER.match(after):
                        return True
    return False


def export_ids(source: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """(edition, source article id) -> the export's public article id
    ("<edition>-aNN", numbered in the order of the source's FTS index)."""
    years = dict(source.execute("SELECT id, publish_year FROM editions"))
    try:
        order = {(e, a): r for r, e, a in source.execute("SELECT rowid, edition_id, article_id FROM articles_body_fts")}
    except sqlite3.OperationalError:
        order = {}
    rows = sorted(source.execute("SELECT rowid, edition_id, id FROM articles"),
                  key=lambda r: (years.get(r[1]) or 0, order.get((r[1], r[2]), 10 ** 12), r[0]))
    seen: collections.Counter = collections.Counter()
    out = {}
    for _, edition, article in rows:
        seen[edition] += 1
        out[(edition, article)] = "%s-a%02d" % (edition, seen[edition])
    return out


def parent_signed(source: sqlite3.Connection) -> set[tuple[str, str]]:
    """Pieces with a parent's byline: "<name>, పేరెంట్, <town>" in the index's
    bylines or on a short line among the first 10 or last 8 lines."""
    out = set()
    for edition, article, body, authors in source.execute("SELECT edition_id, id, body, authors_json FROM articles"):
        lines = [ln.strip() for ln in norm(body).split("\n") if ln.strip()]
        try:
            names = [a for a in json.loads(authors or "[]") if isinstance(a, str)]
        except ValueError:
            names = []
        for text in names + [ln for ln in lines[:10] + lines[-8:] if len(ln) <= 70]:
            parts = [p.strip(" .-–—:;()") for p in norm(text).split(",")]
            if len(parts) >= 2 and any(PARENT_PART_RE.match(p) for p in parts[1:]):
                out.add((edition, article))
                break
    return out


def marker_pairs(source: sqlite3.Connection, df: collections.Counter, serial: set[str]) -> set[tuple[str, str]]:
    """Pairs of rare words just before a child marker on a short source line."""
    out = set()
    for (body,) in source.execute("SELECT body FROM articles"):
        for line in norm(body).split("\n"):
            if len(line.strip()) > SHORT_LINE:
                continue
            m = CHILD_MARKER_RE.search(line)
            if not m:
                continue
            before = tokens(line[: m.start()])[-4:]
            if any(w in SCHOOL_WORDS for w in before):
                continue
            for a, b in zip(before, before[1:]):
                if all(code_points(w) >= 2 for w in (a, b)) and name_like((a, b), df) and max(df.get(w, 0) for w in (a, b)) <= COMMON \
                        and not (a in serial and b in serial):
                    out.add((a, b))
    return out


def contact_numbers(source: sqlite3.Connection) -> set[str]:
    """Numbers of six or more digits next to a phone or bank label in the source."""
    out = set()
    for (body,) in source.execute("SELECT body FROM articles"):
        text = norm(body)
        for m in CONTACT_LABEL_RE.finditer(text):
            for num in LONG_DIGITS_RE.finditer(text, m.end(), min(len(text), m.end() + 60)):
                digits = digits_only(num.group(0))
                if len(digits) >= 6:
                    out.add(digits)
    return out


def sweep(source_path: Path, export_dir: Path, local_path: Path | None, review_csv: Path | None,
          catalogue: Path | None) -> dict:
    source = sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)
    df = word_articles(source)
    serial = serial_words(catalogue)
    db = load_export(export_dir)
    corpus = Corpus(export_docs(db))
    articles: dict[str, set[str]] = collections.defaultdict(set)

    children = review_children(review_csv, df, serial)
    for seq in children:
        articles["child_names"] |= corpus.find(seq, adults_ok=True)
    local = local_names(local_path, df)
    people = local_people(local_path) or []
    if local:
        folded_corpus = Corpus(corpus.docs, fold=True)
        for seq in local:
            articles["local_names"] |= folded_corpus.find(seq, adults_ok=False)
    pairs = marker_pairs(source, df, serial)
    for seq in pairs:
        articles["marker_pairs"] |= corpus.find(seq, adults_ok=True)

    review_names = review_bylines(review_csv, serial)
    numbers = contact_numbers(source)
    for (doc_id, text), toks in zip(corpus.docs, corpus.toks):
        text = norm(text)
        if people and local_near_misses(text, people):
            articles["local_names"].add(doc_id)
        real = bool(REAL_RE.search(text))
        for m in ANE_RE.finditer(text):
            w = m.group(1)
            if w not in STOP and (real or df.get(w, 0) <= COMMON):
                articles["child_named"].add(doc_id)
        for m in KIN_SWEEP_RE.finditer(text):
            whose, bracket, w, w2, end = m.groups()
            own = whose in ("మా", "నా")
            if df.get(w, 0) <= RARE and not w.endswith(VERBISH) and w not in STOP \
                    and (bracket or (end if own else end == ",")) and not (w2 and w2.endswith(VERBISH)):
                articles["kin_named"].add(doc_id)
        for m in LIST_CLOSE_RE.finditer(text):
            before = text[max(0, m.start() - 160): m.start()]
            if before.count(",") >= 2 and any(df.get(w, 0) <= RARE for w in tokens(before) if code_points(w) >= 3):
                articles["child_lists"].add(doc_id)
        if review_names and byline_hit(text, review_names):
            articles["bylines"].add(doc_id)
        if EMAIL_RE.search(text) or UPI_RE.search(text) or MOBILE_RE.search(text) or LANDLINE_RE.search(text) \
                or IFSC_RE.search(text) or BANK_LABEL_RE.search(text):
            articles["contacts"].add(doc_id)
        elif numbers and any(digits_only(m.group(0)) in numbers for m in LONG_DIGITS_RE.finditer(text)
                             if len(digits_only(m.group(0))) >= 6):
            articles["contacts"].add(doc_id)
        for line in text.split("\n"):
            if len(line.strip()) <= 120 and PRIZE_TITLE_RE.search(line):
                articles["prize_titles"].add(doc_id)
            # a byline's shape: short, with a comma or bracket, or opening with a dash
            if len(line.strip()) <= 60 and CHILD_MARKER_RE.search(line) and re.search(r"[,(]|^\s*[-–—]", line) \
                    and any(code_points(w) >= 3 and df.get(w, 0) <= RARE for w in tokens(line)):
                articles["marker_lines"].add(doc_id)

    # Parent-signed pieces (read in the source) must be exported without their text.
    parents = parent_signed(source)
    if parents:
        ids = export_ids(source)
        bodies = dict(db.execute("SELECT article_id, body FROM articles"))
        shown = {row[0]: view_text(row[5]) for row in view_rows(db)}
        for key in parents:
            if (bodies.get(ids.get(key)) or "").strip() or shown.get(ids.get(key), "").strip():
                articles["parent_pieces"].add(ids[key])

    manifest_path = export_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    kinds = ("child_names", "local_names", "marker_pairs", "marker_lines", "child_named", "kin_named", "child_lists",
             "parent_pieces", "bylines", "prize_titles", "contacts")
    findings = {k: len(articles.get(k, ())) for k in kinds}
    return {
        "about": "Independent privacy sweep (scripts/privacy_sweep.py): counts and article ids only, never text.",
        "data_version": (manifest.get("meta") or {}).get("data_version"),
        "data_sha256": hashlib.sha256((export_dir / "02_data.sql").read_bytes()).hexdigest(),
        "reference": {
            "review_children": len(children) if review_csv and review_csv.is_file() else None,
            "local_names": None if local is None else len(local),
            "marker_pairs": len(pairs),
            "review_bylines": sum(len(v) for v in review_names.values()) if review_csv and review_csv.is_file() else None,
            "parent_pieces": len(parents),
            "contact_numbers": len(numbers),
        },
        "findings": findings,
        "articles": {k: sorted(articles[k]) for k in kinds if articles.get(k)},
        "ok": not any(findings.values()),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="path to ssbm_archive.db (read only)")
    ap.add_argument("--dir", default=str(DEFAULT_DIR), help="export directory (default worker/.d1-export)")
    ap.add_argument("--search-repo", default=str(DEFAULT_SEARCH_REPO),
                    help="ssbm-extraction-index-search checkout (for the catalogue files)")
    ap.add_argument("--local-authors", help="uncleared adults (default <search-repo>/catalogue/authors.local.json)")
    ap.add_argument("--review-csv", help="catalogue review list (default <search-repo>/catalogue/out/authors_review.csv)")
    ap.add_argument("--out", help="where to write the result (default <dir>/sweep.json)")
    args = ap.parse_args(argv)
    repo = Path(args.search_repo) if args.search_repo else None
    export_dir = Path(args.dir)
    if not (export_dir / "02_data.sql").is_file():
        print(f"privacy_sweep: no export in {export_dir}", file=sys.stderr)
        return 1
    local = Path(args.local_authors) if args.local_authors else (repo / "catalogue" / "authors.local.json" if repo else None)
    review = Path(args.review_csv) if args.review_csv else (repo / "catalogue" / "out" / "authors_review.csv" if repo else None)
    catalogue = repo / "catalogue" / "out" / "catalogue.json" if repo else None
    result = sweep(Path(args.source), export_dir, local, review, catalogue)
    out = Path(args.out) if args.out else export_dir / "sweep.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    ref = result["reference"]
    print(f"privacy sweep: reference sets: review children {ref['review_children']}, uncleared adults "
          f"{ref['local_names'] if ref['local_names'] is not None else 'MISSING'}, marker pairs {ref['marker_pairs']}, "
          f"review bylines {ref['review_bylines']}, parent pieces {ref['parent_pieces']}, "
          f"contact numbers {ref['contact_numbers']}")
    print("privacy sweep: findings (must be 0): "
          + ", ".join(f"{k.replace('_', ' ')} {n}" for k, n in result["findings"].items())
          + (f"; articles: {json.dumps(result['articles'])}" if result["articles"] else ""))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
