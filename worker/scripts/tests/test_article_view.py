"""Tests for the article view in export_d1.py (README, "Article view").

All text is made up: generic Telugu sentences about a farmer, a tree and a
river, with no person's name. Run from worker/:

    python3 -m unittest discover -s scripts/tests -q
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import export_d1 as x  # noqa: E402
from test_export_d1 import make_source  # noqa: E402

PROSE = ("ఒక ఊరిలో ఒక రైతు ఉండేవాడు. అతను ప్రతిరోజూ పొలానికి వెళ్ళి పని చేసేవాడు. "
         "వర్షం వచ్చినప్పుడు అతను చాలా సంతోషించేవాడు. పంట బాగా పండింది. ")
TREE = ("నది ఒడ్డున ఒక పెద్ద చెట్టు ఉండేది. ఆ చెట్టు మీద పక్షులు గూళ్ళు కట్టుకున్నాయి. "
        "ప్రతి ఉదయం పక్షులు పాటలు పాడేవి. అందరూ ఆ పాటలు విని ఆనందించేవారు. ")


def lines(text: str, width: int = 60) -> str:
    """Text broken into printed lines of about `width` characters, at spaces."""
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    out.append(line)
    return "\n".join(out)


class Headings(unittest.TestCase):
    def test_title_at_the_top_or_on_a_heading_line(self):
        self.assertEqual(x.find_heading("రైతు కథ", "రైతు కథ\n" + PROSE), (0, 0, True))
        body = lines(TREE * 3) + "\nరైతు కథ\n" + PROSE
        found = x.find_heading("రైతు కథ", body)
        self.assertIsNotNone(found)
        self.assertEqual(body[found[0]:].split("\n")[0], "రైతు కథ")
        self.assertFalse(found[2])

    def test_folded_and_fuzzy_headings(self):
        # vowel length folded; one letter off on a heading line of its own
        self.assertIsNotNone(x.find_heading("సంక్రాంతి సంబరం", lines(TREE * 3) + "\nసంక్రాంతి సంభరం\n" + PROSE))
        self.assertIsNotNone(x.find_heading("రైతూ కథ", "రైతు కథ\n" + PROSE))
        self.assertIsNone(x.find_heading("పడవ ప్రయాణం", "రైతు కథ\n" + PROSE))

    def test_short_titles_must_stand_alone(self):
        self.assertIsNotNone(x.find_heading("దయ", lines(TREE * 3) + "\nదయ\n" + PROSE))
        self.assertIsNone(x.find_heading("దయ", lines(TREE * 3) + "\nదయతో చూడాలి అని చెప్పారు.\n"))


class Garbles(unittest.TestCase):
    def test_decoding_slips(self):
        self.assertEqual(x.garbles(PROSE), 0)
        self.assertEqual(x.garbles("EAMCETలో చేరాడు."), 0)  # a loanword run
        self.assertEqual(x.garbles("రా\u00c0మ"), 1)  # a leftover glyph byte
        self.assertEqual(x.garbles("కర్ర్ర్ర"), 1)  # a tripled consonant
        self.assertEqual(x.garbles("ఆట \u0c3eడాడు"), 1)  # a vowel sign without its consonant
        self.assertEqual(x.garbles("ర\ue001మ"), 1)  # private use


class Paragraphs(unittest.TestCase):
    def test_lines_join_and_cut_words_rejoin(self):
        words = {"పొలానికి"}
        first = "వర్షం వచ్చినప్పుడు అతను చాలా సంతోషించేవాడు. అతను ప్రతిరోజూ పొలా"  # a long printed line
        paras, check = x.paragraphs(f"రైతు కథ\n{first}\nనికి వెళ్ళాడు.\nపని చేశాడు.", "రైతు కథ", words)
        self.assertEqual(paras, [first + "నికి వెళ్ళాడు. పని చేశాడు."])
        # the check text puts each joined line break back; a rejoined word stays whole
        self.assertEqual(check, first + "నికి వెళ్ళాడు.\nపని చేశాడు.")
        # a vowel sign opening the next line always glues
        paras, _ = x.paragraphs(first + "\nనికి వెళ్ళి ఆటలు ఆడుకుంటున్నార\nు పిల్లలు.", None, set())
        self.assertEqual(paras, [first + " నికి వెళ్ళి ఆటలు ఆడుకుంటున్నారు పిల్లలు."])

    def test_verse_lists_furniture_and_running_heads(self):
        body = ("బాలవికాస్ పత్రిక\nచెట్టు నీడ\nపక్షి పాట\nనది నీరు\nపొలం పంట\n\n"
                "1. మొదటి ప్రశ్న ఏమిటి?\n2. రెండవ ప్రశ్న ఏమిటి?\n\n12\nజనవరి 2003\nV\n")
        paras, _ = x.paragraphs(body, None, set(), {"బాలవికాస్ పత్రిక"})
        self.assertEqual(paras, ["చెట్టు నీడ\nపక్షి పాట\nనది నీరు\nపొలం పంట",
                                 "1. మొదటి ప్రశ్న ఏమిటి?\n2. రెండవ ప్రశ్న ఏమిటి?"])

    def test_running_lines(self):
        bodies = [f"బాలవికాస్ పత్రిక\n{PROSE}{i}" for i in range(4)] + [TREE + str(i) for i in range(8)]
        self.assertEqual(x.running_lines(bodies), {"బాలవికాస్ పత్రిక"})
        self.assertEqual(x.running_lines(bodies[:2] + bodies[4:]), set())  # on 2 pieces only

    def test_how_a_text_ends(self):
        self.assertTrue(x.ends_closed([PROSE.strip()]))
        self.assertTrue(x.ends_closed(["కథ ముగిసింది", "- సంపాదకులు"]))
        self.assertTrue(x.ends_closed(["చెట్టు నీడ\nపక్షి పాట\nనది నీరు"]))
        self.assertFalse(x.ends_closed([PROSE + "అప్పుడు అతను"]))
        self.assertFalse(x.ends_closed([]))


def piece(article_id: str, title: str, start: int, end: int, body: str) -> tuple:
    return (article_id, title, start, end, body)


class Cutting(unittest.TestCase):
    def items(self, arts):
        return {a[0]: ((a[1],), a[4], False) for a in arts}

    def test_pieces_on_one_page_are_cut_at_each_others_heading(self):
        shared = "మొదటి కథ\n" + lines(PROSE) + "\n\nరెండవ కథ\n" + lines(TREE)
        arts = [piece("01_a", "మొదటి కథ", 2, 2, shared), piece("02_b", "రెండవ కథ", 2, 2, shared)]
        segs = x.segments(arts)
        self.assertEqual(segs["01_a"].group, ("01_a", "02_b"))
        items = self.items(arts)
        a, _ = x.piece_text("01_a", segs["01_a"], items)
        b, _ = x.piece_text("02_b", segs["02_b"], items)
        self.assertTrue(a.startswith("మొదటి కథ") and "రెండవ" not in a)
        self.assertTrue(b.startswith("రెండవ కథ") and "రైతు" not in b)
        # one heading not found: neither is cut
        arts[1] = piece("02_b", "పడవ ప్రయాణం", 2, 2, shared)
        segs = x.segments(arts)
        self.assertEqual(x.piece_text("01_a", segs["01_a"], self.items(arts)), (None, "shared_pages"))

    def test_a_tail_on_the_next_page_is_not_shown(self):
        arts = [piece("01_a", "మొదటి కథ", 2, 2, "మొదటి కథ\n" + lines(PROSE + "అప్పుడు అతను")),
                piece("02_b", "రెండవ కథ", 3, 3, lines("ఇంటికి వెళ్ళాడు. " + PROSE) + "\nరెండవ కథ\n" + lines(TREE))]
        segs = x.segments(arts)
        self.assertTrue(segs["01_a"].spills)
        self.assertEqual(x.piece_text("01_a", segs["01_a"], self.items(arts)), (None, "runs_on"))
        text, check = x.piece_text("02_b", segs["02_b"], self.items(arts))
        self.assertIsNone(check)
        self.assertTrue(text.startswith("రెండవ కథ"))
        # the piece before stops mid-sentence: the next one may hold its tail
        self.assertEqual(x.continued_into(arts, segs, set(), set()), {"02_b"})

    def test_no_heading(self):
        arts = [piece("01_a", "పడవ ప్రయాణం", 2, 2, lines(PROSE))]
        self.assertEqual(x.piece_text("01_a", x.segments(arts)["01_a"], self.items(arts)), (None, "no_heading"))


class Reasons(unittest.TestCase):
    def view(self, body=None, **kw):
        body = body if body is not None else "రైతు కథ\n" + lines(PROSE * 2)
        args = dict(article_id="01_a", kind=None, status="indexed-good", flags=set(), body=body, text=body,
                    cut_check=None, title="రైతు కథ", source_text=body, words=set(), stats=x.new_view_stats())
        args.update(kw)
        return x.article_view(**args)

    def test_a_clean_piece_is_shown(self):
        reason, checks, paras, check = self.view()
        self.assertEqual((reason, checks), (None, []))
        self.assertEqual(len(paras), 1)
        self.assertNotIn("రైతు కథ\n", paras[0])
        self.assertTrue(check)

    def test_each_rule(self):
        self.assertEqual(self.view(article_id="00_front_matter")[0], "withheld")
        self.assertEqual(self.view(kind="child")[0], "withheld")
        self.assertEqual(self.view(status="indexed-degraded")[:2], ("low_quality", ["edition_degraded"]))
        self.assertEqual(self.view(status=None)[1], ["no_quality_report"])
        self.assertEqual(self.view(status="missing")[1], ["edition_not_in_report"])
        self.assertEqual(self.view(flags={"unmapped_glyph"})[1], ["needs_review"])
        self.assertEqual(self.view(cut_check="runs_on")[1], ["runs_on"])
        self.assertEqual(self.view(continued=True)[1], ["continued_inside"])
        self.assertEqual(self.view(body="రైతు కథ\nపంట పండింది.")[:2], ("no_text", ["short"]))
        self.assertEqual(self.view(body="రైతు కథ\n" + lines(PROSE * 2) + "అప్పుడు")[1], ["ends_open"])
        garbled = "రైతు కథ\n" + lines(PROSE.replace("రైతు", "రా\u00c0తు", 2) * 2)
        self.assertEqual(self.view(body=garbled)[1], ["garbled"])
        answers = "రైతు కథ\n" + lines(PROSE * 2) + "\n\nజవాబులు 13వ పేజిలో\n\n" + lines(TREE)
        self.assertEqual(self.view(body=answers)[1], ["other_answers"])
        notice = "రైతు కథ\n" + lines(PROSE * 2) + "\n\nచందాదారులకు సూచన: పత్రిక అందుతుంది."
        self.assertEqual(self.view(body=notice)[1], ["magazine_notice"])
        # the scrub took out too much, or blanked too many names
        kept = "రైతు కథ\n" + lines(PROSE * 2)
        self.assertEqual(self.view(body=kept, text=kept, source_text=kept + lines(TREE * 3))[:2],
                         ("withheld", ["scrub_dropped"]))
        blanked = kept.replace("రైతు", x.BLANK).replace("పంట", x.BLANK) + x.BLANK * 2
        self.assertIn("scrub_blanked", self.view(body=blanked, text=blanked, source_text=kept)[1])
        # withheld wins over the others
        self.assertEqual(self.view(kind="protected", status="indexed-degraded")[0], "withheld")


class ArticleViewEndToEnd(unittest.TestCase):
    """The export writes article_view and articles.readable."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="export-d1-view-"))
        self.db = self.tmp / "src.db"
        running = "బాలవికాస్ పత్రిక\n"
        shared = "మొదటి కథ\n" + lines(TREE * 2) + "\n\nరెండవ కథ\n" + lines(PROSE * 2)
        articles = [
            {"id": "00_front_matter", "edition": "2007-01", "title": "Edition front matter", "start": 1,
             "body": "విషయసూచిక\nరైతు కథ 2\n"},
            {"id": "01_farmer", "edition": "2007-01", "title": "రైతు కథ", "start": 2,
             "body": running + "రైతు కథ\n" + lines(PROSE * 3) + "\n2\n"},
            {"id": "02_verse", "edition": "2007-01", "title": "మంచి మాట", "start": 3,
             "body": running + "మంచి మాట\nచెట్టు నీడ చల్లన\nపక్షి పాట తియ్యన\nనది నీరు తీయన\nపొలం పంట పచ్చన\n\n"
                     + lines(TREE * 2) + "\n"},
            {"id": "03_drawing", "edition": "2007-01", "title": "బొమ్మ", "start": 4,
             "body": running + "బొమ్మ\nరంగులు వేయండి.\n"},
            {"id": "04_half", "edition": "2007-01", "title": "సగం కథ", "start": 5,
             "body": "సగం కథ\n" + lines(PROSE * 3 + "అప్పుడు అతను") + "\n"},
            {"id": "05_after", "edition": "2007-01", "title": "తరువాతి కథ", "start": 6,
             "body": "తరువాతి కథ\n" + lines(TREE * 3) + "\n"},
            {"id": "06_one", "edition": "2007-01", "title": "మొదటి కథ", "start": 7, "body": shared},
            {"id": "07_two", "edition": "2007-01", "title": "రెండవ కథ", "start": 7, "body": shared},
            {"id": "01_essay", "edition": "2007-02", "title": "వ్యాసం", "start": 2,
             "body": "వ్యాసం\n" + lines(TREE * 3) + "\n"},
        ]
        make_source(self.db, articles)
        self.report = self.tmp / "quality_report.json"
        self.report.write_text(json.dumps({"editions": [
            {"edition_id": "2007-01", "status": "indexed-good"},
            {"edition_id": "2007-02", "status": "indexed-degraded"},
        ]}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_export(self, *extra: str) -> tuple[dict, sqlite3.Connection]:
        out = self.tmp / "out"
        check = self.tmp / "check.sqlite"
        args = [str(self.db), "--out", str(out), "--no-issues-json", "--search-repo", "", "--check-db", str(check),
                "--no-sweep", *extra]
        stdout = sys.stdout
        try:
            sys.stdout = open("/dev/null", "w")
            self.assertEqual(x.main(args), 0)
        finally:
            sys.stdout.close()
            sys.stdout = stdout
        return json.loads((out / "manifest.json").read_text(encoding="utf-8")), sqlite3.connect(check)

    def test_views(self):
        manifest, conn = self.run_export("--quality-report", str(self.report))
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT id, edition_id, page, page_end, title, readable, reason, paragraphs FROM article_view")}
        self.assertEqual(len(rows), 9)
        ids = {r[0]: r[1] for r in conn.execute("SELECT article_id, readable FROM articles")}
        self.assertEqual(ids, {k: v[4] for k, v in rows.items()})  # articles.readable mirrors the view

        state = {k: (v[4], v[5]) for k, v in rows.items()}
        self.assertEqual(state, {
            "2007-01-a01": (0, "withheld"),  # front matter
            "2007-01-a02": (1, None),
            "2007-01-a03": (1, None),
            "2007-01-a04": (0, "no_text"),
            "2007-01-a05": (0, "low_quality"),  # stops mid-sentence
            "2007-01-a06": (0, "low_quality"),  # may hold the tail of the piece before
            "2007-01-a07": (1, None),
            "2007-01-a08": (1, None),
            "2007-02-a01": (0, "low_quality"),  # degraded edition
        })
        farmer = json.loads(rows["2007-01-a02"][6])
        self.assertEqual(rows["2007-01-a02"][:4], ("2007-01", 2, 2, "రైతు కథ"))
        self.assertEqual(len(farmer), 1)
        self.assertTrue(farmer[0].startswith("ఒక ఊరిలో") and farmer[0].endswith("పండింది."))
        self.assertNotIn("బాలవికాస్ పత్రిక", farmer[0])  # a running head
        verse = json.loads(rows["2007-01-a03"][6])
        self.assertEqual(verse[0], "చెట్టు నీడ చల్లన\nపక్షి పాట తియ్యన\nనది నీరు తీయన\nపొలం పంట పచ్చన")
        one, two = json.loads(rows["2007-01-a07"][6]), json.loads(rows["2007-01-a08"][6])
        self.assertTrue(one[0].startswith("నది ఒడ్డున") and "రైతు" not in "".join(one))
        self.assertTrue(two[0].startswith("ఒక ఊరిలో") and "చెట్టు" not in "".join(two))
        for k, v in rows.items():
            self.assertEqual(v[6] is not None, v[4] == 1, k)

        stats = manifest["article_view"]
        self.assertEqual(stats["reasons"], {"readable": 4, "withheld": 1, "low_quality": 3, "no_text": 1})
        self.assertEqual(stats["checks"]["continued_inside"], 1)
        self.assertEqual(manifest["meta"]["readable"], "4")
        residual = manifest["privacy"]["residual"]
        self.assertNotIn("withheld_view_text", residual)  # names shown: no piece is withheld for its byline
        self.assertEqual(residual["view_contact_details"], 0)

    def test_no_quality_report_shows_nothing(self):
        manifest, conn = self.run_export()
        self.assertEqual(conn.execute("SELECT count(*) FROM article_view WHERE readable = 1").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT count(*) FROM articles WHERE readable = 1").fetchone()[0], 0)
        self.assertTrue(any("quality_report" in w for w in manifest["warnings"]))
        reasons = dict(conn.execute("SELECT reason, count(*) FROM article_view GROUP BY reason"))
        self.assertEqual(reasons.get("low_quality"), 7)  # all but the front matter and the short piece


class SweepReadsTheView(unittest.TestCase):
    def test_export_docs_include_article_view_texts(self):
        import privacy_sweep as sw

        db = sqlite3.connect(":memory:")
        db.executescript(
            "CREATE TABLE articles (id INT, article_id TEXT, title TEXT, series TEXT, body TEXT, credit_names TEXT);"
            "CREATE TABLE catalog (article_ref INT, edition_id TEXT, text TEXT);"
        )
        self.assertEqual(sw.view_rows(db), [])  # an older export: no article_view
        db.executescript(
            "CREATE TABLE article_view (id TEXT, title TEXT, series_name TEXT, series_gloss TEXT,"
            " credit_names TEXT, paragraphs TEXT);"
        )
        db.execute("INSERT INTO article_view VALUES ('2007-01-a02', 'రైతు కథ', 'కథలు', 'Stories', NULL, ?)",
                   (json.dumps(["ఒక ఊరిలో.", "చెట్టు నీడ\nపక్షి పాట"], ensure_ascii=False),))
        texts = [t for aid, t in sw.export_docs(db) if aid == "2007-01-a02"]
        self.assertIn("ఒక ఊరిలో.\n\nచెట్టు నీడ\nపక్షి పాట", texts)
        self.assertIn("కథలు", texts)
        self.assertEqual(sw.view_text("not json"), "not json")


if __name__ == "__main__":
    unittest.main()
