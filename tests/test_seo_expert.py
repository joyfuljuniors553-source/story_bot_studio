"""SEO Expert: rules on suggestions, applying only ticked parts, the 7-day measurement.

Run: python -m unittest tests.test_seo_expert -v
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import db, seo_expert

DESCRIPTION = """Old intro. This scene also reinforces the central idea of Monica with a fresh, easy-to-follow detail for the viewer.

Watch next:
▶ Amy Winehouse: https://www.youtube.com/watch?v=C0rWWMO0Mpk

Credits:
- Music: Jindupe (YouTube Audio Library)
- Photo — Walid Farouk (CC BY-SA 4.0): https://commons.wikimedia.org/wiki/File:X.jpg

Source: Wikipedia — https://en.wikipedia.org/wiki/Monica_Bellucci

#old #tags"""
VIDEO = {"id": "pgwKYXeKjd8", "title": "From Città di Castello to Spectre | True Celebrity Story",
         "description": DESCRIPTION, "tags": ["old"], "views": 116, "views_per_day": 24.5,
         "published_at": "2026-11-26T10:00:00Z"}


class Rules(unittest.TestCase):
    def suggestion(self, **raw):
        base = {"primary_keyword": "monica bellucci", "titles": ["Monica Bellucci: From Italy to Bond Girl",
                                                                  "x" * 75, "The Life of Monica Bellucci"],
                "description": "Monica Bellucci grew up in Italy. This scene also reinforces the central idea of "
                               "Monica with a fresh, easy-to-follow detail for the viewer. She became an actress.",
                "tags": [f"tag number {i}" for i in range(40)], "hashtags": ["MonicaBellucci", "#Film", "Bond", "x"]}
        base.update(raw)
        return seo_expert.validate_suggestion(base, VIDEO, [])

    def test_titles_under_70(self):
        s = self.suggestion()
        self.assertEqual(len(s["titles"]), 2)
        self.assertTrue(all(len(t) < 70 for t in s["titles"]))

    def test_keyword_in_first_150_chars(self):
        s = self.suggestion(description="She grew up in Italy and became famous. " * 10)
        self.assertIn("monica bellucci", s["description"][:150].lower())

    def test_whole_title_is_not_a_keyword(self):
        s = self.suggestion(primary_keyword="from città di castello to spectre the life and career")
        self.assertEqual(s["primary_keyword"], "tag number 0")

    def test_tags_and_hashtags_fit(self):
        s = self.suggestion()
        self.assertLessEqual(len(s["tags"]), 15)
        self.assertLessEqual(sum(len(t) for t in s["tags"]) + 3 * len(s["tags"]), 480)
        self.assertEqual(s["hashtags"], ["#MonicaBellucci", "#Film", "#Bond"])

    def test_source_and_credits_kept_filler_removed(self):
        s = self.suggestion()
        for line in ("Source: Wikipedia — https://en.wikipedia.org/wiki/Monica_Bellucci",
                     "- Music: Jindupe (YouTube Audio Library)", "▶ Amy Winehouse: https://www.youtube.com/watch?v=C0rWWMO0Mpk"):
            self.assertIn(line, s["description"])
        self.assertNotIn("reinforces the central idea", s["description"])

    def test_outcome(self):
        self.assertEqual(seo_expert.outcome(10, 12), "better")
        self.assertEqual(seo_expert.outcome(10, 8), "worse")
        self.assertEqual(seo_expert.outcome(10, 10.4), "same")


class ApplyAndMeasure(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seo_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.object(db, "settings", SimpleNamespace(db_path=self.tmp / "bot.sqlite3"))
        patch.start()
        self.addCleanup(patch.stop)
        self.channel = SimpleNamespace(id="star", name="Star")
        raw = {"primary_keyword": "monica bellucci", "titles": ["Monica Bellucci: From Italy to Bond Girl"],
               "description": "Monica Bellucci grew up in Italy.", "tags": ["monica bellucci"], "hashtags": ["#Film"]}
        self.s = seo_expert.validate_suggestion(raw, VIDEO, [])

    def test_only_ticked_parts_are_sent(self):
        with mock.patch("src.youtube_upload.update_snippet") as update:
            seo_expert.apply(self.channel, self.s, title="Monica Bellucci: From Italy to Bond Girl",
                             description=False, tags=False, hashtags=False)
        args = update.call_args.args
        self.assertEqual(args[2], "Monica Bellucci: From Italy to Bond Girl")
        self.assertIsNone(args[3])
        self.assertIsNone(args[4])

    def test_hashtags_only_keeps_body_and_source(self):
        with mock.patch("src.youtube_upload.update_snippet") as update:
            seo_expert.apply(self.channel, self.s, title=None, description=False, tags=False, hashtags=True)
        description = update.call_args.args[3]
        self.assertIn("Old intro.", description)
        self.assertIn("Source: Wikipedia", description)
        self.assertTrue(description.rstrip().endswith("#Film"))
        self.assertNotIn("#old", description)

    def test_nothing_ticked_is_refused(self):
        with self.assertRaises(ValueError):
            seo_expert.apply(self.channel, self.s, title=None, description=False, tags=False, hashtags=False)

    def test_change_is_measured_after_7_days(self):
        with mock.patch("src.youtube_upload.update_snippet"):
            seo_expert.apply(self.channel, self.s, title=None, description=False, tags=True, hashtags=False)
        self.assertEqual(seo_expert.measure_due(self.channel, youtube=mock.Mock()), [])  # not due yet
        conn = seo_expert._conn()
        eight_days_ago = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        conn.execute("UPDATE seo_changes SET applied_at = ?", (eight_days_ago,))
        conn.commit()
        conn.close()
        youtube = mock.Mock()
        youtube.videos().list().execute.return_value = {
            "items": [{"id": VIDEO["id"], "statistics": {"viewCount": "116"}}]}
        seo_expert.measure_due(self.channel, youtube=youtube)
        row = seo_expert.changes("star")[0]
        self.assertEqual(row["outcome"], "worse")  # no new views in 8 days vs about 23/day before
        self.assertAlmostEqual(row["per_day_after"], 0.0)


if __name__ == "__main__":
    unittest.main()
