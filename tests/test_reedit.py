"""Re-edit of videos blocked only because their stock footage is off-topic.

Run: python -m unittest tests.test_reedit -v
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import reedit, video
from src.models import Scene


def _report(verdict="blocked", criticals=("storyboard.unrelated_share",), majors=0, unrelated=(2, 4)):
    issues = [{"check": c, "severity": "critical"} for c in criticals]
    issues += [{"check": "metadata.hashtags", "severity": "major"}] * majors
    board = [{"scene": n, "footage_kind": "stock", "related": n not in unrelated} for n in range(1, 6)]
    board.append({"scene": 6, "footage_kind": "picture", "related": True})
    return {"verdict": verdict, "issues": issues, "storyboard": board}


class Decide(unittest.TestCase):
    def setUp(self):
        self.run = Path(tempfile.mkdtemp(prefix="reedit_"))
        self.addCleanup(shutil.rmtree, self.run, ignore_errors=True)

    def test_footage_only_block_is_reedited(self):
        self.assertEqual(reedit.reedit_scenes(_report(), self.run), [2, 4])

    def test_other_critical_is_not_reedited(self):
        report = _report(criticals=("storyboard.unrelated_share", "facts.impossible_date"))
        self.assertEqual(reedit.reedit_scenes(report, self.run), [])
        self.assertEqual(reedit.reedit_scenes(_report(criticals=("render.silent",)), self.run), [])

    def test_blocked_by_majors_too_is_not_reedited(self):
        self.assertEqual(reedit.reedit_scenes(_report(majors=4), self.run), [])
        self.assertEqual(reedit.reedit_scenes(_report(majors=3), self.run), [2, 4])

    def test_passing_video_is_untouched(self):
        self.assertEqual(reedit.reedit_scenes(_report(verdict="pass", criticals=()), self.run), [])
        self.assertEqual(reedit.reedit_scenes(_report(verdict="review", criticals=()), self.run), [])
        self.assertFalse((self.run / reedit.STATE_FILE).exists())

    def test_at_most_two_reedits(self):
        reedit.prepare_reedit(self.run, [2])
        reedit.prepare_reedit(self.run, [4])
        self.assertEqual(reedit.load_state(self.run)["attempts"], 2)
        self.assertEqual(reedit.reedit_scenes(_report(unrelated=(5,)), self.run), [])

    def test_only_flagged_scene_files_are_removed(self):
        for n in (1, 2, 3):
            (self.run / f"scene_{n:02}.mp4").write_bytes(b"x")
            (self.run / f"clip_scene_{n:02}.mp4").write_bytes(b"x")
            (self.run / f"clip_scene_{n:02}.pexels.json").write_text("{}")
        (self.run / "voice_scene_02.mp3").write_bytes(b"voice")
        state = reedit.prepare_reedit(self.run, [2])
        self.assertEqual(state["no_stock_scenes"], [2])
        self.assertFalse((self.run / "scene_02.mp4").exists())
        self.assertFalse((self.run / "clip_scene_02.pexels.json").exists())
        self.assertTrue((self.run / "voice_scene_02.mp3").exists(), "the narration is kept")
        for n in (1, 3):
            self.assertTrue((self.run / f"scene_{n:02}.mp4").exists())
            self.assertTrue((self.run / f"clip_scene_{n:02}.pexels.json").exists())
        saved = json.loads((self.run / reedit.STATE_FILE).read_text())
        self.assertEqual(saved["attempts"], 1)

    def test_line_picture_prompt_is_the_line(self):
        scene = Scene(label="A", line="Fermi asked where everybody was.", image="assets/x/fermi_02.jpg",
                      image_prompt="cobblestone street")
        remade = reedit.line_picture_scene(scene, 2)
        self.assertIn("Fermi asked where everybody was.", remade.image_prompt)
        self.assertNotIn("cobblestone", remade.image_prompt)
        self.assertTrue(remade.image.endswith("fermi_02_line.jpg"))


class ResumedRenderHonoursState(unittest.TestCase):
    def test_no_stock_scene_never_fetches_footage(self):
        run = Path(tempfile.mkdtemp(prefix="reedit_render_"))
        self.addCleanup(shutil.rmtree, run, ignore_errors=True)
        reedit.save_state(run, {"attempts": 1, "no_stock_scenes": [3], "history": []})
        scene = Scene(label="A", line="Frank Drake wrote his equation.", image="assets/x/drake.jpg")
        channel = SimpleNamespace(id="c", verified_facts=True, visuals="stock", genre="space")
        picture = run / "pic.jpg"
        with mock.patch.object(video, "_scene_clip", side_effect=AssertionError("stock was fetched")), \
                mock.patch.object(video, "resolve_scene_image", return_value=picture) as resolve, \
                mock.patch.object(video, "_encode_scene", return_value=run / "scene_03.mp4") as encode:
            video._render_scene(scene, 4.0, run / "scene_03.mp4", run, channel=channel)
        self.assertFalse(resolve.call_args.kwargs["allow_stock"])
        self.assertIn("Frank Drake wrote his equation.", resolve.call_args.args[0].image_prompt)
        self.assertEqual(encode.call_args.kwargs["image_path"], picture)


if __name__ == "__main__":
    unittest.main()
