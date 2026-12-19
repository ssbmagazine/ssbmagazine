"""Tests for export_d1.py (privacy scrub, allowlist, credits) and load-d1.mjs.

Every name here is made up (ఝంపక, టుంకిరి, ఢంకిణి, ఫలానా: "so-and-so") and
every place is a generic word (నగరం "city", ఊరు "town"). Phone numbers and
addresses are built at run time from zeros and reserved example domains, so
none is written here. Run from worker/:

    python3 -m unittest discover -s scripts/tests -q
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import export_d1 as x  # noqa: E402


def kept(body: str, **kw) -> list[str]:
    """The non-empty lines byline_lines keeps."""
    drops = x.byline_lines(body, kw.pop("names", set()), **kw)
    out, _ = x.apply_edits(body, [(s, e, "") for s, e, _ in drops])
    return [line for line in out.split("\n") if line.strip()]


def reasons(body: str, **kw) -> list[str]:
    return [r for _, _, r in x.byline_lines(body, kw.pop("names", set()), **kw)]


# Made-up contact details (zeros, a reserved example domain), built at run time.
MOBILE = "9" + "0" * 4 + " " + "0" * 5
LANDLINE = "0" + "0" * 2 + "-" + "0" * 8
MAIL = "someone" + "@" + "example.org"

# A line in the middle of a piece, away from where bylines are printed.
MIDDLE = ("మొదటి పంక్తి ఇది.\nరెండవ పంక్తి ఇది.\nమూడవ పంక్తి ఇది.\n{}\n"
          "నాలుగవ పంక్తి ఇది.\nఐదవ పంక్తి ఇది.\nచివరి పంక్తి ఇది.\n")


class SplitBylines(unittest.TestCase):
    def test_name_on_the_line_before_a_grade_line(self):
        body = "ఆకాశంలో చుక్కలు మెరిసెను\nచివరి పంక్తి.\nఝంపక,\n3వ తరగతి,\nనగరం.\n"
        self.assertEqual(kept(body), ["ఆకాశంలో చుక్కలు మెరిసెను", "చివరి పంక్తి."])
        self.assertEqual(reasons(body), ["neighbour", "grade", "neighbour"])

    def test_name_before_a_student_line_that_starts_with_the_marker(self):
        # The neighbour ends with a full stop, but the marker opens the next line.
        body = "కథ ముగిసింది అని అందరూ అనుకున్నారు ఆ రోజు.\nటుంకిరి ఫలానా.\nబాలవికాస్ విద్యార్థిని\n"
        self.assertEqual(kept(body), ["కథ ముగిసింది అని అందరూ అనుకున్నారు ఆ రోజు."])

    def test_short_name_with_a_full_stop_above_the_class(self):
        body = "కథ ముగిసింది అని అందరూ అనుకున్నారు ఆ రోజు.\nఝంపక టుంకిరి.\nఉదాహరణ పాఠశాల, 5వ తరగతి\n"
        self.assertEqual(kept(body), ["కథ ముగిసింది అని అందరూ అనుకున్నారు ఆ రోజు."])

    def test_blank_lines_between(self):
        body = "ఝంపక టుంకిరి,\n\n9వ తరగతి\n\nఊరు\n"
        self.assertEqual(kept(body), [])

    def test_long_or_finished_neighbours_stay(self):
        body = (
            "ఇది ఒక పెద్ద వాక్యం, దీనిలో చాలా పదాలు ఉన్నాయి మరియు ఇది బైలైన్ కాదు.\n"
            "ఫలానా టుంకిరి 5వ తరగతి\n"
            "మరుసటి కథ ఇక్కడ మొదలవుతుంది.\n"
        )
        self.assertEqual(kept(body), [body.split("\n")[0], body.split("\n")[2]])

    def test_numbers_and_byline_words_alone_stay(self):
        self.assertEqual(kept("21\nబాలవికాస్ విద్యార్థి\nబాలవికాస్\n"), ["21", "బాలవికాస్"])

    def test_only_direct_neighbours(self):
        body = "మొదటి పంక్తి\nరెండవ పంక్తి\nఝంపక,\n4వ తరగతి\n"
        self.assertEqual(kept(body), ["మొదటి పంక్తి", "రెండవ పంక్తి"])


class BylineShapes(unittest.TestCase):
    def test_initials_name_place(self):
        for line in ("ఝ. టుంకిరి ఫలానా, నగరం.", "ఝ.టు. ఢంకిణి, ఊరు", "- ఝ. టుంకిరి, నగరం."):
            self.assertEqual(reasons(line + "\n"), ["byline"], line)
        self.assertEqual(x.byline_shape("ఝ. టుంకిరి ఫలానా, నగరం."), "ఝ. టుంకిరి ఫలానా")

    def test_title_or_role_and_name(self):
        for line in ("శ్రీమతి ఢంకిణి, ఊరు.", "సమర్పణ : శ్రీ ఫలానా టుంకిరి, నగరం.", "శ్రీమతి ఢంకిణికుమారి, ఊరు."):
            self.assertEqual(reasons(line + "\n"), ["byline"], line)

    def test_several_places(self):
        for line in ("ఝ. టుంకిరి, నగరం, ఊరు.", "ఝ.టు. ఢంకిణి ఫలానా, ఊరు, ప.గో.జిల్లా.", "శ్రీ ఫలానా, నగరం-ఊరు, రాష్ట్రం"):
            self.assertEqual(reasons(line + "\n"), ["byline"], line)

    def test_split_over_two_lines(self):
        self.assertEqual(reasons("కథ ముగిసింది.\nఝ. టుంకిరి ఫలానా,\nనగరం.\n"), ["byline", "byline"])
        self.assertEqual(kept("కథ ముగిసింది.\nశ్రీమతి ఢంకిణి,\nఊరు, జిల్లా\n"), ["కథ ముగిసింది."])
        # Without initials or a title it may be verse, and so may a title
        # before a line that is not a place.
        for body in ("అమ్మా నాన్న,\nఊరికి.\n", "శ్రీ రామ రామ,\nరామ నామము మనకు ఎల్లప్పుడూ రక్ష ఇస్తుంది.\n"):
            self.assertEqual(reasons(body), [], body)
        # With initials the name goes whatever follows; a long next line is text.
        self.assertEqual(kept("ఝ. టుంకిరి,\nఆ రోజు అందరూ కలిసి గుడికి వెళ్ళారు.\n"), ["ఆ రోజు అందరూ కలిసి గుడికి వెళ్ళారు."])
        self.assertEqual(kept("ఝ.ఢంకిణి,\nడా॥ఝ టు ఫలానా నగర్\n\n23\n"), ["23"])

    def test_verse_and_words_that_start_like_a_title_stay(self):
        for line in ("అమ్మ ప్రేమ, నాన్న.", "కుటుంబ సభ్యులు, బంధువులు.", "శ్రీ బాబా, సాయి.", "శ్రీనివాస గానం, నగరం."):
            self.assertEqual(reasons(MIDDLE.format(line)), [], line)

    def test_name_place_without_initials_only_at_the_top_or_end(self):
        line = "ఝంపక టుంకిరి, నగరం."
        self.assertEqual(reasons(line + "\n" + MIDDLE.format("")), ["byline"])
        self.assertEqual(reasons(MIDDLE.format("") + line + "\n"), ["byline"])
        self.assertEqual(reasons(MIDDLE.format(line)), [])
        # A sentence with a comma near the top is not a byline.
        self.assertEqual(reasons("కథ ఇక్కడ మొదలవుతుంది, అందరూ వినండి ఇప్పుడు.\n" + MIDDLE.format("")), [])

    def test_serial_author_from_the_allowlist_stays(self):
        approved = x.Approved({"ఝ. టుంకిరి ఫలానా"})
        self.assertEqual(reasons("ఝ. టుంకిరి ఫలానా, నగరం.\n", approved=approved), [])
        self.assertEqual(reasons("- ఝ.టుంకిరి ఫలానా\n", approved=approved), [])
        # A grade line is dropped whoever is named on it.
        self.assertEqual(reasons("ఝ. టుంకిరి ఫలానా, 5వ తరగతి\n", approved=approved), ["grade"])


class ChildMarkers(unittest.TestCase):
    def test_balvikas_group_is_a_student_marker(self):
        body = "రచన : ఝ.టు. ఢంకిణి\nబాలవికాస్ ద్వితీయవర్గము, నగరం.\nకథ ఇక్కడ మొదలవుతుంది, అందరూ వినండి ఇప్పుడు.\n"
        self.assertEqual(reasons(body), ["neighbour", "student"])
        body = "ఝ.టు. ఢంకిణి.\nబాలవికాస్ ద్వితీయవర్గం,\nఊరు.\n"
        self.assertEqual(kept(body), [])
        self.assertEqual(kept("ద్వితీయవర్గం పాఠాలు ఈ నెల నుంచి మొదలు.\n"), ["ద్వితీయవర్గం పాఠాలు ఈ నెల నుంచి మొదలు."])

    def test_student_spelt_with_dha(self):
        self.assertEqual(reasons("ఝంపక టుంకిరి,బాలవికాస్ విద్యార్ధిని,\n"), ["student"])
        self.assertEqual(reasons("ఢంకిణి, విద్యార్ధి, నగరం.\n"), ["student"])

    def test_childs_title_opens_the_line(self):
        for line in ("చి॥ ఝంపక", "కుమారి ఝంపక టుంకిరి, ఊరు.", "కు॥ ఢంకిణి", "Kum. Jhampaka, Town", "- చి. ఝంపక"):
            self.assertEqual(reasons(line + "\n"), ["child"], line)
        self.assertEqual(kept("ఝంపక టుంకిరి\nచి॥ ఢంకిణి,\nఊరు.\n"), [])
        # Adult given names end in -కుమారి; a later కుమారి is not a child's title.
        self.assertEqual(reasons("ఆమె కుమారి కాదు, పెళ్ళైన వారు అని చెప్పారు ఆ రోజున అందరికీ.\n"), [])

    def test_age_closing_a_byline(self):
        for line in ("ఝంపక టుంకిరి. (10 ఏళ్ళు),", "ఢంకిణి, 9 సం॥", "వయస్సు : 8"):
            self.assertEqual(reasons(line + "\n"), ["age"], line)
        self.assertEqual(kept("ఝంపక,\n9 సం॥,\nఊరు.\n"), [])
        for line in ("1975 సం॥ లో స్వామి ఇక్కడికి వచ్చారు.", "ఆయనకు 70 సం॥ వయస్సు ఉంది."):
            self.assertEqual(reasons(line + "\n"), [], line)


class Competition(unittest.TestCase):
    STORY = "ఒక ఊరిలో ఒక రాజు ఉండేవాడు. అతనికి ముగ్గురు కొడుకులు ఉండేవారు అని కథ.\n"

    def test_entrant_after_the_label(self):
        body = "కథల పోటీ - 1లో ప్రథమ\nబహుమతి పొందిన కథ.\nఝంపక టుంకిరి,\nనగరం, ఊరు జిల్లా.\n" + self.STORY
        self.assertEqual(kept(body), ["కథల పోటీ - 1లో ప్రథమ", "బహుమతి పొందిన కథ.", self.STORY.strip()])
        body = "కథలపోటీ - 3 లో బహుమతి పొందిన కథ\nశ్రీ ఝ.టుంకిరి\nఊరు\n" + self.STORY
        self.assertEqual(kept(body), ["కథలపోటీ - 3 లో బహుమతి పొందిన కథ", self.STORY.strip()])

    def test_entrant_before_or_on_the_label_line(self):
        body = "కథ పేరు\nఝ. ఢంకిణి, నగరం, ఊరు.\nకథలపోటీ -3 లో\nద్వితీయ బహుమతి పొందిన కథ\n" + self.STORY
        self.assertEqual(kept(body)[0], "కథ పేరు")
        self.assertNotIn("ఝ. ఢంకిణి, నగరం, ఊరు.", kept(body))
        body = "[కథల పోటీ - 5 లో తృతీయ బహుమతి పొందిన కథ] ఝంపక టుంకిరి, నగరం.\n" + self.STORY
        self.assertEqual(kept(body), [self.STORY.strip()])

    def test_entrant_inside_a_label_over_three_lines(self):
        body = "కథల పోటీ-4 లో\nఝ.టుంకిరి ఫలానా,\nప్రత్యేక బహుమతి పొందిన కథ\nనగరం.\n" + self.STORY
        self.assertEqual(kept(body), ["కథల పోటీ-4 లో", "ప్రత్యేక బహుమతి పొందిన కథ", self.STORY.strip()])

    def test_the_whole_entry_is_protected(self):
        body = "కథల పోటీ - 2లో బహుమతి పొందిన కథ\n" + self.STORY + "ఝంపక, టుంకిరి, ఢంకిణి\n"
        self.assertEqual(reasons(body)[-1], "protected")

    def test_without_a_label_nothing_changes(self):
        body = "ఝంపక టుంకిరి,\nనగరం.\n" + self.STORY
        self.assertEqual(reasons(body), [])

    def test_prize_lines_and_the_numbered_winners_after_them(self):
        winners = ("ప్రథమ బహుమతి - ఝ. టుంకిరి, నగరం,\n"
                   "ద్వితీయ బహుమతి : (ఆరు నెలల చందా) 1. ఢ. ఫలానా, ‘కథ’\n"
                   "2. ఝ. ఢంకిణి, ‘మరో కథ’.\n"
                   "2వ బహుమతి - ఢంకిణి, ఊరు.")
        self.assertEqual(reasons(MIDDLE.format(winners)), ["competition"] * 4)
        self.assertEqual(reasons(MIDDLE.format("మొదటి బహుమతి పొందిన కథ ఇది.")), [])


def inline(text: str, common: tuple[str, ...] = (), **kw) -> list[tuple[str, str]]:
    """(reason, text) of each name inline_edits finds; common: words to treat
    as common words (in many articles)."""
    df = {w: x.COMMON_WORD_DF + 1 for w in common}
    return [(r, text[s:e]) for s, e, r in x.inline_edits(text, word_articles=df, **kw)]


# A line long enough that the line rules keep it (over PRIZE_LINE_MAX).
PAD = "ఈ నెల మా ఊరిలో పెద్ద పండుగ జరిగింది, అందరూ వచ్చారు, ఆ రోజు అందరికీ చాలా సంతోషం కలిగింది. "


class MoreBylineShapes(unittest.TestCase):
    def test_student_groups_and_plurals(self):
        self.assertIn("student", reasons(MIDDLE.format("ఝంపక, ఢంకిణి (బాలవికాస్ విద్యార్థులు), నగరం.")))
        self.assertIn("student", reasons(MIDDLE.format("ఝ. ఝంపక, ఢ. టుంకిరి - విద్యార్థులు, నగరం.")))
        self.assertEqual(reasons(MIDDLE.format("విద్యార్థులు అందరూ ఈ రోజు పాటలు పాడారు.")), [])

    def test_class_in_latin_letters_and_spoken_ordinals(self):
        for line in ("ఝంపక టుంకిరి, CLASS - VII, నగరం.", "ఢంకిణి, std 4, ఊరు.", "ఢంకిణి, ఏడో తరగతి, ఊరు.",
                     "ఝంపక, పదకొండవ తరగతి"):
            self.assertIn("grade", reasons(MIDDLE.format(line)), line)

    def test_winners_label_bare_numbers_and_open_lists(self):
        body = MIDDLE.format("విజేతలు :\n1.\nఝంపక టుంకిరి, నగరం\n2.\nఢంకిణి, ఊరు")
        self.assertEqual(reasons(body), ["competition"] * 3)
        self.assertEqual(kept(body)[3:5], ["1.", "2."])
        body = MIDDLE.format("బహుమతులు : ఝంపక, టుంకిరి,\nఢంకిణి మరియు ఫలానా")
        self.assertEqual(reasons(body), ["competition"] * 2)
        self.assertEqual(reasons(MIDDLE.format("బహుమతులు గెలుచుకున్నారు.")), [])

    def test_long_dash_role_and_town_number_bylines(self):
        for line in ("- ఝ. టుంకిరి ఫలానా, కన్వీనర్, బాలవికాస్ విభాగం, నగరం జిల్లా, ఊరు సమితి.",
                     "ఝ. ఢంకిణి, నగరం-5.", "ఝంపక, టుంకిరి, ఢంకిణి - బాలవికాస్ గురువులు.",
                     "సమర్పణః ఝ. టుంకిరి ఫలానా, నగరం."):
            self.assertEqual(len(reasons(MIDDLE.format(line))), 1, line)
        # A serial author's long byline: kept where the piece is theirs.
        approved = x.Approved({"ఝ. టుంకిరి ఫలానా"})
        line = MIDDLE.format("- ఝ. టుంకిరి ఫలానా, కన్వీనర్, బాలవికాస్ విభాగం, నగరం సమితి.")
        self.assertEqual(reasons(line, approved=approved, credited={"ఝ. టుంకిరి ఫలానా"}), [])
        self.assertEqual(reasons(line, approved=approved, credited=set()), ["serial_elsewhere"])

    def test_long_name_place_lines_in_protected_pieces(self):
        line = "ఝంపక టుంకిరి, నగరం, ఊరు జిల్లా, మా రాష్ట్రం, ఆంధ్రప్రదేశ్."
        self.assertEqual(reasons(MIDDLE.format(line), protected=True), ["protected"])
        self.assertEqual(reasons(MIDDLE.format(line)), [])

    def test_review_lists_child_titles_and_winners_at_any_length(self):
        body = "మొదటి పంక్తి ఇది.\n" + PAD + "విజేతలు అందరికీ బహుమతులు ఇచ్చారు.\n"
        self.assertEqual([r for _, r in x.review_lines(body)], ["line_with_child_title_or_winners"])


class ChildNamesInLines(unittest.TestCase):
    def test_childs_title_anywhere_in_a_line(self):
        line = PAD + "బాలికల విభాగంలో చి॥ ఝంపక టుంకిరి, బాలుర విభాగంలో చి॥ ఢంకిణి గెలిచారు."
        self.assertEqual(inline(line), [("child_title", "ఝంపక టుంకిరి"), ("child_title", "ఢంకిణి")])
        self.assertEqual(inline(PAD + "ఆ రోజు చిరంజీవి ఢంకిణి పాట పాడింది.", ("పాట",)), [("child_title", "ఢంకిణి")])
        self.assertEqual(inline(PAD + "చిరంజీవులు ఝంపక, టుంకిరి మరియు ఢంకిణి పాడారు."),
                         [("child_title", "ఝంపక"), ("child_title", "టుంకిరి"), ("child_title", "ఢంకిణి")])

    def test_kumari_as_a_title_but_not_for_adults_or_the_verse(self):
        found = inline("సభలో (కుమారి ఝంపక, 6వ తరగతి) పాట పాడింది.")
        self.assertIn(("child_title", "ఝంపక"), found)
        self.assertEqual({t for _, t in found}, {"ఝంపక"})
        self.assertEqual(inline("సభలో కుమారి ఝంపక గారు ప్రసంగించారు."), [])
        self.assertEqual(inline("అమ్మమ్మ చెప్పే కృష్ణశతకం, కుమారి శతకం పద్యాలు."), [])
        self.assertEqual(inline("రాజు కుమారి ఝంపక అందమైనది."), [])  # "daughter", not a title

    def test_my_name_labels_and_illustrators(self):
        # "నా పేరు" names a child in a child's piece, or next to a class
        self.assertEqual(inline("అప్పుడు అతను అన్నాడు: నా పేరు ఝంపక టుంకిరి. నేను బడికి వెళతాను.", piece="children"),
                         [("my_name", "ఝంపక టుంకిరి")])
        self.assertIn(("my_name", "ఝంపక టుంకిరి"), inline("నా పేరు ఝంపక టుంకిరి. నేను 5వ తరగతి చదువుతున్నాను."))
        # elsewhere (an adult's account, a story) the name is shown
        self.assertEqual(inline("అప్పుడు అతను అన్నాడు: నా పేరు ఝంపక టుంకిరి. నేను బడికి వెళతాను."), [])
        self.assertEqual(inline("బాలుడు : ఝంపక ఫలానా\nకథ ఇక్కడ మొదలవుతుంది."), [("child_label", "ఝంపక ఫలానా")])
        self.assertEqual(inline("బాలుడు : “అమ్మా నాకు ఆకలి”"), [])  # a line of a play
        self.assertEqual(inline("బొమ్మలు : ఢంకిణి, నగరం"), [("illustrator", "ఢంకిణి")])

    def test_student_and_guru_lists(self):
        text = "పోటీలో విద్యార్థులు ఝంపక, టుంకిరి\nసాయి, ఢంకిణి, శ్రీ ఫలానా మరియూ నగరం విద్యార్థులు పాల్గొన్నారు."
        self.assertEqual([t for _, t in inline(text, ("సాయి", "నగరం"))],
                         ["ఝంపక", "టుంకిరి\nసాయి", "ఢంకిణి", "శ్రీ ఫలానా"])
        # gurus are adults: names shown
        self.assertEqual(inline("బాలవికాస్ గురువులు ఝంపక, టుంకిరి గారు, ఢంకిణి పాల్గొన్నారు."), [])
        self.assertEqual(inline("ఆ పూర్వ విద్యార్థి ఝంపక, ఊరులో ఉంటాడు."), [("student_name", "ఝంపక")])
        # Lists of things and virtues are not names.
        self.assertEqual(inline("విద్యార్థులు మర్యాద, సహనము, పరోపకారము అలవరుచుకోవాలి.", ("మర్యాద",)), [])
        self.assertEqual(inline("విద్యార్థులు నాదస్వరం, పంచవాద్యం వాయించారు."), [])

    def test_age_or_name_in_brackets(self):
        found = inline("నేను, నా మనవడు ఝంపక (5సం॥లు) వచ్చాము. వాళ్ళ పాప (టుంకిరి) కూడా.")
        self.assertEqual({t for _, t in found}, {"ఝంపక", "టుంకిరి"})  # also as kin (kin_name)
        self.assertLessEqual({("child_age", "ఝంపక"), ("child_bracket", "టుంకిరి")}, set(found))
        self.assertEqual(inline("పాత్రలు : ఝంపక (60సం॥లు), ఢంకిణి."), [])

    def test_child_named_in_a_report(self):
        self.assertEqual(inline("స్కూలు తరపున ‘ఝంపక టుంకిరి’ అనే బాలిక ఫలకాన్ని అందుకుంది.", ("స్కూలు", "తరపున")),
                         [("child_named", "ఝంపక టుంకిరి")])
        self.assertEqual(inline("ఒక ఊరిలో రాము అనే బాలుడు ఉండేవాడు.", ("రాము", "ఊరిలో")), [])

    def test_long_winners_lines(self):
        line = PAD + "ఈ నెల విజేతలు : ఝంపక టుంకిరి, ఢంకిణి ఫలానా, ఝుంఝుమ."
        self.assertEqual(inline(line), [("winners", " ఝంపక టుంకిరి, ఢంకిణి ఫలానా, ఝుంఝుమ.")])
        line = PAD + "క్విజ్ పోటీలో గెలిచిన వారు: 1. ఝ. ఝంపక, 2. ఢ. టుంకిరి, 3. ఫ. ఢంకిణి."
        self.assertEqual([t for _, t in inline(line)], ["ఝ. ఝంపక", "ఢ. టుంకిరి", "ఫ. ఢంకిణి."])

    def test_blanks_keep_the_line_breaks(self):
        text = "విద్యార్థులు ఝంపక, టుంకిరి\nసాయి, ఢంకిణి పాల్గొన్నారు."
        out, n, _ = x.inline_blank(text, x.inline_edits(text, word_articles={"సాయి": 99}))
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn("ఝంపక", out)
        self.assertNotIn("టుంకిరి", out)


class ProtectedSections(unittest.TestCase):
    def test_short_name_place_lines_go(self):
        for line in ("ఝంపక టుంకిరి, నగరం.", "ఢంకిణి,", "ఝ. టుంకిరి", "టుంకిరి ఝంపక, నగరం, ఊరు"):
            self.assertEqual(reasons(MIDDLE.format(line), protected=True), ["protected"], line)
            self.assertEqual(reasons(MIDDLE.format(line)) if "." not in line[:3] else [], [], line)

    def test_numbered_prize_lists_and_dash_lines_go(self):
        for line in ("1. ఝ. టుంకిరి, నగరం.", "2) ఢంకిణి ఫలానా, ఊరు", "ఝ. ఝంపక - నగరం"):
            self.assertEqual(reasons(MIDDLE.format(line), protected=True), ["protected"], line)
        self.assertEqual(reasons(MIDDLE.format("1. అమ్మ"), protected=True), [])

    def test_lists_verse_and_text_stay(self):
        for line in ("1. అమ్మ, 2. నాన్న, 3. అక్క", "అమ్మ ప్రేమ", "సాయిరాం,",
                     "ఈ నెల మా ఊరిలో పెద్ద పండుగ జరిగింది, అందరూ వచ్చారు ఆ రోజు."):
            self.assertEqual(reasons(MIDDLE.format(line), protected=True), [], line)

    def test_sections_from_title_or_series(self):
        p = x.default_protection()
        # children's sections only (drawings, interviews with children, quiz answers)
        self.assertTrue(p.section("నా బొమ్మ", None))
        self.assertTrue(p.section("ఏదో శీర్షిక", "నా బొమ్మలు"))
        self.assertTrue(p.section("పిల్లల కవితలు", None))
        # readers' and adults' sections are searchable like any other (names shown)
        self.assertFalse(p.section("మీ పేజీ", None))
        self.assertFalse(p.section("ఏదో శీర్షిక", "అభిప్రాయ వేదిక"))
        self.assertFalse(p.section("స్వామితో నా అనుభవం", None))
        self.assertFalse(p.section("సాయి మాట", "సాయిమాట"))

    def test_export_protected_column_and_public_titles(self):
        p = x.default_protection()
        self.assertTrue(p.section("పల్లెసీమలు - పిల్లగాలులు", None))
        self.assertTrue(p.section("పల్లె సీమలు - పిల్లగాలులు", None))
        self.assertEqual(p.public_title("ఝంపక బొమ్మ", "నా బొమ్మ"), "నా బొమ్మ")
        self.assertEqual(p.public_title("నా బొమ్మ", None), "నా బొమ్మ")

    def test_catalogue_config_is_read(self):
        tmp = Path(tempfile.mkdtemp(prefix="export-d1-prot-"))
        try:
            cfg = tmp / "series.json"
            cfg.write_text(json.dumps({"settings": {"protected_audiences": ["children"],
                                                    "competition_label_patterns": ["పోటీ\\s*విజేత"]},
                                       "series": [{"id": "c", "name": "చిన్నారి పేజీ", "audience": "children",
                                                   "aliases": ["చిన్నారి పుట"]},
                                                  {"id": "a", "name": "సాయి మాట"}]}, ensure_ascii=False),
                           encoding="utf-8")
            p = x.load_protection(cfg)
            self.assertTrue(p.section("చిన్నారి పుట", None))
            self.assertFalse(p.section("సాయి మాట", None))
            self.assertEqual(len(p.labels(["పోటీ విజేత", "ఝంపక"])), 1)
            self.assertEqual(p.source, "catalogue:2+export:1")
            self.assertEqual(x.load_protection(tmp / "missing.json").source, "built-in")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ContactDetails(unittest.TestCase):
    def scrub(self, body: str) -> tuple[str, dict]:
        edits, counts = x.contact_edits(body)
        return x.apply_edits(body, edits)[0], counts

    def test_short_lines_with_a_contact_detail_go(self):
        for line in (f"ఫోన్ : {MOBILE}", f"Cell: {LANDLINE}", f"E-mail : {MAIL}", "UPI : someone" + "@" + "okbank",
                     "IFSC : ABCD0" + "0" * 6, "A/c No. " + "0" * 11, "Phone: " + "0" * 8):
            out, counts = self.scrub(MIDDLE.format(line))
            self.assertEqual(out, MIDDLE.format("").replace("\n\n", "\n"), line)
            self.assertEqual(counts["lines"], 1, line)

    def test_in_a_long_line_only_the_detail_goes(self):
        line = ("వివరాలకు ఈ నంబరుకు ఫోన్ చేయండి, ఉదయం పది గంటల నుంచి సాయంత్రం ఐదు గంటల వరకు "
                f"కార్యాలయంలో అందుబాటులో ఉంటారు {LANDLINE} అని చెప్పారు.")
        out, counts = self.scrub(line + "\n")
        self.assertNotIn(LANDLINE, out)
        self.assertTrue(out.startswith("వివరాలకు") and out.endswith("అని చెప్పారు.\n"))
        self.assertEqual((counts["phone"], counts["lines"]), (1, 0))
        self.assertEqual(x.without_contacts(f"శీర్షిక {MAIL}"), ("శీర్షిక", ["email"]))

    def test_house_address_lines_go(self):
        body = ("ముందు పంక్తి.\nఫలానా, ఎఫ్ 0, జెడ్ బ్లాక్, నగరం అపార్ట్‌మెంట్స్,\nఊరు గార్డెన్స్, నగరం - 100 001.\n"
                "తరువాత పంక్తి.\nFlat 0, Example Towers - IX, 0-0-0/Z\nSometown - 100 002.\n"
                "The flat 2 rooms.\nబ్లాక్ బోర్డు మీద రాశారు.\n")
        edits, counts = x.contact_edits(body)
        out = x.apply_edits(body, edits)[0]
        self.assertEqual(out, "ముందు పంక్తి.\nతరువాత పంక్తి.\nThe flat 2 rooms.\nబ్లాక్ బోర్డు మీద రాశారు.\n")
        self.assertEqual(counts["lines"], 4)

    def test_dates_prices_and_small_numbers_stay(self):
        for line in ("15-08-1947", "2002-2026", "10 11 12 13 14 15", "రూ॥ 70/-", "సెల్ ఫోన్", "100 001", "పుట 12"):
            self.assertEqual(x.contact_spans(line), [], line)


class Approval(unittest.TestCase):
    def test_one_word_spellings_never_approve(self):
        approved = x.Approved({"ఝంపక", "ఝ. టుంకిరి ఫలానా"})
        self.assertNotIn("ఝంపక", approved)
        self.assertIsNone(approved.display_for("ఝంపక"))
        # So a child's byline with that one word is dropped in full.
        self.assertEqual(kept("ఝంపక,\n3వ తరగతి,\nఊరు.\n", approved=approved), [])
        self.assertEqual(x.build_name_patterns({"ఝంపక"}, approved)[0].words, ("ఝంపక",))

    def test_child_markers_win_over_the_allowlist(self):
        approved = x.Approved({"ఝ. టుంకిరి ఫలానా"})
        self.assertEqual(kept("ఝ. టుంకిరి ఫలానా,\n3వ తరగతి\n", approved=approved), [])

    def test_serial_byline_only_where_the_article_is_credited_to_them(self):
        approved = x.Approved({"ఝ. టుంకిరి ఫలానా"})
        line = "సహకారం : శ్రీమతి ఝ. టుంకిరి ఫలానా, నగరం.\n"
        self.assertEqual(reasons(line, approved=approved), [])
        self.assertEqual(reasons(line, approved=approved, credited={"ఝ. టుంకిరి ఫలానా"}), [])
        self.assertEqual(reasons(line, approved=approved, credited=set()), ["serial_elsewhere"])
        self.assertEqual(reasons(line, approved=approved, protected=True), ["serial_elsewhere"])
        # A holy name in the allowlist is no person's byline: other rules apply.
        holy = x.Approved({"సత్యసాయి బాబా", "ఝ. టుంకిరి ఫలానా"})
        self.assertEqual(reasons(MIDDLE.format("- సత్యసాయి బాబా"), approved=holy, credited=set()), [])
        # Running text that mentions them is not a byline.
        text = "ఝ. టుంకిరి ఫలానా గారు చెప్పిన కథను ఈ నెల అందరం చదువుకుందాం అని అనుకున్నాం.\n"
        self.assertEqual(reasons(text, approved=approved, credited=set()), [])

    def test_one_significant_word_never_approves(self):
        approved = x.Approved({"ఝ. ఫలానా"})
        self.assertIn("ఝ.ఫలానా", approved)
        self.assertIn("ఝ ఫలానా", approved)
        self.assertNotIn("ఫలానా", approved)
        self.assertNotIn("టు. ఫలానా", approved)

    def test_two_significant_words_approve_without_initials(self):
        approved = x.Approved({"శ్రీ టుంకిరి ఫలానా"}, {"శ్రీ టుంకిరి ఫలానా": "టుంకిరి ఫలానా గారు"})
        self.assertEqual(approved.display_for("టుంకిరి ఫలానా"), "టుంకిరి ఫలానా గారు")
        self.assertIsNone(approved.display_for("టుంకిరి"))

    def test_child_with_a_serial_authors_first_name_is_still_blanked(self):
        patterns = x.build_name_patterns({"ఢంకిణి", "ఝ. ఢంకిణి"}, x.Approved({"ఝ. ఢంకిణి"}))
        self.assertEqual([p.words for p in patterns], [("ఢంకిణి",)])


class InitialsWithShortNames(unittest.TestCase):
    def test_pattern_needs_the_initials(self):
        # "టుం" alone is too short to blank everywhere; with its initials it is a name.
        patterns = x.build_name_patterns({"ఝం. టుం"}, set())
        self.assertEqual([p.words for p in patterns], [("ఝం", "టుం")])
        blanker = x.NameBlanker(patterns)
        self.assertEqual(blanker.blank("ఝం.టుం వచ్చాడు")[0], "… వచ్చాడు")
        self.assertEqual(blanker.blank("ఝం. టుం గారు")[0], "… గారు")
        self.assertEqual(blanker.blank("టుం వచ్చాడు")[0], "టుం వచ్చాడు")
        self.assertEqual(blanker.blank("ఝంఝం. టుం")[0], "ఝంఝం. టుం")

    def test_too_short_or_only_initials(self):
        self.assertEqual(x.build_name_patterns({"ఝ. టు", "ఝ. టు. ఢ"}, set()), [])


class BylinePosition(unittest.TestCase):
    def test_where_a_byline_has_the_name(self):
        (p,) = x.build_name_patterns({"ఝంపక"}, set())
        for line in ("ఝంపక", "ఝంపక, నగరం.", "- ఝంపక", "శ్రీమతి టుంకిరి ఝంపక", "కు. ఝంపక ."):
            self.assertTrue(x.in_byline_position(line, p), line)
        for line in ("ఝంపక పూలు విరిసెను తోటలో", "అమ్మ చెప్పిన ఝంపక కథ ఇది",
                     "ఈ పొడవైన వాక్యంలో ఝంపక, అనే పదం మధ్యలో వస్తుంది, ఇది సాధారణ పదం."):
            self.assertFalse(x.in_byline_position(line, p), line)


def make_source(path: Path, articles: list[dict], catalog: list[tuple] = ()) -> None:
    """A tiny ssbm_archive.db with the tables export_d1.py reads (pages: "start"
    and "end", default 1)."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE editions (id TEXT PRIMARY KEY, title TEXT, pdf_path TEXT, publish_year INT, publish_month INT);
        CREATE TABLE articles (id TEXT, edition_id TEXT, title TEXT, series TEXT, start_page INT, end_page INT,
                               body TEXT, authors_json TEXT);
        CREATE TABLE catalog_entries (id TEXT, edition_id TEXT, article_id TEXT, kind TEXT, text TEXT,
                                      page INT, series_number INT);
        CREATE TABLE pages (edition_id TEXT, page_number INT, blocks_json TEXT);
        """
    )
    editions = sorted({a["edition"] for a in articles})
    for eid in editions:
        year, month = eid.split("-")
        conn.execute("INSERT INTO editions VALUES (?, ?, ?, ?, ?)", (eid, f"SSBM {eid}", f"{eid}.pdf", int(year), int(month)))
    for a in articles:
        conn.execute(
            "INSERT INTO articles VALUES (?, ?, ?, NULL, ?, ?, ?, ?)",
            (a["id"], a["edition"], a.get("title", "శీర్షిక"), a.get("start", 1), a.get("end", a.get("start", 1)),
             a["body"], json.dumps(a.get("authors", []), ensure_ascii=False)),
        )
    for row in catalog:
        conn.execute("INSERT INTO catalog_entries VALUES (?, ?, ?, ?, ?, ?, NULL)", row)
    conn.commit()
    conn.close()


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="export-d1-test-"))
        self.db = self.tmp / "src.db"
        common = "ఝంపక"  # a made-up word used as a common word and as a child's name
        articles = [
            {"id": "01_poem", "edition": "2002-01", "authors": [common],
             "body": "చిన్న కవిత పంక్తి\nఝంపక,\n4వ తరగతి,\nనగరం.\n"},
            {"id": "02_serial", "edition": "2002-01", "authors": ["ఝ. టుంకిరి ఫలానా"],
             "body": "స్వామి కథ ఈ నెల కొనసాగుతుంది.\nఝ. టుంకిరి ఫలానా, నగరం.\n"},
            {"id": "03_reader", "edition": "2002-02", "authors": ["ఢంకిణి టుంకిరి"],
             "body": "నా అనుభవం ఇది. ఢంకిణి టుంకిరి గారు చెప్పారు.\nకు. ఢంకిణి టుంకిరి, ఊరు.\n"},
            {"id": "04_plain", "edition": "2002-02", "body": "ఎవరి పేరూ లేని వ్యాసం.\n"},
            # A readers' section, and a piece the catalogue does not credit
            # to the serial author although their name is on a byline.
            {"id": "05_page", "edition": "2005-01", "title": "మీ పేజీ",
             "body": "నా కవిత పంక్తి ఇక్కడ ఉంది అందరికీ.\nఢంకిణి ఫలానా, ఊరు.\n"},
            {"id": "06_other", "edition": "2005-02",
             "body": "వ్యాసం పంక్తి ఇక్కడ ఉంది అందరికీ తెలుసు.\nసహకారం : ఝ. టుంకిరి ఫలానా, నగరం.\n"},
            # Front matter: a contents line with a child's drawing, a masthead
            # line with a phone number; and a piece with an e-mail address.
            {"id": "00_front_matter", "edition": "2006-01", "title": "Edition front matter",
             "body": f"విషయసూచిక\nగణపతి - చి॥ ఝంపక\nకన్వీనర్ : ఢంకిణి, ఫోన్ : {MOBILE}\n"},
            {"id": "07_notice", "edition": "2006-01",
             "body": f"ఒక ప్రకటన పంక్తి ఇక్కడ ఉంది.\nవివరాలకు : {MAIL}\n"},
        ]
        # The common word in many other articles: on a short line of its own
        # (where a byline would be) and in running text.
        long_line = f"ఈ పొడవైన వాక్యంలో {common} అనే పదం మధ్యలో వస్తుంది, ఇది చాలా సాధారణమైన పదం అని మనకు తెలుసు."
        for i in range(14):
            articles.append({"id": f"{10 + i}_word", "edition": f"2003-{1 + i % 12:02d}",
                             "body": f"{common}\n{long_line}\n"})
        for i in range(12):
            articles.append({"id": f"{30 + i}_text", "edition": f"2004-{1 + i:02d}", "body": long_line + "\n"})
        catalog = [
            ("c1", "2002-01", "02_serial", "author", "ఝ. టుంకిరి ఫలానా, నగరం", 1),
            ("c2", "2002-02", "03_reader", "author", "ఢంకిణి టుంకిరి", 1),
            ("c3", "2002-01", "02_serial", "heading", "స్వామి కథ", 1),
        ]
        make_source(self.db, articles, catalog)
        # A person hidden on request (catalogue/authors.local.json shape, an id in hidden_ids).
        self.local = self.tmp / "authors.local.json"
        self.local.write_text(json.dumps({"authors": [
            {"id": "u1", "name": "ఢ. ఝుంఝుమ", "aliases": ["ఝుంఝుమ గోరింక"], "visibility": "hidden"},
        ]}, ensure_ascii=False), encoding="utf-8")
        self.catalogue = self.tmp / "catalogue.json"
        self.catalogue.write_text(json.dumps({
            "version": 3,
            "series": [],
            "authors": [{
                "id": "a-serial", "name": "ఝ. టుంకిరి ఫలానా", "aliases": ["ఝ.టుంకిరి ఫలానా"],
                "entries": [{"edition": "2002-01", "ref": x.article_ref("2002-01", "02_serial"), "page": 1}],
            }],
            "contributions": [{
                "id": "individual", "author": None, "contribution": "individual",
                "entries": [{"edition": "2002-02", "ref": x.article_ref("2002-02", "03_reader"), "author": None}],
            }],
        }, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_export(self, *extra: str) -> tuple[dict, sqlite3.Connection]:
        out = self.tmp / "out"
        check = self.tmp / "check.sqlite"
        args = [str(self.db), "--out", str(out), "--no-issues-json", "--search-repo", "", "--check-db", str(check), *extra]
        stdout = sys.stdout
        try:
            sys.stdout = open("/dev/null", "w")
            self.assertEqual(x.main(args), 0)
        finally:
            sys.stdout.close()
            sys.stdout = stdout
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        return manifest, sqlite3.connect(check)

    def bodies(self, conn) -> str:
        return "\n".join(r[0] for r in conn.execute("SELECT body || title || coalesce(series, '') FROM articles"))

    def test_names_shown_without_a_catalogue(self):
        """Names shown: adults' bylines stay; only a child's name goes."""
        manifest, conn = self.run_export()
        text = self.bodies(conn) + "\n".join(r[0] for r in conn.execute("SELECT text FROM catalog"))
        # The child (a class, a child's title "కు.") is hidden everywhere ...
        self.assertNotIn("ఢంకిణి", text)
        # ... adults' bylines stay, and nothing is withheld whole
        self.assertIn("సహకారం : ఝ. ", text)
        self.assertIn("ఫలానా, నగరం.", text)
        self.assertEqual(conn.execute("SELECT count(*) FROM catalog WHERE kind = 'author'").fetchone()[0], 0)
        credits = dict(conn.execute("SELECT article_id, credit FROM articles WHERE edition_id LIKE '2002-%'"))
        self.assertEqual(list(credits.values()), ["individual", "individual", "individual", None])
        residual = manifest["privacy"]["residual"]
        self.assertEqual(set(residual.values()), {0})
        self.assertLessEqual({"child_byline_titles", "child_sequences", "local_names"}, set(residual))
        self.assertNotIn("withheld_bodies", residual)
        # The poem keeps its text and title; its byline ("<name>,", a class, "<town>.") goes.
        rows = {r[0]: r[1:] for r in conn.execute("SELECT article_id, title, body FROM articles")}
        self.assertEqual(rows["2002-01-a01"], ("శీర్షిక", "చిన్న కవిత పంక్తి\n"))
        self.assertEqual(rows["2002-02-a01"][1], "నా అనుభవం ఇది. … గారు చెప్పారు.\n")
        self.assertEqual(manifest["privacy"]["child_rule_pieces"]["child"], 2)
        self.assertEqual(manifest["meta"]["authors"], "names-shown-none")
        self.assertEqual(manifest["privacy"]["review_items"], 0)
        review = json.loads((self.tmp / "out" / "privacy_review.json").read_text(encoding="utf-8"))
        self.assertEqual(review["items"], [])

    def test_a_common_word_that_is_also_a_childs_name_stays(self):
        manifest, conn = self.run_export()
        # The child's byline line goes ...
        self.assertNotIn("ఝంపక", conn.execute("SELECT body FROM articles WHERE article_id = '2002-01-a01'").fetchone()[0])
        # ... but the common word stays everywhere else, also on a short line of its own.
        self.assertEqual(conn.execute("SELECT count(*) FROM articles WHERE body LIKE 'ఝంపక%'").fetchone()[0], 14)
        self.assertEqual(conn.execute("SELECT count(*) FROM articles WHERE body LIKE '%ఝంపక%'").fetchone()[0], 26)
        self.assertEqual(manifest["privacy"]["lines_dropped"]["name_line"], 0)

    def test_the_catalogue_credits_its_named_authors(self):
        manifest, conn = self.run_export("--catalogue-json", str(self.catalogue))
        rows = {r[0]: r[1:] for r in conn.execute("SELECT article_id, credit, credit_names, body FROM articles")}
        serial = rows["2002-01-a02"]
        self.assertEqual(serial[0], "serial")  # "serial" is the API's word for a named author
        self.assertEqual(json.loads(serial[1]), ["ఝ. టుంకిరి ఫలానా"])
        self.assertIn("ఝ. టుంకిరి ఫలానా, నగరం.", serial[2])
        self.assertEqual(rows["2002-02-a01"][0], "individual")
        self.assertNotIn("ఢంకిణి", self.bodies(conn))  # the child
        authors = [r[0] for r in conn.execute("SELECT text FROM catalog WHERE kind = 'author'")]
        self.assertEqual(authors, ["ఝ. టుంకిరి ఫలానా"])
        self.assertEqual(manifest["meta"]["authors"], "names-shown-catalogue:1")
        self.assertEqual(manifest["credits"]["serial"], 1)

    def test_readers_sections_are_searchable_and_uncredited_bylines_stay(self):
        manifest, conn = self.run_export("--catalogue-json", str(self.catalogue))
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT article_id, title, body FROM articles WHERE edition_id LIKE '2005-%'")}
        # A readers' section keeps its text and title.
        self.assertEqual(rows["2005-01-a01"][0], "మీ పేజీ")
        self.assertIn("నా కవిత పంక్తి ఇక్కడ ఉంది అందరికీ.", rows["2005-01-a01"][1])
        # An adult's byline the catalogue does not credit stays in the text.
        self.assertEqual(rows["2005-02-a01"][1],
                         "వ్యాసం పంక్తి ఇక్కడ ఉంది అందరికీ తెలుసు.\nసహకారం : ఝ. టుంకిరి ఫలానా, నగరం.\n")
        self.assertEqual(manifest["protection"], "built-in")
        review = json.loads((self.tmp / "out" / "privacy_review.json").read_text(encoding="utf-8"))
        self.assertEqual(review["items"], [])
        self.assertTrue((self.tmp / "out" / "review.html").exists())

    def test_front_matter_is_searchable_without_contact_details(self):
        manifest, conn = self.run_export()
        rows = dict(conn.execute("SELECT article_id, body FROM articles WHERE edition_id = '2006-01'"))
        # the contents line keeps the drawing's title, not the child's name; the phone line goes
        self.assertEqual(rows, {"2006-01-a01": "విషయసూచిక\nగణపతి - చి॥ …\n",
                                "2006-01-a02": "ఒక ప్రకటన పంక్తి ఇక్కడ ఉంది.\n"})
        self.assertEqual(manifest["contact_details"],
                         {"email": 1, "phone": 1, "bank": 0, "address": 0, "lines": 2, "left": 0})
        # Contact details go even from an unscrubbed local export.
        manifest, conn = self.run_export("--keep-bylines")
        text = self.bodies(conn)
        self.assertIn("విషయసూచిక", text)
        self.assertNotIn(MAIL, text)
        self.assertNotIn(MOBILE, text)
        self.assertEqual(manifest["contact_details"]["left"], 0)

    def test_child_names_go_everywhere_and_adults_with_a_class_stay(self):
        pad = "ఈ పొడవైన వాక్యం ఇక్కడ ఉంది, ఇది చాలా సాధారణమైన వాక్యం అని మనకు తెలుసు, అందరికీ తెలుసు. "
        articles = [
            {"id": "01_report", "edition": "2007-01",
             "body": pad + "పాటల పోటీలో బాలికల విభాగంలో చి॥ ఢంకిణి ఝుంఝుమ గెలిచింది.\n"},
            {"id": "02_note", "edition": "2007-02", "body": "ఢంకిణికి మా అభినందనలు, ఇంకా బాగా పాడాలి.\n"},
            {"id": "03_page", "edition": "2007-02", "title": "మీ పేజీ - ఢంకిణి బొమ్మ",
             "body": "బొమ్మ గురించి ఒక పంక్తి ఇక్కడ ఉంది అందరికీ.\n"},
            {"id": "04_serial", "edition": "2007-03", "authors": ["ఝ. టుంకిరి ఫలానా"],
             "body": "స్వామి కథ ఈ నెల కొనసాగుతుంది.\nఝ. టుంకిరి ఫలానా, నగరం.\n"},
            # a children's section: the drawing's text stays, the child's byline goes
            {"id": "05_drawing", "edition": "2007-04", "title": "నా బొమ్మ",
             "body": "నా బొమ్మ గురించి ఒక పంక్తి ఇక్కడ ఉంది అందరికీ.\nగోరింక టుంటుంకి,\nనగరం.\n"},
            # a guru who teaches a class: the adult marker wins
            {"id": "06_guru", "edition": "2007-04", "title": "నా అనుభవం",
             "body": "బాలవికాస్ తరగతి గురించి ఒక పంక్తి ఇక్కడ ఉంది అందరికీ.\n"
                     "శ్రీమతి ఖంఖణి ఢుంఢుమ, 8వ తరగతి బాలవికాస్ గురువు, నగరం.\n"},
        ]
        catalog = [("c1", "2007-02", "03_page", "heading", "ఢంకిణి బొమ్మ", 1),
                   ("c2", "2007-03", "04_serial", "author", "ఝ. టుంకిరి ఫలానా", 1)]
        self.db = self.tmp / "src2.db"
        make_source(self.db, articles, catalog)
        self.catalogue.write_text(json.dumps({"authors": [{
            "id": "a-serial", "name": "ఝ. టుంకిరి ఫలానా",
            "entries": [{"edition": "2007-03", "ref": x.article_ref("2007-03", "04_serial"), "page": 1}],
        }]}, ensure_ascii=False), encoding="utf-8")
        manifest, conn = self.run_export("--catalogue-json", str(self.catalogue))
        text = self.bodies(conn) + "\n".join(r[0] for r in conn.execute("SELECT text FROM catalog"))
        for word in ("ఢంకిణి", "ఝుంఝుమ", "గోరింక", "టుంటుంకి"):
            self.assertNotIn(word, text, word)
        self.assertIn("ఝ. టుంకిరి ఫలానా, నగరం.", text)
        self.assertIn("శ్రీమతి ఖంఖణి ఢుంఢుమ, 8వ తరగతి బాలవికాస్ గురువు, నగరం.", text)
        rows = {r[0]: r[1:] for r in conn.execute("SELECT article_id, title, body FROM articles")}
        self.assertEqual(rows["2007-02-a02"][0], "మీ పేజీ - … బొమ్మ")
        self.assertEqual(rows["2007-04-a01"][0], "నా బొమ్మ")
        self.assertIn("నా బొమ్మ గురించి ఒక పంక్తి ఇక్కడ ఉంది అందరికీ.", rows["2007-04-a01"][1])
        privacy = manifest["privacy"]
        self.assertEqual(privacy["child_rule_pieces"]["children"], 1)
        self.assertGreaterEqual(privacy["child_words_blanked"], 1)
        self.assertEqual(set(privacy["residual"].values()), {0})

    def test_plain_list_of_named_authors(self):
        names = self.tmp / "names.txt"
        names.write_text("# named authors\nఝ. టుంకిరి ఫలానా\n", encoding="utf-8")
        manifest, conn = self.run_export("--catalogue-json", str(names))
        credit = conn.execute("SELECT credit, credit_names FROM articles WHERE article_id = '2002-01-a02'").fetchone()
        self.assertEqual(credit, ("serial", '["ఝ. టుంకిరి ఫలానా"]'))
        self.assertEqual(manifest["meta"]["authors"], "names-shown-list:1")

    def test_catalogue_without_named_authors_credits_nobody(self):
        self.catalogue.write_text(json.dumps({"authors": [
            {"id": "individual", "name": "ఝ. టుంకిరి ఫలానా", "author": None, "contribution": "individual"},
            {"id": "x", "name": "ఝ. టుంకిరి ఫలానా", "visibility": "review"},
        ]}, ensure_ascii=False), encoding="utf-8")
        manifest, conn = self.run_export("--catalogue-json", str(self.catalogue))
        self.assertEqual(manifest["named_authors"]["skipped_not_named"], 2)
        self.assertEqual(conn.execute("SELECT count(*) FROM catalog WHERE kind = 'author'").fetchone()[0], 0)
        credit = conn.execute("SELECT credit, credit_names FROM articles WHERE article_id = '2002-01-a02'").fetchone()
        self.assertEqual(credit, ("individual", None))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_load_gate_needs_this_exports_data_version(self):
        manifest, _ = self.run_export("--catalogue-json", str(self.catalogue), "--local-authors", str(self.local))
        self.assertEqual(manifest["privacy"]["running_text_policy"]["adults"], "keep")
        # A review list with one place (the real export lists titles left blank).
        path = self.tmp / "out" / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["privacy"]["review_items"] = 1
        path.write_text(json.dumps(manifest), encoding="utf-8")
        series = self.tmp / "series.json"
        series.write_text(json.dumps({"settings": {"running_text_names": "children_and_hidden"}}), encoding="utf-8")
        load = [shutil.which("node"), str(SCRIPTS / "load-d1.mjs"), "--check", "--dir", str(self.tmp / "out"),
                "--series-json", str(series)]
        version = manifest["meta"]["data_version"]

        def code(*args: str) -> int:
            return subprocess.run([*load, *args], capture_output=True).returncode

        self.assertEqual(code(), 1)
        self.assertEqual(code("--reviewed"), 1)
        self.assertEqual(code("--reviewed=000000000000"), 1)
        self.assertEqual(code(f"--reviewed={version}"), 0)
        reviewed = self.tmp / "out" / "reviewed.json"
        reviewed.write_text(json.dumps({"data_version": version, "privacy_review_sha256": "0" * 64}))
        self.assertEqual(code(), 1)
        reviewed.write_text(json.dumps({"data_version": version, "privacy_review_sha256": manifest["privacy_review_sha256"]}))
        self.assertEqual(code(), 0)
        # Any privacy residual left (a new kind included) refuses the load.
        saved = path.read_text(encoding="utf-8")
        changed = json.loads(saved)
        changed["privacy"]["residual"]["child_words"] = 1
        path.write_text(json.dumps(changed), encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 1)
        path.write_text(saved, encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 0)
        # The independent sweep: missing, for another export, or with a
        # finding refuses the load.
        sweep_path = self.tmp / "out" / "sweep.json"
        sweep = sweep_path.read_text(encoding="utf-8")
        sweep_path.unlink()
        self.assertEqual(code(f"--reviewed={version}"), 1)
        for change in ({"data_sha256": "0" * 64}, {"findings": {"marker_pairs": 1}, "ok": False},
                       {"reference": {"local_names": None}}):
            sweep_path.write_text(json.dumps({**json.loads(sweep), **change}), encoding="utf-8")
            self.assertEqual(code(f"--reviewed={version}"), 1, change)
        # an older sweep that did not check a kind refuses too
        old = json.loads(sweep)
        del old["findings"]["kin_named"]
        sweep_path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 1)
        sweep_path.write_text(sweep, encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 0)
        # The running-text policy: the export's must be the one series.json sets.
        series.write_text(json.dumps({"settings": {"running_text_names": "unnamed"}}), encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 1)
        series.unlink()
        self.assertEqual(code(f"--reviewed={version}"), 1)
        series.write_text(json.dumps({"settings": {}}), encoding="utf-8")
        self.assertEqual(code(f"--reviewed={version}"), 0)  # unset: the default, keep
        with open(self.tmp / "out" / "privacy_review.json", "a", encoding="utf-8") as fh:
            fh.write(" ")
        self.assertEqual(code(f"--reviewed={version}"), 1)

    def test_running_text_policy_from_series_json(self):
        series = self.tmp / "series.json"
        series.write_text(json.dumps({"settings": {"running_text_names": "unnamed"}}), encoding="utf-8")
        manifest, _ = self.run_export("--catalogue-config", str(series))
        self.assertEqual(manifest["privacy"]["running_text_policy"],
                         {"adults": "blank", "from": "series.json", "series_json": "unnamed"})
        manifest, _ = self.run_export("--catalogue-config", str(series), "--running-text-adults", "keep")
        self.assertEqual(manifest["privacy"]["running_text_policy"]["from"], "command line")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_load_gate_needs_the_hidden_list(self):
        manifest, _ = self.run_export("--catalogue-json", str(self.catalogue))
        self.assertFalse(manifest["privacy"]["local_authors"]["loaded"])
        load = [shutil.which("node"), str(SCRIPTS / "load-d1.mjs"), "--check", "--dir", str(self.tmp / "out"),
                f"--reviewed={manifest['meta']['data_version']}"]
        self.assertEqual(subprocess.run(load, capture_output=True).returncode, 1)


STORY = "ఒక ఊరిలో ఒక రాజు ఉండేవాడు. అతనికి ముగ్గురు కొడుకులు ఉండేవారు అని కథ."


def withheld(lines: list[str], title: str = "శీర్షిక") -> str | None:
    return x.withheld_kind(title, None, lines, x.default_protection())


class WithheldByDefault(unittest.TestCase):
    def test_competition_entry_under_a_group_label(self):
        lines = ["మొదటి బహుమతి పొందిన మొదటి వర్గంలోని బొమ్మల కథ", "ఝంపక కథ", STORY]
        self.assertEqual(withheld(lines), "competition")
        self.assertEqual(x.withheld_title("competition", "ఝంపక కథ", None, x.default_protection()),
                         "పోటీ రచన")

    def test_child_bylines_at_the_end_or_in_latin(self):
        self.assertEqual(withheld([STORY, "ఝంపక టుంకిరి,", "7వ తరగతి, నగరం."]), "child")
        self.assertEqual(withheld([STORY, "Jhampaka Tunkiri (B.V student)"]), "child")
        self.assertEqual(withheld(["నేను 5వ తరగతి చదువుతున్నాను.", STORY]), "child")
        self.assertEqual(withheld([STORY], title="నా బాలవికాస్"), "child")

    def test_not_a_child_piece(self):
        # A play's speaker, one's own age remembered, prose about a class.
        self.assertIsNone(withheld(["స్టూడెంట్ 1 : గురువుగారూ, ఇది ఏమిటి?", STORY]))
        self.assertIsNone(withheld([STORY, "నా 12వ తరగతిలో ఇది జరిగింది."]))
        self.assertIsNone(withheld([STORY, "ఆ రోజు 5వ తరగతి పిల్లలు పాటలు పాడారు. అందరూ సంతోషించారు."]))
        self.assertIsNone(withheld([STORY, "ఝ. టుంకిరి ఫలానా, నగరం."]))

    def test_childrens_section_but_not_readers_section(self):
        self.assertEqual(withheld([STORY], title="నా బొమ్మ"), "protected")
        self.assertIsNone(withheld([STORY], title="మీ పేజీ"))


def default_drops(body: str, **kw) -> list[tuple[str, str]]:
    return [(body[s:e].strip(), r) for s, e, r in x.default_byline_edits(body, x.Places(), **kw)]


class DroppedByDefault(unittest.TestCase):
    LONG = "ఈ వ్యాసంలో స్వామి చెప్పిన మాటలు ఇక్కడ ఉన్నాయి, అవి అందరికీ ఉపయోగపడతాయి అని మా నమ్మకం."

    def test_credit_lines_go(self):
        for line in ("సమర్పణ : ఝ. టుంకిరి, నగరం.", "బొమ్మ : ఢంకిణి ఫలానా, నగరం.", "సమర్పణః శ్రీ ఢంకిణి ఫలానా",
                     "సేకరణ, సమర్పణ శ్రీ ఢంకిణి ఫలానా, నగరం."):
            body = f"{self.LONG}\n{line}\n{self.LONG}\n"
            self.assertEqual([r for _, r in default_drops(body)], ["byline_default"], line)

    def test_a_credit_at_the_end_of_a_long_line_is_cut(self):
        body = f"{self.LONG} సమర్పణ : ఝ. ఢంకిణి, నగరం.\n"
        drops = x.default_byline_edits(body, x.Places())
        self.assertEqual([r for *_, r in drops], ["credit_cut"])
        out = x.apply_edits(body, [(s, e, "") for s, e, _ in drops])[0]
        self.assertNotIn("ఢంకిణి", out)
        self.assertIn("అని మా నమ్మకం.", out)

    def test_name_and_place_lines_go(self):
        for line in ("ఝ. ఢంకిణి, నగరం.", "ఢంకిణి ఫలానా, బి.వి. గురువు, నగరం.", "హెచ్. ఢంకిణి, హైదరాబాద్."):
            body = f"{self.LONG}\n\n{line}\n"
            self.assertTrue(default_drops(body), line)

    def test_the_credited_serial_authors_byline_stays(self):
        body = f"{self.LONG}\nఝ. టుంకిరి ఫలానా, నగరం.\n"
        keep = re.compile(r"టుంకిరి ఫలానా")
        self.assertEqual(default_drops(body, keep_line=keep.search), [])

    def test_prose_with_commas_stays(self):
        body = f"{self.LONG}\nఆకాశం, భూమి, నీరు.\n{self.LONG}\n"
        self.assertEqual(default_drops(body), [])


def flagged(body: str) -> list[tuple[str, str]]:
    return [(body[s:e].strip(), r) for s, e, r in x.flagged_lines(body)]


class FlaggedLines(unittest.TestCase):
    def test_winners_paragraph(self):
        body = (STORY + "\n\nబహుమతి పొందినవాళ్ళు :-\n1. ఝంపక\n-\nనగరం\n2. ఢంకిణి ఫలానా\n-\nఊరు\n\n" + STORY + "\n")
        got = flagged(body)
        self.assertEqual({r for _, r in got}, {"winners_block"})
        kept_text = x.apply_edits(body, [(s, e, "") for s, e, _ in x.flagged_lines(body)])[0]
        self.assertNotIn("ఝంపక", kept_text)
        self.assertNotIn("ఢంకిణి", kept_text)
        self.assertIn(STORY, kept_text)

    def test_letter_signature_and_mail_header(self):
        body = STORY + "\nఇట్లు,\nమీ ఝంపక\nనగరం.\n"
        kept_text = x.apply_edits(body, [(s, e, "") for s, e, _ in x.flagged_lines(body)])[0]
        self.assertNotIn("ఝంపక", kept_text)
        body = "From : Jhampaka Tunkiri\nSent: Monday\n" + STORY + "\n"
        kept_text = x.apply_edits(body, [(s, e, "") for s, e, _ in x.flagged_lines(body)])[0]
        self.assertNotIn("Jhampaka", kept_text)


class MyNameAndRunningText(unittest.TestCase):
    def test_my_name_with_initials_even_if_a_common_word_and_my_village(self):
        found = inline("నా పేరు ఝ. ఢంకిణి. మా ఊరు గోరింకపల్లి. నేను బడికి వెళ్తాను.", common=("ఢంకిణి",),
                       piece="children")
        self.assertEqual(found, [("my_name", "ఝ. ఢంకిణి"), ("my_name", "గోరింకపల్లి")])

    def test_a_riddle_is_not_a_name(self):
        self.assertEqual(inline("నా పేరు చెప్తారా? నేను ఒక పండును."), [])

    def test_running_text_adults_switch(self):
        text = "సభలో శ్రీమతి ఢంకిణి గారు మాట్లాడారు."
        self.assertEqual(inline(text), [])
        self.assertEqual(set(inline(text, adults="blank")), {("adult_named", "ఢంకిణి")})

    def test_blanks_take_name_pieces_and_merge(self):
        self.assertEqual(x.tidy_blanks("అభివృద్ధి పథంలో … సాయి")[0], "అభివృద్ధి పథంలో …")
        self.assertEqual(x.tidy_blanks("సాయి… … కుమార్ వచ్చాడు")[0], "… వచ్చాడు")
        # the text's own ellipsis is left alone
        own = "ఓం శ్రీ … సాయి"
        self.assertEqual(x.tidy_blanks(own, keep={own.index("…")})[0], own)


class ChildrenInRunningText(unittest.TestCase):
    """Children named in running text (always blanked, whatever the adults'
    policy). Words the fixtures use as ordinary words are declared common."""

    PROSE = ("ఆ", "రోజు", "పాట", "బహుమతిని", "ఇచ్చారు", "చూశాను", "చాలా", "బాగా", "కూడా", "వచ్చింది", "వచ్చారు")

    def found(self, text: str, *more: str) -> set[tuple[str, str]]:
        return set(inline(text, common=self.PROSE + more))

    def test_name_before_ane_and_a_child_noun(self):
        self.assertEqual(self.found("ఆ రోజు ఢంకిణి అనే అబ్బాయి పాట పాడాడు."), {("child_named", "ఢంకిణి")})
        self.assertEqual(self.found("బహుమతిని ఝంపక అనే విద్యార్థికి ఇచ్చారు."), {("child_named", "ఝంపక")})
        # a two-word name over a line break (in a guru's account), and a list before it
        self.assertEqual(self.found("మా క్లాసులో ఫలానా\nఢంకిణి అనే పాప ఉండేది."),
                         {("child_named_real", "ఫలానా\nఢంకిణి")})
        self.assertEqual({t for _, t in self.found("ఝంపక, టుంకిరి, ఢంకిణి అనే పిల్లలు పాటలు పాడారు.")},
                         {"ఝంపక", "టుంకిరి", "ఢంకిణి"})

    def test_the_span_starts_at_the_name(self):
        # not inside a word, not across a sentence's end, not the clause before a list
        got = self.found("బహుమతులు ఇచ్చారు. కానీ ఢంకిణి అనే పిల్లవాడు రాలేదు.")
        self.assertEqual(got, {("child_named", "ఢంకిణి")})
        got = self.found("బాలవికాస్ గురువుగా నేను చూశాను, గోరింక అనే అమ్మాయి ముందు ఉండేది.")
        self.assertEqual({t for _, t in got}, {"గోరింక"})

    def test_a_common_word_only_in_a_real_childs_account(self):
        self.assertEqual(inline("ఒక ఊరిలో గోరింక అనే అబ్బాయి ఉండేవాడు.", common=("గోరింక", "ఒక", "ఊరిలో")), [])
        got = inline("బాలవికాస్ క్లాసులో గోరింక అనే అబ్బాయి వచ్చాడు.", common=("గోరింక", "క్లాసులో"))
        self.assertEqual(got, [("child_named_real", "గోరింక")])

    def test_the_writers_own_children_and_kin(self):
        # in a parent's or a child's piece
        kin = {"piece": "parent"}
        self.assertEqual(set(inline("మా పిల్లలు ఇద్దరు (ఝంపక, టుంకిరి) వచ్చారు.", common=self.PROSE, **kin)),
                         {("kin_name", "ఝంపక"), ("kin_name", "టుంకిరి")})
        self.assertEqual(set(inline("ఆ రోజు మా చెల్లెలు\nఢంకిణి కూడా వచ్చింది.", common=self.PROSE, piece="children")),
                         {("kin_name", "ఢంకిణి")})
        # an adult's account names their family: shown
        self.assertEqual(self.found("మా పిల్లలు ఇద్దరు (ఝంపక, టుంకిరి) వచ్చారు."), set())

    def test_kin_words_that_are_not_a_name(self):
        for text in ("మా పిల్లలు పాల్గొనే భాగ్యం కలిగింది.", "నా కొడుకు చనిపోయిన తరువాత.", "మా పాప కాలికి దెబ్బ తగిలింది.",
                     "తన పాపాలను పోగొట్టుకున్నాడు.", "మా పాపాలు పోవాలి."):
            self.assertEqual([r for r in inline(text) if r[0] == "kin_name"], [], text)
        # someone else's son in a story: only in a bracket or a list of two or more
        self.assertEqual(self.found("అతని కుమారుడు ఝంపక రాజు అయ్యాడు.", "రాజు"), set())
        self.assertEqual({t for _, t in inline("వాళ్ళ పిల్లలు ఝంపక, టుంకిరి.", common=self.PROSE, piece="parent")},
                         {"ఝంపక", "టుంకిరి"})

    def test_a_role_in_a_play_and_a_girl_whose_name_is(self):
        self.assertEqual(self.found("కృష్ణుని పాత్ర వేస్తున్న ఝంపక చాలా బాగా నటించాడు.", "కృష్ణుని"),
                         {("child_role", "ఝంపక")})
        self.assertEqual(self.found("ఒక అమ్మాయి పేరు ఢంకిణి. ఆమె బాగా చదివేది."), {("child_name_is", "ఢంకిణి")})


class MoreLinesDropped(unittest.TestCase):
    LONG = DroppedByDefault.LONG
    COMMON = {w: x.COMMON_WORD_DF + 1 for w in ("ఢంకిణి", "ఫలానా", "ఊరు")}

    def test_bylines_at_a_lines_end_sign_offs_and_roles(self):
        self.assertEqual(default_drops(f"{self.LONG}        ఢంకిణి ఫలానా, నగరం.\n{self.LONG}\n"),
                         [("ఢంకిణి ఫలానా, నగరం.", "tail_byline")])
        for line in ("- ఆశీస్సులతో - ఢంకిణి.", "ఢంకిణి (ఉపాధ్యాయిని), నగరం."):
            self.assertEqual(default_drops(f"{self.LONG}\n{line}\n{self.LONG}\n"), [(line, "byline_default")], line)

    def test_a_title_of_address_and_roles_at_the_top(self):
        body = f"శ్రీమతి ఢంకిణి ఫలానా,\nకన్వీనర్,\nనగరం.\n{self.LONG}\n{self.LONG}\n"
        self.assertEqual([t for t, _ in default_drops(body)], ["శ్రీమతి ఢంకిణి ఫలానా,", "కన్వీనర్,", "నగరం."])

    def test_a_name_the_catalogue_does_not_name(self):
        body = f"{self.LONG}\n\nఢంకిణి ఫలానా, ఊరు.\n\n{self.LONG}\n"
        self.assertEqual(default_drops(body, word_articles=self.COMMON), [])  # common words alone: kept
        seqs = {("ఢంకిణి", "ఫలానా")}
        self.assertEqual(default_drops(body, word_articles=self.COMMON, name_seqs=seqs),
                         [("ఢంకిణి ఫలానా, ఊరు.", "byline_default")])
        # an adult named in running text (before గారు) stays
        talk = f"{self.LONG}\nశ్రీమతి ఢంకిణి ఫలానా గారు మాట్లాడారు.\n{self.LONG}\n"
        self.assertEqual(default_drops(talk, word_articles=self.COMMON, name_seqs=seqs), [])

    def test_review_list_names_skip_committees_and_the_guru_mantra(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "authors_review.csv"
            path.write_text("status,name,name_variants\nreview,ఢంకిణి ఫలానా,ఢ. ఫలానా\nreview,శ్రీ సత్యసాయి సేవా సమితి,\n"
                            "review,గురవే నమః,\nreview,ఝంపక,\npublished,టుంకిరి ఫలానా,\n", encoding="utf-8")
            self.assertEqual(x.load_review_names(path), {("ఢంకిణి", "ఫలానా")})
        self.assertEqual(x.load_review_names(None), set())

    def test_a_list_of_children_and_prize_results(self):
        body = f"{STORY}\n\nఈ పోటీలో ఝంపక, టుంకిరి, ఢంకిణి, ఫలానా\nమొదలైన చాలామంది పిల్లలు బొమ్మలు వేశారు.\n\n{STORY}\n"
        self.assertEqual({r for _, r in flagged(body)}, {"child_list"})
        self.assertEqual(flagged(f"{STORY}\n\nఅటువంటి పిల్లలు, అందరూ, ఎప్పుడూ మంచివారు.\n\n{STORY}\n"), [])
        body = (f"{STORY}\n\nమొదటి బహుమతి “గోరింక కథ” ఢంకిణి, ఊరు\n"
                f"రెండవ బహుమతి : “ఝంపక పాట” టుంకిరి, నగరం\n\n{STORY}\n")
        kept_text = x.apply_edits(body, [(s, e, "") for s, e, _ in x.flagged_lines(body)])[0]
        for word in ("గోరింక", "ఢంకిణి", "ఝంపక", "టుంకిరి"):
            self.assertNotIn(word, kept_text, word)

    def test_lines_left_as_only_blanks_and_initials(self):
        body = "మొదటి పంక్తి.\n… ఝ.\nతస్మై శ్రీ …\n"
        self.assertEqual([body[s:e] for s, e, _ in x.residue_edits(body)], ["… ఝ.\n"])

    def test_the_guru_mantra_is_not_a_name(self):
        self.assertTrue(x.is_stop("గురవే") and x.is_stop("నమః"))

    def test_verse_and_riddles_are_not_names(self):
        self.assertIsNone(x.protected_name_line("ఝంపక పసుపు నోము - లక్షణముగ నీవు"))
        self.assertEqual(x.protected_name_line("ఝంపక టుంకిరి - నగరం"), "ఝంపక టుంకిరి")
        riddle = "పజిల్\nనా పేరు చెప్తారా?\n\nనా పేరుకు 16 అక్షరాలు. క్రింది ఆధారాలతో నాపేరు కనుక్కోండి.\n"
        self.assertEqual(x.child_name_parts(riddle, False, x.default_protection(), x.Approved([], {}), {}, set()), [])
        self.assertEqual(inline("నా పేరు తారా. నేను బడికి వెళ్తాను.", piece="children"), [("my_name", "తారా")])


class MorePiecesWithheld(unittest.TestCase):
    def test_a_parent_signed_piece(self):
        self.assertEqual(withheld([STORY, "ఢంకిణి ఫలానా, పేరెంట్, నగరం."]), "parent")
        self.assertEqual(x.withheld_title("parent", "శీర్షిక", None, x.default_protection()), "పాఠకుల రచన")

    def test_a_childs_byline_inside_a_long_piece(self):
        lines = [STORY] * 14 + ["ఝంపక, 5వ తరగతి"] + [STORY] * 14
        self.assertIsNone(withheld(lines))  # in the middle of a paragraph: text
        self.assertEqual(x.withheld_kind("శీర్షిక", None, lines, x.default_protection(), ends={14}), "child")
        self.assertEqual(withheld([STORY, "ఝంపక, గ్రూప్ 3 విద్యార్థిని"]), "child")

    def test_a_merged_childs_piece_title_and_byline(self):
        # A piece the index merged in: its title opens a paragraph, its byline follows.
        lines = [STORY] * 10 + ["నా బడి", "ఝంపక టుంకిరి, బాలవికాస్ విద్యార్థిని, నగరం.", STORY] + [STORY] * 10
        self.assertEqual(x.withheld_kind("శీర్షిక", None, lines, x.default_protection(), ends={9}), "child")
        lines = [STORY] * 10 + ["- ఝ. టుంకిరి, 6వ తరగతి, ఊరు."] + [STORY] * 10  # dash-led, anywhere
        self.assertEqual(withheld(lines), "child")


class UnclearedAdultsFolded(unittest.TestCase):
    def test_vowel_length_and_near_misses(self):
        lb = x.LocalBlanker([(["ఢ. ఝుంఝుమ"], "ఊరు")])
        self.assertNotIn("ఝూంఝుమ", lb.blank("సభలో ఢ. ఝూంఝుమ గారు మాట్లాడారు.")[0])  # vowel length
        self.assertNotIn("ఝుంఝుణ", lb.blank("సభలో ఢ. ఝుంఝుణ మాట్లాడారు.")[0])  # one letter, after initials
        self.assertEqual(lb.blank("ఝుంఝుణ, ఊరు.")[0], "…, ఊరు.")  # one letter, before their place
        self.assertEqual(lb.blank("ఝుంఝుణ వచ్చాడు."), ("ఝుంఝుణ వచ్చాడు.", 0))  # alone: another word
        self.assertTrue(x.within_one_edit(x.fold("ఝూంఝుమా"), x.fold("ఝుంఝుమ")))


class RunningTextPolicy(unittest.TestCase):
    def test_one_switch_in_series_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "series.json"
            for setting, want in (("children_and_uncleared", "keep"), ("unnamed", "blank")):
                path.write_text(json.dumps({"settings": {"running_text_names": setting}}), encoding="utf-8")
                self.assertEqual(x.RUNNING_TEXT_NAMES[x.running_text_setting(path)], want)
            path.write_text(json.dumps({"settings": {"running_text_names": "everyone"}}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                x.running_text_setting(path)
        self.assertIsNone(x.running_text_setting(None))


def drops(body: str, kind: str | None = None) -> list[tuple[str, str]]:
    return [(body[s:e].strip(), r) for s, e, r in x.child_drops(body, kind)]


class NamesShown(unittest.TestCase):
    """Names are shown; only a name next to a clear child marker goes."""

    def test_an_adult_marker_wins_over_a_child_marker(self):
        for line in ("శ్రీమతి ఢంకిణి ఫలానా, 8వ తరగతి ఉపాధ్యాయిని", "ఢంకిణి ఫలానా, బాలవికాస్ గ్రూప్ 3 గురువు, నగరం.",
                     "సమర్పణః ఢంకిణి ఫలానా, గ్రూపు3 బాలవికాస్ గురువు,", "ఢంకిణి ఫలానా గారు, 8వ తరగతి, నగరం."):
            self.assertTrue(x.adult_byline(line), line)
            self.assertFalse(x.child_byline_line(line), line)
        self.assertTrue(x.child_byline_line("ఢంకిణి ఫలానా, 8వ తరగతి, నగరం."))
        # a former or college student is not clearly a child
        self.assertEqual(drops(f"{STORY}\nఢంకిణి ఫలానా, బాలవికాస్ పూర్వ విద్యార్థిని, నగరం.\n"), [])
        self.assertEqual(drops(f"{STORY}\nఢంకిణి ఫలానా, నగరం కళాశాల విద్యార్థిని, ఊరు.\n"), [])

    def test_an_age_counts_only_in_a_byline(self):
        for line in ("రాముడు 14సం॥ అరణ్య వాసం చేశాడు.", "సత్యానికి 12 సంవత్సరాల వయస్సు అప్పుడు.",
                     "బాల వికాస్\u200cలో నా 9సం॥రాల ప్రయాణం"):
            self.assertFalse(x.child_byline_line(line), line)
            self.assertEqual(inline(f"{STORY} {line}"), [], line)

    def test_a_title_above_a_childs_byline_stays(self):
        body = "బాల వికాస్\u200cలో నా 9సం॥రాల ప్రయాణం\n\nఢంకిణి ఫలానా, గ్రూప్ 4, నగరం.\n" + STORY + "\n"
        got = drops(body)
        self.assertEqual([t for t, _ in got], ["ఢంకిణి ఫలానా, గ్రూప్ 4, నగరం."])
        # a name line running on into the class line goes with it
        self.assertEqual([t for t, _ in drops(f"{STORY}\nఢంకిణి ఫలానా,\n7వ తరగతి, నగరం.\n")],
                         ["ఢంకిణి ఫలానా,", "7వ తరగతి, నగరం."])

    def test_a_student_byline_without_a_class_number(self):
        self.assertEqual(drops(f"{STORY}\nసమర్పణ : ఢంకిణి ఫలానా, బాలవికాస్ గ్రూప్ ,\n{STORY}\n"),
                         [("సమర్పణ : ఢంకిణి ఫలానా, బాలవికాస్ గ్రూప్ ,", "student")])
        # running text about Balvikas groups is not a byline
        self.assertEqual(drops(f"{STORY}\nనిర్వహించబడతాయి. వీటిలో గ్రూప్ 1, 2, 3, విభాగాలలో\n{STORY}\n"), [])
        self.assertEqual(drops(f"{STORY}\nబాలవికాస్ విద్యార్థినీ, విద్యార్థులు పాల్గొన్నారు.\n"), [])

    def test_names_next_to_a_class_in_running_text(self):
        self.assertEqual(inline("మా ఊరిలో ఢంకిణి అనే 7వ తరగతి విద్యార్థి ఉండేవాడు.", ("మా", "ఊరిలో")),
                         [("child_grade", "ఢంకిణి")])
        self.assertIn(("child_grade", "ఢంకిణి"), inline(f"{STORY} ఝంపక, ఢంకిణి 9వ తరగతి.", ("కథ",)))
        # a sentence's last word before a full stop is not an initial
        self.assertNotIn("కథ", "".join(t for _, t in inline(f"{STORY} ఝంపక, ఢంకిణి 9వ తరగతి.", ("కథ",))))
        # a teacher with class numbers is not a child
        self.assertEqual(inline("8,9,10 తరగతుల పిల్లలకు శ్రీమతి ఢంకిణి బోధిస్తారు."), [])

    def test_sir_and_an_adult_after_a_blank_next_to_children(self):
        near = "\n(దాదాపుగా పిల్లలందరూ చేతులెత్తారు)\n"
        self.assertEqual(inline("మీకు సర్. ఝ.ఢ. టుంకిరి గారి గురించి తెలుసా?" + near), [])
        self.assertEqual(inline("మీకు సర్. ఝ.… గారి గురించి తెలుసా?" + near), [])

    def test_a_signature_before_a_childs_marker(self):
        self.assertEqual(inline("Loads of love to Swami...... -Jhampaka (B.V student)\n"),
                         [("child_signed", "Jhampaka")])

    def test_winners_after_a_quoted_entry_title(self):
        self.assertEqual(inline("మొదటి బహుమతి “గోరింక కథ” ఢంకిణి ఫలానా, నగరం.( మూడు సంవత్సరాల చందా)"),
                         [("winners", "ఢంకిణి ఫలానా, నగరం.")])
        self.assertEqual(inline("మొదటి బహుమతి “గోరింక కథ” శ్రీమతి ఢంకిణి, నగరం."), [])

    def test_a_list_closed_by_children(self):
        got = inline("ఆ ఊరి పిల్లలు ఝంపక, టుంకిరి, ఢంకిణి\nమొదలైన పిల్లలు ఒక గ్రూపుగా ఏర్పడ్డారు.", ("ఆ", "ఊరి"))
        self.assertEqual({t for _, t in got}, {"ఝంపక", "టుంకిరి", "ఢంకిణి"})
        self.assertEqual({r for r, _ in got}, {"child_list"})

    def test_illustration_credits(self):
        self.assertEqual([t for _, t in inline("బొమ్మలు : ఢంకిణి, రచన : ఝంపక, టుంకిరి.")],
                         ["ఢంకిణి", "ఝంపక", "టుంకిరి"])
        self.assertEqual(inline("బొమ్మలు : శ్రీమతి ఢంకిణి, నగరం"), [])


import privacy_sweep as ps  # noqa: E402


class SweepPatterns(unittest.TestCase):
    """privacy_sweep.py's own patterns (it shares no code with the exporter)."""

    def test_kin_needs_a_whole_kin_word_and_a_name_shape(self):
        def hit(text):
            return [m.group(3) for m in ps.KIN_SWEEP_RE.finditer(text) if m.group(2) or m.group(5)]
        self.assertEqual(hit("మా పిల్లలు (ఝంపక, టుంకిరి) వచ్చారు."), ["ఝంపక"])
        self.assertEqual(hit("మా చెల్లెలు ఢంకిణి."), ["ఢంకిణి"])
        self.assertEqual(hit("మా పాపాలు పోవాలి. తన పిల్లలు పెద్దవుతుండగా"), [])

    def test_list_closer_is_a_word_of_its_own(self):
        self.assertTrue(ps.LIST_CLOSE_RE.search("ఝంపక, టుంకిరి మొదలైన పిల్లలు"))
        self.assertFalse(ps.LIST_CLOSE_RE.search("అటువంటి పిల్లలు"))

    def test_adult_lines_quotes_and_acronyms_are_not_childrens_bylines(self):
        self.assertTrue(ps.adult_line("శ్రీమతి ఢంకిణి ఫలానా, 8వ తరగతి ఉపాధ్యాయిని"))
        self.assertTrue(ps.adult_line("ఢంకిణి ఫలానా, బాలవికాస్ గురువు, నగరం."))
        self.assertFalse(ps.adult_line("ఢంకిణి ఫలానా, 8వ తరగతి, నగరం."))
        self.assertEqual(ps.QUOTED_RE.sub(" ", "బాలవికాస్ విద్యార్థి - ‘నీట్’ (NEET) విజయం").split(),
                         ["బాలవికాస్", "విద్యార్థి", "-", "(", ")", "విజయం"])
        # a subscription period is not an age
        self.assertFalse(ps.CHILD_MARKER_RE.search("మొదటి బహుమతి (1సంవత్సరం చందా)"))
        self.assertTrue(ps.CHILD_MARKER_RE.search("ఝంపక (9సం॥)"))

    def test_a_winner_after_the_quoted_entry_title(self):
        def after(line):
            return [m.group(1).strip() for m in ps.PRIZE_TITLE_RE.finditer(line)]
        self.assertEqual(after("మొదటి బహుమతి “గోరింక కథ” ఢంకిణి, ఊరు"), ["ఢంకిణి"])
        self.assertEqual(after("మొదటి బహుమతి “గోరింక కథ” …, ఊరు"), ["…"])
        self.assertEqual(after("‘బంగారు పతకం’ గెలుచుకున్నది"), [])  # no prize word before the quote

    def test_a_list_closer_allows_one_word_between(self):
        self.assertTrue(ps.LIST_CLOSE_RE.search("ఝంపక, టుంకిరి మొదలైన చాలామంది పిల్లలు"))
        self.assertFalse(ps.LIST_CLOSE_RE.search("రంగోలి వంటి పోటీలలో మా పిల్లలు"))

    def test_folding_and_near_misses(self):
        self.assertEqual(ps.folded("ఝూంఝుమా"), ps.folded("ఝుంఝుమ"))
        self.assertTrue(ps.one_apart("ఝుంఝుమ", "ఝుంఝుణ"))
        self.assertTrue(ps.local_near_misses("ఢ. ఝుంఝుణ వచ్చారు.", [(["ఢ. ఝుంఝుమ"], "ఊరు")]))
        self.assertFalse(ps.local_near_misses("ఝుంఝుణ వచ్చారు.", [(["ఢ. ఝుంఝుమ"], "ఊరు")]))


