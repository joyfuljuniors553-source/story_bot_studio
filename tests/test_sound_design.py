"""Sound design on a synthetic video: effects land at the cuts, the narration level holds.

Run: python -m unittest tests.test_sound_design -v
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src import sound_design
from src.visuals import ffmpeg_bin

STARTS = [0.0, 4.0, 8.0]


def mean_db(path: Path, start: float = 0.0, length: float | None = None) -> float:
    cmd = [ffmpeg_bin(), "-v", "info", "-ss", str(start), *(["-t", str(length)] if length else []),
           "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    return float(re.search(r"mean_volume:\s*(-?[0-9.]+) dB", err).group(1))


def make_video(run: Path) -> Path:
    """12 s, a speech-like voice (a 180 Hz tone pulsing 4 times a second) at about -20 dB."""
    video = run / "video.mp4"
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x223344:s=640x360:d=12",
                    # Silent for the last 0.35 s of each scene, as a real scene's hold is.
                    "-f", "lavfi", "-i", "aevalsrc='0.25*sin(2*PI*180*t)*(0.6+0.4*sin(2*PI*4*t))"
                    "*lt(mod(t,4),3.65)':s=48000:d=12",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(video)],
                   check=True)
    (run / "scene_timings.json").write_text(json.dumps(
        {"scenes": [{"scene": i + 1, "start": s, "duration": 4.0} for i, s in enumerate(STARTS)]}))
    return video


class SoundDesign(unittest.TestCase):
    def setUp(self):
        self.run = Path(tempfile.mkdtemp(prefix="sfx_"))
        self.addCleanup(shutil.rmtree, self.run, ignore_errors=True)

    def test_levels_and_placement(self):
        video = make_video(self.run)
        before_total = mean_db(video)
        before_mid = mean_db(video, 5.5, 1.5)       # inside scene 2, away from every cut
        sound_design.add_sound_design(video, self.run, SimpleNamespace(thumbnail_style="space", visuals="stock"))
        after_total = mean_db(video)
        after_mid = mean_db(video, 5.5, 1.5)
        # The narration keeps its level: under 1 dB away from the cuts, and over the whole video.
        self.assertLess(abs(after_mid - before_mid), 1.0, (before_mid, after_mid))
        self.assertLess(abs(after_total - before_total), 1.0, (before_total, after_total))
        # Something was added right before the cut at 4.0 s (the whoosh leads in 0.35 s early).
        # The pause before the cut at 4.0 s was silent; now the whoosh fills it (audible, still under the voice).
        lead_in = mean_db(video, 3.7, 0.25)
        self.assertGreater(lead_in, -50)
        self.assertLess(lead_in, before_mid)
        self.assertAlmostEqual(sound_design.duration_of(video), 12.0, delta=0.15)

    def test_palettes(self):
        self.assertEqual(sound_design.palette(SimpleNamespace(visuals="cartoon"))[:2], ("sparkle", "pop"))
        self.assertEqual(sound_design.palette(SimpleNamespace(thumbnail_style="earth"))[2], "wind_bed")
        self.assertEqual(sound_design.palette(SimpleNamespace(thumbnail_style="space"))[2], "hum_bed")

    def test_no_timings_leaves_the_video(self):
        video = make_video(self.run)
        (self.run / "scene_timings.json").unlink()
        before = video.read_bytes()
        sound_design.add_sound_design(video, self.run, SimpleNamespace())
        self.assertEqual(video.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
