"""Telegram presses with a fake Telegram API: owner approve works, a stranger is
ignored, a blocked video is refused, /status answers, the offset is kept.

Run: python -m unittest tests.test_telegram -v
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import db, telegram_commands, video_qa

OWNER = "111"


class FakeTelegram:
    def __init__(self, updates):
        self.updates = updates
        self.sent: list[str] = []

    def __call__(self, method, payload, timeout=20):
        if method == "getUpdates":
            return {"ok": True, "result": [u for u in self.updates if u["update_id"] >= payload.get("offset", 0)]}
        if method == "sendMessage":
            self.sent.append(payload["text"])
        return {"ok": True}


def press(update_id, chat, data):
    return {"update_id": update_id, "callback_query": {"id": f"cb{update_id}", "data": data,
                                                       "message": {"chat": {"id": int(chat)}}}}


def text(update_id, chat, words):
    return {"update_id": update_id, "message": {"chat": {"id": int(chat)}, "text": words}}


class Telegram(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tg_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        fake = SimpleNamespace(db_path=self.tmp / "bot.sqlite3", root=self.tmp, telegram_bot_token="t",
                               telegram_chat_id=OWNER)
        for target in (db, telegram_commands):
            p = mock.patch.object(target, "settings", fake)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("src.notifier.settings", fake)
        p.start()
        self.addCleanup(p.stop)
        self.held = self._video("held", "qa_review", "review")
        self.blocked = self._video("blocked", "quality_failed", "blocked")

    def _video(self, job, status, verdict):
        conn = db.connect()
        vid = conn.execute("INSERT INTO videos (job_id, topic, title, video_path, thumbnail_path, status, created_at,"
                           " channel) VALUES (?, 't', 't', 'v', 'th', ?, '2026-12-01', 'c')", (job, status)).lastrowid
        conn.commit()
        conn.close()
        video_qa.save_report({"job_id": job, "channel": "c", "topic": "t", "title": job, "content_type": "short",
                              "verdict": verdict, "created_at": "2026-12-01", "issues": [], "sentences": []})
        video_qa.link_video(job, vid)
        return vid

    def run_with(self, updates):
        fake = FakeTelegram(updates)
        with mock.patch.object(telegram_commands, "api", fake), mock.patch("src.notifier.api", fake):
            notes = telegram_commands.process()
        return fake, notes

    def test_owner_approves_stranger_ignored_blocked_refused(self):
        fake, notes = self.run_with([
            press(1, "999", f"qa:approve:{self.held}"),          # a stranger: ignored
            press(2, OWNER, f"qa:approve:{self.blocked}"),       # blocked: refused
            press(3, OWNER, f"qa:approve:{self.held}"),          # the owner: approved
            text(4, OWNER, "/status"),
        ])
        self.assertTrue(video_qa.upload_gate(self.held)[0])
        self.assertFalse(video_qa.upload_gate(self.blocked)[0])
        self.assertTrue(any("can never be approved" in m for m in fake.sent))
        self.assertTrue(any("approved" in m and f"#{self.held}" in m for m in fake.sent))
        self.assertTrue(any(m.startswith("📊 Story Bot") for m in fake.sent))
        self.assertEqual(len([n for n in notes if ": approved" in n]), 1)

    def test_offset_is_kept_so_a_press_runs_once(self):
        self.run_with([press(5, OWNER, f"qa:reject:{self.held}")])
        self.assertEqual(telegram_commands._offset(), 5)
        fake, notes = self.run_with([press(5, OWNER, f"qa:reject:{self.held}")])
        self.assertEqual(notes, ["[telegram] no new presses"])


if __name__ == "__main__":
    unittest.main()