class EverywhereEndToEnd(EndToEnd):
    """Children's names from a byline, and people hidden on request, go everywhere."""

    def setUp(self):
        super().setUp()
        pad = "ఈ పొడవైన వాక్యం ఇక్కడ ఉంది, ఇది చాలా సాధారణమైన వాక్యం అని మనకు తెలుసు, అందరికీ తెలుసు."
        articles = [
            {"id": "01_child", "edition": "2008-01", "body": f"{pad}\nఢంకిణి గోరింక,\n10వ తరగతి, నగరం.\n"},
            {"id": "02_glued", "edition": "2008-01", "body": f"{pad}\nసాయిఝంపక టుంకిరి,\n5వ తరగతి, ఊరు.\n"},
            {"id": "03_later", "edition": "2008-02",
             "body": f"{pad}\nగోరింక ఢంకిణి, నగరం.\n{pad} సభలో సాయిఝంపక టుంకిరి పాట పాడింది. {pad}\n"},
            {"id": "04_presenter", "edition": "2008-03",
             "body": f"{pad} సమర్పణ : ఢ. ఝుంఝుమ, నగరం.\n{pad} ఝుంఝుమ గారు చెప్పారు. ఝుంఝుమ గోరింక వచ్చారు.\n"},
            # An open piece titled with nothing but an uncleared adult's name.
            {"id": "05_titled", "edition": "2008-03", "title": "ఝుంఝుమ గోరింక", "body": f"{pad}\n"},
        ]
        self.db = self.tmp / "src3.db"
        make_source(self.db, articles)

    def test_names_gone_everywhere(self):
        manifest, conn = self.run_export("--local-authors", str(self.local))
        text = self.bodies(conn)
        for word in ("ఢంకిణి", "గోరింక", "ఝంపక", "టుంకిరి", "ఝుంఝుమ"):
            self.assertNotIn(word, text, word)
        self.assertNotIn("… సాయి", text)
        self.assertIn("సభలో", text)
        privacy = manifest["privacy"]
        self.assertEqual(set(privacy["residual"].values()), {0})
        self.assertTrue(privacy["local_authors"]["loaded"])
        self.assertEqual(privacy["child_rule_pieces"]["child"], 2)
        # Nothing of that title is left: listed for a person to restore a title.
        review = json.loads((self.tmp / "out" / "privacy_review.json").read_text(encoding="utf-8"))
        self.assertEqual([(i["reason"], i["article"]) for i in review["items"]], [("blank_title", "2008-03-a02")])
        sweep = json.loads((self.tmp / "out" / "sweep.json").read_text(encoding="utf-8"))
        self.assertTrue(sweep["ok"])
        self.assertEqual(sweep["data_version"], manifest["meta"]["data_version"])

    # The inherited tests use the first fixture only.
    test_names_shown_without_a_catalogue = test_a_common_word_that_is_also_a_childs_name_stays = None
    test_the_catalogue_credits_its_named_authors = test_readers_sections_are_searchable_and_uncredited_bylines_stay = None
    test_front_matter_is_searchable_without_contact_details = None
    test_child_names_go_everywhere_and_adults_with_a_class_stay = test_plain_list_of_named_authors = None
    test_catalogue_without_named_authors_credits_nobody = None
    test_load_gate_needs_this_exports_data_version = test_load_gate_needs_the_hidden_list = None


