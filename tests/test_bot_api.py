"""Bot API against a real HTTP server (the dashboard app on a free port).

Run: python -m unittest tests.test_bot_api -v
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from werkzeug.serving import make_server

import web_dashboard
from src import bot_api, db, topic_ideas
from src.channels import load_channels


def _request(url: str, method: str = "GET", key: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


class BotApiServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="botapi_"))
        (cls.tmp / "runs" / "job_pending").mkdir(parents=True)
        (cls.tmp / "runs" / "job_pending" / "metadata.json").write_text(json.dumps({"title": "Old", "tags": []}))
        fake = SimpleNamespace(root=cls.tmp, db_path=cls.tmp / "bot.sqlite3", runs_dir=cls.tmp / "runs")
        cls.patches = [mock.patch.object(bot_api, "settings", fake), mock.patch.object(db, "settings", fake),
                       mock.patch.object(topic_ideas, "settings", fake)]
        for p in cls.patches:
            p.start()
        channels = load_channels()
        cls.mine, cls.other = channels[0].id, channels[1].id
        conn = db.connect()
        cls.video_mine = conn.execute(
            "INSERT INTO videos (job_id, topic, title, video_path, thumbnail_path, status, created_at, channel)"
            " VALUES ('job_pending','t','Old','v','th','rendered','2026-12-01',?)", (cls.mine,)).lastrowid
        cls.video_other = conn.execute(
            "INSERT INTO videos (job_id, topic, title, video_path, thumbnail_path, status, created_at, channel)"
            " VALUES ('job_x','t','Theirs','v','th','rendered','2026-12-01',?)", (cls.other,)).lastrowid
        conn.commit()
        conn.close()
        cls.read = bot_api.create_key("reader", ["read"], [cls.mine], False)["key"]
        cls.write = bot_api.create_key("writer", ["read", "write"], [cls.mine], False)["key"]
        cls.every = bot_api.create_key("all", ["read"], [], True)["key"]
        cls.server = make_server("127.0.0.1", 0, web_dashboard.app, threaded=True)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def api(self, path, method="GET", key=None, body=None):
        return _request(self.base + "/api/v1" + path, method, key, body)

    def test_index_needs_no_key(self):
        status, body = self.api("")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "Story Bot Studio")
        self.assertTrue(any(e["path"] == "/api/v1/status" for e in body["endpoints"]))

    def test_no_key_is_401(self):
        self.assertEqual(self.api("/status")[0], 401)
        self.assertEqual(self.api("/status", key="sbs_wrong")[0], 401)

    def test_read_key_on_write_is_403(self):
        status, body = self.api(f"/channels/{self.mine}/generate", "POST", self.read, {"count": 1})
        self.assertEqual(status, 403, body)

    def test_other_channel_is_404_and_not_listed(self):
        status, body = self.api("/channels", key=self.read)
        self.assertEqual([c["id"] for c in body["channels"]], [self.mine])
        self.assertEqual(self.api(f"/channels/{self.other}", key=self.read)[0], 404)
        self.assertEqual(self.api(f"/channels/{self.other}/videos", key=self.read)[0], 404)
        self.assertEqual(self.api(f"/channels/{self.other}/topics", "POST", self.write, {"topics": ["x"]})[0], 404)
        self.assertEqual(self.api(f"/channels/{self.mine}/videos/{self.video_other}", "POST", self.write,
                                  {"title": "Hijack"})[0], 404)

    def test_all_channels_key_sees_every_channel(self):
        status, body = self.api("/channels", key=self.every)
        self.assertEqual(len(body["channels"]), len(load_channels()))

    def test_revoked_key_is_401(self):
        row = bot_api.create_key("temp", ["read"], [self.mine], False)
        self.assertEqual(self.api("/status", key=row["key"])[0], 200)
        bot_api.revoke_key(row["id"])
        status, body = self.api("/status", key=row["key"])
        self.assertEqual(status, 401)
        self.assertIn("revoked", body["error"])

    def test_no_secrets_in_responses(self):
        for path in ("/status", "/channels", f"/channels/{self.mine}", f"/channels/{self.mine}/videos"):
            text = json.dumps(self.api(path, key=self.read)[1]).lower()
            for word in ("token", "secret", "password", "sbs_"):
                self.assertNotIn(word, text, path)

    def test_videos_and_topics(self):
        status, body = self.api(f"/channels/{self.mine}/videos", key=self.read)
        self.assertEqual(status, 200)
        self.assertEqual([v["id"] for v in body["videos"]], [self.video_mine])
        status, body = self.api(f"/channels/{self.mine}/topics", "POST", self.write,
                                {"topics": ["Voyager 1", {"title": "Wow! signal", "kind": "short"}]})
        self.assertEqual(status, 201, body)
        self.assertEqual(len(body["added"]), 2)
        status, body = self.api(f"/channels/{self.mine}/topics", key=self.read)
        self.assertEqual({i["title"] for i in body["ideas"]}, {"Voyager 1", "Wow! signal"})

    def test_update_pending_video_metadata_and_limits(self):
        path = f"/channels/{self.mine}/videos/{self.video_mine}"
        status, body = self.api(path, "POST", self.write, {"title": "x" * 101})
        self.assertEqual(status, 400)
        self.assertEqual(self.api(path, "POST", self.write, {"tags": ["word " * 30] * 5})[0], 400)
        status, body = self.api(path, "POST", self.write, {"title": "New title", "tags": ["space"]})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["on_youtube"])
        saved = json.loads((self.tmp / "runs" / "job_pending" / "metadata.json").read_text())
        self.assertEqual(saved["title"], "New title")
        conn = sqlite3.connect(self.tmp / "bot.sqlite3")
        self.assertEqual(conn.execute("SELECT title FROM videos WHERE id = ?", (self.video_mine,)).fetchone()[0],
                         "New title")
        conn.close()

    def test_jobs_are_reported_and_scoped(self):
        started = {}

        def fake_start(label, fn):
            jid = f"job_test_{len(started)}"
            started[jid] = label
            web_dashboard.JOBS[jid] = {"label": label, "status": "queued", "detail": "", "created_at": "now"}
            return jid

        with mock.patch.object(web_dashboard, "start_job", fake_start):
            # The blueprint holds the start_job it was given; swap the one it calls.
            view = web_dashboard.app.view_functions["bot_api.generate"]
            cell = next(c for c in view.__closure__ if callable(c.cell_contents)
                        and getattr(c.cell_contents, "__name__", "") == "_job")
            job_fn = cell.cell_contents
            start_cell = next(c for c in job_fn.__closure__ if callable(c.cell_contents)
                              and getattr(c.cell_contents, "__name__", "") == "start_job")
            original = start_cell.cell_contents
            start_cell.cell_contents = fake_start
            try:
                status, body = self.api(f"/channels/{self.mine}/generate", "POST", self.write,
                                        {"content_type": "short", "count": 1})
            finally:
                start_cell.cell_contents = original
        self.assertEqual(status, 202, body)
        job = body["jobs"][0]
        status, body = self.api(f"/jobs/{job}", key=self.read)
        self.assertEqual((status, body["status"]), (200, "queued"))
        other = bot_api.create_key("other-channel", ["read"], [self.other], False)["key"]
        self.assertEqual(self.api(f"/jobs/{job}", key=other)[0], 404)

    def test_connect_to_itself_and_call(self):
        bot_api.add_bot("myself", self.base, self.every)
        result = bot_api.test_bot("myself")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["index"]["name"], "Story Bot Studio")
        status, reply = bot_api.call("myself", "GET", "/channels")
        self.assertEqual(status, 200)
        self.assertEqual(len(reply["channels"]), len(load_channels()))
        self.assertNotIn("key", json.dumps(bot_api.list_bots()).lower().replace("last_test", ""))

    def test_copy_endpoint_needs_fetch_header(self):
        row = bot_api.create_key("copyme", ["read"], [self.mine], False)
        req = urllib.request.Request(f"{self.base}/bot-api/keys/{row['id']}/reveal", method="POST", data=b"")
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("reveal without the header must fail")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
        req.add_header("X-Requested-With", "fetch")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(json.loads(resp.read())["key"], row["key"])
        page = urllib.request.urlopen(f"{self.base}/bot-api", timeout=10).read().decode()
        self.assertNotIn(row["key"], page)


if __name__ == "__main__":
    unittest.main()
