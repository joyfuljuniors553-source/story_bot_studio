"""Autopilot picking and cleanup, Thumbnail Studio shape rules, thumbnail verification matching.

Run: python -m unittest tests.test_autopilot_studio -v
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from src import autopilot, db, thumbnail_studio
from src.pending_uploads import pictures_match


def _video(vid, per_day, age=10, privacy="public"):
    return {"id": vid, "title": vid, "views_per_day": per_day, "age_days": age, "privacy": privacy, "description": ""}


class Picking(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ap_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for target in (db, autopilot):
            patch = mock.patch.object(target, "settings", SimpleNamespace(db_path=self.tmp / "bot.sqlite3"))
            patch.start()
            self.addCleanup(patch.stop)
        self.channel = SimpleNamespace(id="c")

    def test_weak_old_public_videos_weakest_first(self):
        videos = [_video("a", 10), _video("b", 1), _video("c", 5), _video("d", 0.5, age=2),
                  _video("e", 0.1, privacy="private"), _video("f", 20)]
        picked = [v["id"] for v in autopilot.candidates(self.channel, videos)]
        # median of a,b,c,f = 7.5: b and c are below it; d is too new, e is private.
        self.assertEqual(picked, ["b", "c"])

    def test_recently_changed_videos_are_left_alone(self):
        from src import seo_expert

        seo_expert.record_change("c", "b", ["title"], {}, {}, 10, "2026-11-01T00:00:00Z", "autopilot")
        videos = [_video("a", 10), _video("b", 1), _video("c", 5), _video("f", 20)]
        self.assertEqual([v["id"] for v in autopilot.candidates(self.channel, videos)], ["c"])

    def test_modes(self):
        ch = SimpleNamespace(id="x")
        with mock.patch.dict(os.environ, {"AUTOPILOT": "off"}):
            self.assertFalse(any(autopilot.enabled(ch).values()))
        with mock.patch.dict(os.environ, {"AUTOPILOT": "seo", "AUTOPILOT_SKIP": ""}):
            self.assertEqual(autopilot.enabled(ch), {"seo": True, "thumbnails": False, "cleanup": True})
        with mock.patch.dict(os.environ, {"AUTOPILOT": "all", "AUTOPILOT_SKIP": "x,y"}):
            self.assertFalse(any(autopilot.enabled(ch).values()))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(autopilot.mode(), "off")

    def test_cleanup_removes_only_filler(self):
        text = ("Bellucci grew up in Italy. This scene also reinforces the central idea of Bellucci with a fresh, "
                "easy-to-follow detail for the viewer.\n\nCredits:\n- Music: X\n\nSource: Wikipedia — https://x")
        self.assertTrue(autopilot.has_filler(text))
        clean = autopilot.clean_description(text)
        self.assertEqual(clean, "Bellucci grew up in Italy.\n\nCredits:\n- Music: X\n\nSource: Wikipedia — https://x")
        self.assertFalse(autopilot.has_filler(clean))

    def test_one_video_trial_runs_only_that_video(self):
        from src import seo_expert

        videos = [dict(_video("a", 1), description="ok"), dict(_video("b", 1), description="ok")]
        with mock.patch.object(seo_expert, "latest_uploads", return_value=videos), \
                mock.patch.object(seo_expert, "measure_due", return_value=[]), \
                mock.patch.object(seo_expert, "optimise_video", return_value={"titles": ["New A"], "video_id": "a"}) as opt, \
                mock.patch.object(seo_expert, "save_suggestion"), \
                mock.patch.object(seo_expert, "apply") as apply:
            notes = autopilot.run_channel(self.channel, only_video="a", force=True, seo_limit=1, thumb_limit=0,
                                          cleanup_limit=0)
        opt.assert_called_once_with(self.channel, "a")
        self.assertEqual(apply.call_args.kwargs["title"], "New A")
        self.assertTrue(any("-> 'New A'" in n for n in notes))


class StudioRules(unittest.TestCase):
    def test_shape_rules(self):
        self.assertIsNotNone(thumbnail_studio.shape_problem(card_tall=False, video_short=True))
        self.assertIsNotNone(thumbnail_studio.shape_problem(card_tall=True, video_short=False))
        self.assertIsNone(thumbnail_studio.shape_problem(card_tall=True, video_short=True))
        self.assertIsNone(thumbnail_studio.shape_problem(card_tall=False, video_short=False))


class Matching(unittest.TestCase):
    @staticmethod
    def card(colour, text_box, size=(1080, 1920)):
        image = Image.new("L", size, colour)
        ImageDraw.Draw(image).rectangle(text_box, fill=255 - colour)
        return image

    def test_tall_card_found_in_the_middle_of_maxres(self):
        ours = self.card(40, (100, 1200, 980, 1500))
        frame = Image.new("L", (1280, 720), 128)
        frame.paste(ours.resize((405, 720)), ((1280 - 405) // 2, 0))
        self.assertTrue(pictures_match(frame, ours))
        other = self.card(40, (100, 200, 980, 500))
        self.assertFalse(pictures_match(frame, other))

    def test_wide_card_against_mqdefault(self):
        ours = self.card(30, (50, 400, 1200, 650), size=(1280, 720))
        self.assertTrue(pictures_match(ours.resize((320, 180)), ours))
        self.assertFalse(pictures_match(ours.resize((320, 180)), self.card(220, (50, 50, 600, 200), size=(1280, 720))))


if __name__ == "__main__":
    unittest.main()
