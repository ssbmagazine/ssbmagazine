"""Tests for suggest_words.py (the local word list behind /api/suggest).

Run from worker/:  python3 -m unittest discover -s scripts/tests -q
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import suggest_words as s  # noqa: E402


class Romanise(unittest.TestCase):
    def test_words(self):
        self.assertEqual(s.romanise("స్వామి"), "svaami")
        self.assertEqual(s.romanise("శాంతి"), "shaanti")
        self.assertEqual(s.romanise("సత్యం"), "satyam")
        self.assertEqual(s.romanise("ప్రేమ"), "prema")
        self.assertEqual(s.romanise("కథ"), "katha")


class FromCatalogue(unittest.TestCase):
    def test_only_configured_visible_series(self):
        catalogue = {"series": [
            {"name": "ప్రేమ కథ", "source": "config"},
            {"name": "ఝంపక టుంకిరి", "source": "auto"},  # auto-found: may hold a person's name
            {"name": "శాంతి", "hidden": True},
            {"name": "క"},  # one letter
            "not a series",
        ]}
        self.assertEqual(s.words_from_catalogue(catalogue), [["katha", "కథ"], ["prema", "ప్రేమ"]])

    def test_committed_list_is_valid(self):
        data = json.loads((SCRIPTS.parent / "src" / "suggest-words.json").read_text(encoding="utf-8"))
        self.assertTrue(data["version"])
        for pair in data["words"]:
            self.assertEqual(len(pair), 2)
            self.assertRegex(pair[0], "^[a-z]+$")
            self.assertRegex(pair[1], "^[\u0c00-\u0c7f]+$")

    @unittest.skipUnless(s.DEFAULT_CATALOGUE.is_file(), "no catalogue.json from the search repo here")
    def test_committed_list_matches_the_catalogue(self):
        """src/suggest-words.json is what the catalogue gives (re-run
        `npm run suggest:words` after the catalogue changes)."""
        data = json.loads((SCRIPTS.parent / "src" / "suggest-words.json").read_text(encoding="utf-8"))
        words = s.words_from_catalogue(json.loads(s.DEFAULT_CATALOGUE.read_text(encoding="utf-8")))
        self.assertEqual(data["words"], words)


if __name__ == "__main__":
    unittest.main()
