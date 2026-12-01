"""Video QA gate: synthetic renders and scripts through every check.

Run: python -m unittest tests.test_video_qa -v
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import db, video_qa
from src.models import Lesson, Scene
from src.seo import chapter_lines
from src.visuals import ffmpeg_bin

SOURCE_URL = "https://en.wikipedia.org/wiki/Fermi_paradox"
SOURCE_TEXT = (
    "The Fermi paradox is the discrepancy between the lack of conclusive evidence of advanced "
    "extraterrestrial life and the apparently high likelihood of its existence. Enrico Fermi asked "
    "the question during a lunch in the summer of 1950 at Los Alamos with Edward Teller, Herbert York "
    "and Emil Konopinski. Frank Drake proposed the Drake equation in 1961. The Milky Way contains "
    "billions of stars, and many of them have planets in the habitable zone."
)
CHANNEL = SimpleNamespace(id="qa_test", genre="space documentaries", verified_facts=True, name="QA Test")

GOOD_LINES = [
    ("Fermi's Question", "In the summer of 1950, Enrico Fermi asked a simple question at Los Alamos.",
     "Enrico Fermi at Los Alamos in 1950 asking about the question"),
    ("Lunch Companions", "He was at lunch with Edward Teller, Herbert York and Emil Konopinski.",
     "Edward Teller and Herbert York at a lunch table with Konopinski"),
    ("Billions of Stars", "The Milky Way holds billions of stars, and many have planets in the habitable zone.",
     "Milky Way stars and planets in the habitable zone"),
    ("Drake's Equation", "Frank Drake proposed his famous equation in 1961.",
     "Frank Drake writing the equation on a blackboard"),
]


def _lesson(lines=GOOD_LINES, outro="So the silence of the sky is still an open question.") -> Lesson:
    return Lesson(
        topic_key="qa_test_topic", title="Where Is Everybody?", category="Space", intro="", outro=outro,
        scenes=[Scene(label=label, line=line, image=f"assets/x_{i}.jpg", image_prompt=prompt)
                for i, (label, line, prompt) in enumerate(lines, start=1)],
    )


def _ffmpeg(*args: str) -> None:
    subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _render(path: Path, size: str = "1080x1920", seconds: float = 8.0, silent: bool = False) -> Path:
    audio = "anullsrc=r=48000:cl=stereo" if silent else "sine=frequency=330:sample_rate=48000"
    _ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"{audio}:duration={seconds}" if not silent else audio,
            "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path))
    return path


class QABase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="qa_test_"))
        cls.good_video = _render(cls.tmp / "good.mp4")
        cls.silent_video = _render(cls.tmp / "silent.mp4", silent=True)
        cls.small_video = _render(cls.tmp / "small.mp4", size="640x360")
        _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=7.5", str(cls.tmp / "voice.mp3"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.patch = mock.patch.object(db, "settings", SimpleNamespace(db_path=self.tmp / "bot.sqlite3"))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def run_dir(self, name: str, lesson: Lesson) -> Path:
        run = self.tmp / name
        if run.exists():
            shutil.rmtree(run)
        (run / "gen").mkdir(parents=True)
        shutil.copy(self.tmp / "voice.mp3", run / "voice_scene_01.mp3")
        starts, rows = 0.0, []
        for index, scene in enumerate(lesson.scenes, start=1):
            rows.append({"scene": index, "label": scene.label, "start": starts, "duration": 2.0, "line": scene.line})
            starts += 2.0
        (run / "scene_timings.json").write_text(json.dumps({"scenes": rows}), encoding="utf-8")
        (run / "subtitles.srt").write_text(
            "\n\n".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},900\n{s.line}" for i, s in enumerate(lesson.scenes, 1)),
            encoding="utf-8")
        return run

    def metadata(self, lesson: Lesson, extra: str = "", hashtags: str = "#space #fermi #aliens") -> dict:
        body = "\n\n".join(s.line for s in lesson.scenes)
        return {"title": lesson.title, "tags": ["space", "fermi paradox"],
                "description": f"{body}\n\n{extra}\n\n{hashtags}\n\nSource: Wikipedia — {SOURCE_URL}"}

    def qa(self, name: str, lesson: Lesson, video: Path, metadata: dict | None = None, **kw) -> dict:
        run = self.run_dir(name, lesson)
        for setup in kw.pop("files", []):
            setup(run)
        return video_qa.run_qa(
            lesson=lesson, channel=kw.pop("channel", CHANNEL), content_type="short", run_dir=run,
            video_path=video, subtitle_path=run / "subtitles.srt", metadata=metadata or self.metadata(lesson),
            source_url=kw.pop("source_url", SOURCE_URL), source_text=kw.pop("source_text", SOURCE_TEXT),
            history={}, **kw)

    @staticmethod
    def checks(report: dict, severity: str | None = None) -> set[str]:
        return {i["check"] for i in report["issues"] if severity is None or i["severity"] == severity}


class Verdicts(QABase):
    def test_good_video_passes(self):
        report = self.qa("good", _lesson(), self.good_video)
        self.assertEqual(report["verdict"], "pass", report["issues"])
        self.assertTrue((self.tmp / "good" / "qa_report.json").exists())

    def test_silent_audio_is_blocked(self):
        report = self.qa("silent", _lesson(), self.silent_video)
        self.assertEqual(report["verdict"], "blocked")
        self.assertIn("render.silent", self.checks(report, "critical"))

    def test_640x360_is_blocked(self):
        report = self.qa("small", _lesson(), self.small_video)
        self.assertEqual(report["verdict"], "blocked")
        self.assertIn("render.resolution", self.checks(report, "critical"))
        self.assertIn("render.orientation", self.checks(report, "critical"))

    def test_filler_sentence_is_blocked(self):
        lines = list(GOOD_LINES)
        lines[2] = (lines[2][0], lines[2][1] + " This scene also reinforces the central idea of the Fermi "
                    "paradox with a fresh, easy-to-follow detail for the viewer.", lines[2][2])
        report = self.qa("filler", _lesson(lines), self.good_video)
        self.assertEqual(report["verdict"], "blocked")
        filler = [i for i in report["issues"] if i["check"] == "script.filler"]
        self.assertEqual(filler[0]["scene"], 3)
        self.assertEqual(filler[0]["time"], 4.0)

    def test_feb_30_is_blocked(self):
        lines = list(GOOD_LINES)
        lines[3] = (lines[3][0], "Frank Drake proposed his famous equation on February 30, 1961.", lines[3][2])
        report = self.qa("feb30", _lesson(lines), self.good_video)
        self.assertEqual(report["verdict"], "blocked")
        self.assertIn("facts.impossible_date", self.checks(report, "critical"))

    def test_future_year_told_as_history_is_blocked(self):
        lines = list(GOOD_LINES)
        lines[3] = (lines[3][0], "Frank Drake was born in 2087 and proposed his famous equation.", lines[3][2])
        report = self.qa("future", _lesson(lines), self.good_video)
        self.assertIn("facts.future_year", self.checks(report, "critical"))

    def test_28_hashtags_is_flagged(self):
        tags = " ".join(f"#tag{i}" for i in range(28))
        report = self.qa("hashtags", _lesson(), self.good_video, self.metadata(_lesson(), hashtags=tags))
        self.assertIn("metadata.hashtags", self.checks(report, "major"))
        # One major alone does not block (4+ do).
        self.assertEqual(report["verdict"], "pass")

    def test_unrelated_footage_is_blocked(self):
        def stock(run: Path):
            for index in (1, 2, 3):
                (run / f"clip_scene_{index:02}.pexels.json").write_text(json.dumps({
                    "query": "cooking pasta kitchen", "creator": "Chef A",
                    "source_page": f"https://www.pexels.com/video/woman-cooking-pasta-in-kitchen-{index}/"}),
                    encoding="utf-8")
        meta = self.metadata(_lesson(), extra="Credits:\n- Stock footage — Chef A (Pexels)")
        report = self.qa("unrelated", _lesson(), self.good_video, meta, files=[stock])
        self.assertEqual(report["verdict"], "blocked")
        self.assertIn("storyboard.unrelated_share", self.checks(report, "critical"))
        self.assertEqual([r["related"] for r in report["storyboard"]], [False, False, False, True])

    def test_uncredited_stock_is_flagged(self):
        def stock(run: Path):
            (run / "clip_scene_03.pexels.json").write_text(json.dumps({
                "query": "milky way stars", "creator": "Star Person",
                "source_page": "https://www.pexels.com/video/milky-way-stars-9/"}), encoding="utf-8")
        report = self.qa("uncredited", _lesson(), self.good_video, files=[stock])
        self.assertIn("metadata.credits", self.checks(report, "major"))

    def test_no_source_is_blocked(self):
        report = self.qa("nosource", _lesson(), self.good_video, source_url="", source_text=None)
        self.assertIn("facts.no_source", self.checks(report, "critical"))

    def test_unsupported_claim_is_held_for_review(self):
        lines = list(GOOD_LINES)
        lines[1] = (lines[1][0], "He was at lunch with Edward Teller, Herbert York and Emil Konopinski.", lines[1][2])
        lines[3] = (lines[3][0], "Carl Sagan proposed the equation instead.", lines[3][2])
        report = self.qa("review", _lesson(lines), self.good_video)
        self.assertEqual(report["verdict"], "review")
        self.assertIn("facts.unsupported", self.checks(report, "review"))

    def test_most_claims_unsupported_is_blocked(self):
        lines = [(label, line.replace("1950", "1949").replace("1961", "1962").replace("Teller", "Tellerman")
                  .replace("Milky Way", "Andromeda"), prompt) for label, line, prompt in GOOD_LINES]
        report = self.qa("mostly_unsupported", _lesson(lines), self.good_video)
        self.assertIn("facts.unsupported_share", self.checks(report, "critical"))

    def test_repeated_and_near_duplicate_scenes(self):
        lines = list(GOOD_LINES) + [("Again", GOOD_LINES[2][1], GOOD_LINES[2][2])]
        report = self.qa("dupes", _lesson(lines), self.good_video)
        self.assertIn("script.repeated_sentence", self.checks(report))
        self.assertIn("script.near_duplicate", self.checks(report))

    def test_ending_that_trails_off(self):
        report = self.qa("trail", _lesson(outro="And the answer to the question is the"), self.good_video)
        self.assertIn("script.ending", self.checks(report, "major"))

    def test_subtitle_mismatch(self):
        lesson = _lesson()
        run_name = "subs"
        report = self.qa(run_name, lesson, self.good_video, files=[
            lambda run: (run / "subtitles.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nSomething else entirely.\n",
                                                          encoding="utf-8")])
        self.assertIn("subtitles.mismatch", self.checks(report, "major"))

    def test_fixed_interval_chapters_are_flagged(self):
        meta = self.metadata(_lesson(), extra="Chapters:\n0:00 A\n0:05 B\n0:30 C")
        report = self.qa("chapters", _lesson(), self.good_video, meta)
        self.assertIn("metadata.chapters_gap", self.checks(report, "major"))
        self.assertIn("metadata.chapters_timing", self.checks(report, "major"))

    def test_shorts_over_three_minutes_are_blocked(self):
        issues, _ = video_qa.check_render(self.good_video, "short", narration_seconds=0)
        self.assertFalse([i for i in issues if i["check"] == "render.short_length"])
        with mock.patch.object(video_qa, "probe", return_value={
                "format": {"duration": "200"}, "streams": [
                    {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920},
                    {"codec_type": "audio", "codec_name": "aac"}]}), \
                mock.patch.object(video_qa, "volume", return_value=(-20.0, -3.0)):
            issues, _ = video_qa.check_render(self.good_video, "short", narration_seconds=0)
        self.assertIn("render.short_length", {i["check"] for i in issues})

    def test_video_shorter_than_narration_is_blocked(self):
        issues, _ = video_qa.check_render(self.good_video, "short", narration_seconds=20.0)
        self.assertIn("render.too_short", {i["check"] for i in issues if i["severity"] == "critical"})


class Gate(QABase):
    def _video_row(self, job_id: str, status: str) -> int:
        conn = db.connect()
        try:
            cur = conn.execute(
                "INSERT INTO videos (job_id, topic, title, video_path, thumbnail_path, status, created_at, channel)"
                " VALUES (?, 't', 't', 'v', 'th', ?, '2026-12-01', 'qa_test')", (job_id, status))
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def test_blocked_can_never_be_approved(self):
        report = self.qa("gate_blocked", _lesson(), self.silent_video)
        video_id = self._video_row("gate_blocked", "quality_failed")
        video_qa.link_video(report["job_id"], video_id)
        self.assertEqual(video_qa.upload_gate(video_id), (False, "blocked by Video QA"))
        with self.assertRaises(ValueError):
            video_qa.decide(video_id, approve=True)

    def test_held_video_uploads_only_after_approval(self):
        lines = list(GOOD_LINES)
        lines[3] = (lines[3][0], "Carl Sagan proposed the equation instead.", lines[3][2])
        report = self.qa("gate_review", _lesson(lines), self.good_video)
        self.assertEqual(report["verdict"], "review")
        video_id = self._video_row("gate_review", "qa_review")
        video_qa.link_video(report["job_id"], video_id)
        self.assertFalse(video_qa.upload_gate(video_id)[0])
        self.assertEqual(video_qa.decide(video_id, approve=True), "approved")
        self.assertTrue(video_qa.upload_gate(video_id)[0])
        conn = sqlite3.connect(self.tmp / "bot.sqlite3")
        self.assertEqual(conn.execute("SELECT status FROM videos WHERE id = ?", (video_id,)).fetchone()[0], "rendered")
        conn.close()

    def test_rejected_video_stays_down(self):
        lines = list(GOOD_LINES)
        lines[3] = (lines[3][0], "Carl Sagan proposed the equation instead.", lines[3][2])
        report = self.qa("gate_reject", _lesson(lines), self.good_video)
        video_id = self._video_row("gate_reject", "qa_review")
        video_qa.link_video(report["job_id"], video_id)
        video_qa.decide(video_id, approve=False)
        self.assertEqual(video_qa.upload_gate(video_id), (False, "rejected in QA review"))

    def test_old_video_without_report_keeps_old_behaviour(self):
        video_id = self._video_row("legacy", "daily_upload_pending")
        self.assertTrue(video_qa.upload_gate(video_id)[0])

    def test_sentence_reused_across_videos(self):
        self.qa("first_video", _lesson(), self.good_video)
        history = video_qa.sentence_history(exclude_job="second", exclude_topic="other_topic")
        key = video_qa.normalize(GOOD_LINES[2][1])
        self.assertGreaterEqual(history.get(key, 0), 1)


class Chapters(unittest.TestCase):
    def test_chapters_follow_real_scene_starts(self):
        timings = [{"scene": i + 1, "label": f"Scene {i + 1}", "start": start, "duration": 7.3}
                   for i, start in enumerate([0, 7.3, 14.6, 21.9, 29.2, 36.5, 43.8])]
        lines = chapter_lines(timings)
        self.assertEqual(lines[0], "0:00 Scene 1")
        self.assertEqual(lines[1:], ["0:14 Scene 3", "0:29 Scene 5", "0:43 Scene 7"])
        parsed = video_qa.parse_chapters("\n".join(lines))
        self.assertTrue(all(b[0] - a[0] >= 10 for a, b in zip(parsed, parsed[1:])))

    def test_no_timings_means_no_chapters(self):
        self.assertEqual(chapter_lines([]), [])


if __name__ == "__main__":
    unittest.main()
