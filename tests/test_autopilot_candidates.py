"""Autopilot picks title rewrites by the measured SEO scorecard."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from src import autopilot

CHANNEL = SimpleNamespace(id="test_channel", genre="history", keywords=("history",), visuals="")


def _video(vid, title, description, tags, views, days=10):
    published = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    return {"id": vid, "title": title, "description": description, "tags": tags,
            "views": views, "privacy": "public", "published": published}


GOOD_DESC = ("The Siege of Constantinople in 1453 ended the Byzantine Empire. Mehmed II used "
             "huge cannons against the Theodosian Walls, and the city fell after 53 days.\n\n"
             "#History #Constantinople #Byzantine")
BAD_DESC = ("Welcome back to our channel! In this video we explore a story.\n\nTopics covered:\n"
            "Part 1\nPart 2\nPart 3\n\nWhich part hit hardest? Like and subscribe!\n#history #story #video")


class CandidatesTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(autopilot, "_recently_changed", return_value=set())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_low_seo_score_goes_first(self):
        videos = [
            _video("slow_good", "The Fall of Constantinople in 1453, Explained", GOOD_DESC,
                   ["constantinople", "byzantine empire", "mehmed ii", "siege of constantinople"], 10),
            _video("less_slow_bad", "THE MOST SHOCKING SECRET STORY EVER!!! you will never believe what happened next part 3",
                   BAD_DESC, ["a", "the", "video", "story"] * 6, 30),
            _video("fast", "Fast video", GOOD_DESC, ["history"], 5000),
        ]
        picked = autopilot.candidates(CHANNEL, videos, "title")
        ids = [v["id"] for v in picked]
        self.assertNotIn("fast", ids)
        self.assertEqual(ids[0], "less_slow_bad")
        self.assertIn("seo_score", picked[0])
        if "slow_good" in ids:
            self.assertLess(picked[0]["seo_score"], picked[ids.index("slow_good")]["seo_score"])

    def test_thumbnails_still_by_pace(self):
        videos = [
            _video("a", "A title about Rome in 410", GOOD_DESC, [], 30),
            _video("b", "B title about Rome in 410", BAD_DESC, [], 10),
            _video("c", "C", GOOD_DESC, [], 9000),
        ]
        ids = [v["id"] for v in autopilot.candidates(CHANNEL, videos, "thumbnail")]
        self.assertEqual(ids, ["b", "a"])

    def test_scorecard_failure_falls_back_to_pace(self):
        videos = [
            _video("a", "A", GOOD_DESC, [], 30),
            _video("b", "B", BAD_DESC, [], 10),
            _video("c", "C", GOOD_DESC, [], 9000),
        ]
        with mock.patch("src.seo_scorecard.check_video", side_effect=RuntimeError("boom")):
            ids = [v["id"] for v in autopilot.candidates(CHANNEL, videos, "title")]
        self.assertEqual(ids, ["b", "a"])


if __name__ == "__main__":
    unittest.main()
