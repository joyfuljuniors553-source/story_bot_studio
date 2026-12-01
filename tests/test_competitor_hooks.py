"""Competitor hook analysis: no copied titles, untrue hooks dropped, result stored.

Run: python -m unittest tests.test_competitor_hooks -v
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import competitor_hooks, db, seo_expert
from src.verified_facts import Article

CHANNEL = SimpleNamespace(id="star", name="Star", genre="celebrity", verified_facts=True)
DATA = {"channel": {}, "competitor_videos": [{"title": "What Clark Gable Did Immediately After Carole Lombard Died",
                                              "views_vs_their_usual": 6.4}],
        "our_recent_videos": [], "data_gaps": []}


class Hooks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hooks_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.object(db, "settings", SimpleNamespace(db_path=self.tmp / "bot.sqlite3"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_copied_and_untrue_hooks_are_dropped(self):
        model = {"hook_patterns": [{"pattern": "aftermath question"}], "our_hooks": [
            {"title": "What Clark Gable Did After Carole Lombard Died", "hook": "x", "subject": "Clark Gable"},
            {"title": "Hedy Lamarr Invented Wi-Fi", "hook": "She invented Wi-Fi.", "subject": "Hedy Lamarr"},
            {"title": "Audrey Hepburn in the War", "hook": "She lived through the occupation.", "subject": "Audrey Hepburn"},
        ]}
        check = {"items": [{"n": 0, "supported": False, "problem": "the source says frequency hopping, not Wi-Fi"},
                           {"n": 1, "supported": True}]}
        with mock.patch.object(seo_expert, "strong_json", side_effect=[model, check]), \
                mock.patch("src.verified_facts.search_article",
                           side_effect=lambda q, **k: Article(q, "u", f"{q} lived a long life.\nMore text here about {q}.")):
            result = competitor_hooks.analyse(CHANNEL, DATA)
        self.assertEqual([h["title"] for h in result["our_hooks"]], ["Audrey Hepburn in the War"])
        self.assertTrue(any("too close" in d for d in result["dropped"]))
        self.assertTrue(any("Wi-Fi" in d for d in result["dropped"]))
        self.assertEqual(competitor_hooks.latest("star")["our_hooks"][0]["title"], "Audrey Hepburn in the War")

    def test_no_competitor_videos_is_said_not_guessed(self):
        data = {**DATA, "competitor_videos": [], "data_gaps": ["no competitor videos from the last 30 days"]}
        with mock.patch.object(seo_expert, "strong_json") as model:
            result = competitor_hooks.analyse(CHANNEL, data)
        model.assert_not_called()
        self.assertEqual(result["our_hooks"], [])
        self.assertIn("no competitor videos from the last 30 days", result["data_gaps"])

    def test_relevant_passages_finds_the_claim(self):
        text = "Intro about the actor and his early life in Omaha, Nebraska.\n" +"\n".join(f"Filler paragraph number {i} about nothing much." for i in range(200)) \
               + "\nIn 1973 he declined the Academy Award for Best Actor."
        picked = seo_expert.relevant_passages(text, "declined the Academy Award", budget=400)
        self.assertIn("declined the Academy Award", picked)
        self.assertTrue(picked.startswith("Intro about the actor"))


if __name__ == "__main__":
    unittest.main()