WORKER = SCRIPTS.parent
SOURCE_DB = Path(os.environ.get("SSBM_ARCHIVE_DB")
                 or WORKER.parents[1] / "ssbm-extraction-index-search" / "ssbm_archive.db")
# Digits with the separators numbers are printed with ("00000 00000",
# "000-000", "0/0", "0.0", "+00").
DIGIT_RUN_RE = re.compile(r"\d[\d \-/.+]{4,}\d")
BENIGN_DIGITS_RE = re.compile(
    r"^\d{1,2}[-./]\d{1,2}[-./]\d{2,4}$"   # a date
    r"|^(?:19|20)\d\d\s*[-–]\s*(?:19|20)\d\d$"  # a year range
)


def benign(run: str) -> bool:
    digits = re.sub(r"\D", "", run)
    groups = [int(g) for g in re.findall(r"\d+", run)]
    return (bool(BENIGN_DIGITS_RE.match(run.strip())) or len(set(digits)) == 1
            or digits in "01234567890123456789" or digits in "98765432109876543210"  # "0123456789"
            or (len(groups) > 2 and all(b - a == 1 for a, b in zip(groups, groups[1:]))))


@unittest.skipUnless(SOURCE_DB.is_file() and shutil.which("git"), "source database or git not available")
class NoRealNumbersCommitted(unittest.TestCase):
    """No run of six or more digits in a committed worker file is part of a
    number in the source, or holds one (a phone, account or postal number,
    or a piece of one, copied into a comment or test): page texts, article
    titles and bodies, and catalogue entries."""

    def test_digit_runs(self):
        files = subprocess.run(["git", "-C", str(WORKER), "ls-files", "-co", "--exclude-standard", "-z"],
                               capture_output=True, check=True).stdout.decode().split("\0")
        runs: dict[str, str] = {}
        for name in filter(None, files):
            path = WORKER / name
            if not path.is_file() or path.suffix not in {".py", ".ts", ".mjs", ".js", ".json", ".jsonc", ".md", ".sql",
                                                         ".txt", ".html", ".toml"}:
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for m in DIGIT_RUN_RE.finditer(line):
                    digits = re.sub(r"\D", "", m.group(0))
                    if len(digits) >= 6 and not benign(m.group(0)):
                        runs.setdefault(digits, f"{name}:{n}")
        source = sqlite3.connect(SOURCE_DB.resolve().as_uri() + "?mode=ro", uri=True)
        seen = set()
        for query in ("SELECT coalesce(full_text, '') FROM pages",
                      "SELECT coalesce(title, '') || ' ' || coalesce(body, '') FROM articles",
                      "SELECT coalesce(text, '') FROM catalog_entries"):
            for (text,) in source.execute(query):
                for m in DIGIT_RUN_RE.finditer(text):
                    digits = re.sub(r"\D", "", m.group(0))
                    if len(digits) >= 6 and not benign(m.group(0)):
                        seen.add(digits)
        source.close()
        self.assertTrue(seen, "the source has no long numbers: the check would pass vacuously")
        everything = "|".join(sorted(seen))
        # Only the location is reported, never the number.
        self.assertEqual(sorted(where for digits, where in runs.items()
                                if digits in everything or any(s in digits for s in seen)), [])


if __name__ == "__main__":
    unittest.main()
