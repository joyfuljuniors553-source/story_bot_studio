"""Channel Guardian with a fake YouTube and a fake Telegram.

First run records old comments as a baseline (none sent), a stuck video is
retried once, a spam comment asks before hiding, approving runs it once.

Run: python -m unittest tests.test_guardian -v
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import db, guardian

CHANNEL = SimpleNamespace(id="c", name="Chan", genre="space", client_secret_path=Path("x"), token_path=Path("y"))


class FakeYouTube:
    def __init__(self):
        self.threads = []
        self.held: list[str] = []
        self.replies: list[tuple[str, str]] = []

    def _exec(self, value):
        return SimpleNamespace(execute=lambda: value)

    def channels(self):
        return SimpleNamespace(list=lambda **k: self._exec({"items": [{"id": "ME"}]}))

    def commentThreads(self):
        return SimpleNamespace(list=lambda **k: self._exec({"items": list(self.threads)}))

    def comments(self):
        fake = self

        class Comments:
            def setModerationStatus(self, id, moderationStatus):
                fake.held.append(id)
                return fake._exec({})

            def insert(self, part, body):
                fake.replies.append((body["snippet"]["parentId"], body["snippet"]["textOriginal"]))
                return fake._exec({})
        return Comments()

    def add(self, cid, text):
        self.threads.insert(0, {"snippet": {"videoId": "v1", "totalReplyCount": 0, "topLevelComment": {
            "id": cid, "snippet": {"textDisplay": text, "authorDisplayName": "someone",
                                   "authorChannelId": {"value": "OTHER"}}}}})


class Guardian(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="guard_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        fake = SimpleNamespace(db_path=self.tmp / "bot.sqlite3", root=self.tmp, telegram_bot_token="t",
                               telegram_chat_id="1")
        for target in (db, guardian):
            p = mock.patch.object(target, "settings", fake)
            p.start()
            self.addCleanup(p.stop)
        self.sent: list[str] = []
        p = mock.patch("src.notifier.notify", side_effect=lambda m, b=None: self.sent.append(m) or True)
        p.start()
        self.addCleanup(p.stop)
        self.yt = FakeYouTube()
        for target, value in (("src.youtube_upload._youtube", self.yt), ("src.channels.get_channel", CHANNEL)):
            p = mock.patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_first_run_is_a_baseline_then_spam_asks_and_approve_runs_once(self):
        self.yt.add("old1", "an old question?")
        self.yt.add("old2", "old spam buy now")
        first = guardian.watch_comments(CHANNEL)
        self.assertEqual([f.key for f in first], ["comments-start:c"])
        self.assertEqual(self.sent, [])                      # nothing old goes to the phone
        self.yt.add("new1", "BUY CHEAP FOLLOWERS at spam.example")
        with mock.patch("src.genre_topics._script_json",
                        return_value={"items": [{"id": "new1", "type": "spam", "reply": ""}]}):
            second = guardian.watch_comments(CHANNEL)
        self.assertEqual([f.key for f in second], ["comment:new1"])
        self.assertEqual(self.yt.held, [])                   # asked, not done
        action = guardian.pending_actions()[0]
        self.assertEqual((action["kind"], action["status"]), ("hold_comment", "pending"))
        self.assertTrue(any("Guardian asks" in m for m in self.sent))
        self.assertIn("comment held", guardian.decide(action["id"], "approve"))
        self.assertIn("already done", guardian.decide(action["id"], "approve"))
        self.assertEqual(self.yt.held, ["new1"])             # ran exactly once
        with mock.patch("src.genre_topics._script_json") as model:
            self.assertEqual(guardian.watch_comments(CHANNEL), [])   # seen comments are not asked again
        model.assert_not_called()

    def test_stuck_video_is_retried_once(self):
        conn = db.connect()
        conn.execute("INSERT INTO videos (job_id, topic, title, video_path, thumbnail_path, status, created_at, channel)"
                     " VALUES ('j', 't', 'Old video', 'v', 'th', 'daily_upload_pending', '2026-11-20T00:00:00+00:00', 'c')")
        conn.commit()
        conn.close()
        with mock.patch("src.pending_uploads.upload_one", return_value="1: uploaded") as upload:
            first = guardian.watch_videos(CHANNEL)
            second = guardian.watch_videos(CHANNEL)
        self.assertEqual(upload.call_count, 1)
        self.assertIn("retried: 1: uploaded", first[0].done)
        self.assertEqual(second[0].done, "retried once already")

    def test_findings_dedupe_and_resolve(self):
        f = guardian.Finding("pause:c:x", "c", "health", "warn", "Uploads are paused")
        self.assertEqual(len(guardian._record([f])), 1)
        self.assertEqual(guardian._record([f]), [])          # same key: one row, not new
        guardian._record([])                                 # gone: resolved by itself
        self.assertEqual(guardian.findings()[0]["status"], "resolved")

    def test_switch_off(self):
        with mock.patch.dict("os.environ", {"GUARDIAN": "off"}):
            self.assertEqual(guardian.run(), ["[guardian] off (GUARDIAN=off)"])


if __name__ == "__main__":
    unittest.main()
