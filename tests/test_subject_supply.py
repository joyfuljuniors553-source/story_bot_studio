"""Topic channels do not run dry: odd model answers and dead-end names.

Run: python -m unittest discover -s tests
No network: the model and Wikipedia are faked.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import verified_facts as vf

CHANNEL = SimpleNamespace(id="dime_horizon", genre="personal finance", builtin=False)


class SubjectSupply(unittest.TestCase):
    def setUp(self):
        vf._SUGGESTED.clear()
        vf._FAILED.clear()
        self.file = Path(tempfile.mkdtemp()) / "unusable_subjects.json"
        self.patch = mock.patch.object(vf, "UNUSABLE_FILE", self.file)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def _suggest(self, answer):
        with mock.patch("src.genre_topics._script_json", return_value=answer), \
                mock.patch.object(vf, "_recent_titles_text", return_value=""), \
                mock.patch.object(vf, "current_country", return_value=""):
            vf._SUGGESTED.clear()
            return vf._suggested_subjects(CHANNEL, set())

    def test_bare_list_and_other_keys_are_read(self):
        self.assertEqual(self._suggest(["Rule of 72", "I bond"]), ["Rule of 72", "I bond"])
        self.assertEqual(self._suggest({"subjects": ["Annuity"]}), ["Annuity"])
        self.assertEqual(self._suggest({"names": [{"name": "Sinking fund"}]}), ["Sinking fund"])

    def test_dead_end_name_is_remembered_across_runs(self):
        vf.mark_unusable(CHANNEL.id, False, "Emergency fund")
        vf._FAILED.clear()  # a new run
        self.assertIn("emergency fund", vf._unusable(CHANNEL.id, False))
        self.assertNotIn("emergency fund", vf._unusable(CHANNEL.id, True))


if __name__ == "__main__":
    unittest.main()
