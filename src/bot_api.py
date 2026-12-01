"""Bot-to-bot HTTP API (/api/v1) and connections to other bots' APIs.

Keys
  Each key has a name, permissions (read, or read + write) and the channels it
  may use (a list, or every channel including ones made later). A request is
  checked against the SHA-256 hash of its key. The key itself is also kept, in
  credentials/bot_api.json (git-ignored, never pushed with the bot's state), so
  the dashboard's Copy button can fetch it on demand; it is never put in a page
  or in the session cookie.

Rules
  no / unknown / revoked key -> 401; a read key on a write endpoint -> 403;
  a channel the key was not given -> 404 (it is neither listed nor reachable).
  No response ever carries a token or password of any platform.

The contract is written out in docs/BOT_API.md.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, request

from .config import settings

API_VERSION = "1.0"
BOT_NAME = "Story Bot Studio"
KEY_PREFIX = "sbs_"
_LOCK = threading.Lock()

ENDPOINTS = [
    {"method": "GET", "path": "/api/v1", "auth": None, "about": "name, version and this list"},
    {"method": "GET", "path": "/api/v1/status", "auth": "read", "about": "bot status for the key's channels"},
    {"method": "GET", "path": "/api/v1/channels", "auth": "read", "about": "the channels this key may use"},
    {"method": "GET", "path": "/api/v1/channels/<channel>", "auth": "read", "about": "one channel"},
    {"method": "GET", "path": "/api/v1/channels/<channel>/videos", "auth": "read",
     "about": "latest videos (?limit=1-100, ?status=)"},
    {"method": "GET", "path": "/api/v1/channels/<channel>/topics", "auth": "read",
     "about": "scripts in the topic bank and ideas waiting"},
    {"method": "POST", "path": "/api/v1/channels/<channel>/topics", "auth": "write",
     "about": "add ideas; {\"build\": true} also makes their videos"},
    {"method": "POST", "path": "/api/v1/channels/<channel>/generate", "auth": "write",
     "about": "make videos now"},
    {"method": "POST", "path": "/api/v1/channels/<channel>/videos/<id>", "auth": "write",
     "about": "change a video's title / description / tags"},
    {"method": "GET", "path": "/api/v1/jobs/<job>", "auth": "read", "about": "status of a job this API started"},
]


# ------------------------------------------------------------------ store --

def _store_path() -> Path:
    return settings.root / "credentials" / "bot_api.json"


def _load() -> dict:
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except Exception:
        data = {}
    data.setdefault("keys", [])
    data.setdefault("bots", [])
    data.setdefault("jobs", {})
    return data


def _save(data: dict) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def public_key(row: dict) -> dict:
    """A key's record without the key itself or its hash."""
    return {k: v for k, v in row.items() if k not in {"key", "hash"}}


def create_key(name: str, permissions: list[str], channels: list[str], all_channels: bool) -> dict:
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise ValueError("a key needs a name")
    perms = sorted({p for p in permissions if p in {"read", "write"}} | {"read"})
    if not all_channels and not channels:
        raise ValueError("choose at least one channel, or all channels")
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    row = {"id": uuid.uuid4().hex[:10], "name": name, "permissions": perms,
           "channels": [] if all_channels else sorted(set(channels)), "all_channels": bool(all_channels),
           "created_at": _now(), "revoked_at": None, "last_used_at": None,
           "hash": hash_key(key), "key": key}
    with _LOCK:
        data = _load()
        data["keys"].append(row)
        _save(data)
    return row


def list_keys() -> list[dict]:
    return [public_key(row) for row in _load()["keys"]]


def reveal_key(key_id: str) -> str:
    row = next((r for r in _load()["keys"] if r["id"] == key_id), None)
    if not row:
        raise LookupError("no such key")
    if row.get("revoked_at"):
        raise ValueError("a revoked key cannot be copied")
    return row["key"]


def revoke_key(key_id: str) -> None:
    with _LOCK:
        data = _load()
        for row in data["keys"]:
            if row["id"] == key_id and not row.get("revoked_at"):
                row["revoked_at"] = _now()
        _save(data)


def delete_key(key_id: str) -> None:
    with _LOCK:
        data = _load()
        data["keys"] = [r for r in data["keys"] if r["id"] != key_id]
        _save(data)


def find_key(presented: str) -> dict | None:
    wanted = hash_key(presented)
    found = None
    for row in _load()["keys"]:
        if hmac.compare_digest(row.get("hash", ""), wanted):
            found = row
    return found


def _touch(key_id: str) -> None:
    with _LOCK:
        data = _load()
        for row in data["keys"]:
            if row["id"] == key_id:
                row["last_used_at"] = _now()
        _save(data)


def key_allows(row: dict, channel_id: str) -> bool:
    return bool(row.get("all_channels")) or channel_id in (row.get("channels") or [])


# ------------------------------------------------------------- the server --

class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _authorize(write: bool = False) -> dict:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer ") or not header[7:].strip():
        raise ApiError(401, "missing API key: send 'Authorization: Bearer <key>'")
    row = find_key(header[7:].strip())
    if row is None:
        raise ApiError(401, "unknown API key")
    if row.get("revoked_at"):
        raise ApiError(401, "this API key was revoked")
    if write and "write" not in row.get("permissions", []):
        raise ApiError(403, "this key may only read")
    _touch(row["id"])
    return row


def _channel(row: dict, channel_id: str):
    from .channels import load_channels

    if not key_allows(row, channel_id):
        raise ApiError(404, "no such channel")
    channel = next((c for c in load_channels() if c.id == channel_id), None)
    if channel is None:
        raise ApiError(404, "no such channel")
    return channel


def _visible_channels(row: dict) -> list:
    from .channels import load_channels

    return [c for c in load_channels() if key_allows(row, c.id)]


def _channel_info(channel) -> dict:
    from .pending_uploads import upload_limit_for_channel, uploads_today_count

    try:
        connected = Path(channel.token_path).exists()
    except Exception:
        connected = False
    return {
        "id": channel.id, "name": channel.name, "genre": channel.genre,
        "language": getattr(channel, "language", "en"),
        "verified_facts": bool(getattr(channel, "verified_facts", False)),
        "youtube_connected": connected,
        "uploads_today": uploads_today_count(channel.id),
        "upload_limit": upload_limit_for_channel(channel.id),
    }


def _video_rows(channel_id: str, limit: int, status: str | None = None, video_id: int | None = None) -> list[dict]:
    import sqlite3

    if not settings.db_path.exists():
        return []
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        sql = ("SELECT id, job_id, topic, title, status, COALESCE(content_type, 'short') AS content_type, "
               "video_url, publish_at, created_at, upload_date, views FROM videos WHERE channel = ?")
        params: list = [channel_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if video_id is not None:
            sql += " AND id = ?"
            params.append(video_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()
    try:
        from .video_qa import report_for_video

        for row in rows:
            report = report_for_video(row["id"])
            row["qa_verdict"] = report["verdict"] if report else None
            row["qa_decision"] = report["decision"] if report else None
    except Exception:
        pass
    return rows


def _body() -> dict:
    body = request.get_json(silent=True)
    if body is None:
        if request.data:
            raise ApiError(400, "the body must be JSON")
        return {}
    if not isinstance(body, dict):
        raise ApiError(400, "the body must be a JSON object")
    return body


def create_blueprint(start_job, jobs: dict) -> Blueprint:
    """`start_job(label, fn) -> job id` and `jobs` come from the dashboard's job runner."""
    bp = Blueprint("bot_api", __name__, url_prefix="/api/v1")

    @bp.errorhandler(ApiError)
    def _api_error(exc: ApiError):
        return jsonify({"error": exc.message, "status": exc.status}), exc.status

    def _job(row: dict, channel_id: str, label: str, fn) -> str:
        job_id = start_job(f"[{channel_id}] API ({row['name']}): {label}", fn)
        with _LOCK:
            data = _load()
            data["jobs"][job_id] = {"channel": channel_id, "key": row["id"], "label": label, "at": _now()}
            _save(data)
        return job_id

    @bp.get("")
    @bp.get("/")
    def index():
        return jsonify({"name": BOT_NAME, "version": API_VERSION, "api": "bot-api/1",
                        "auth": "Authorization: Bearer <key>", "endpoints": ENDPOINTS})

    @bp.get("/status")
    def status():
        row = _authorize()
        channels = _visible_channels(row)
        ids = [c.id for c in channels]
        counts: dict[str, int] = {}
        if ids and settings.db_path.exists():
            import sqlite3

            conn = sqlite3.connect(settings.db_path)
            try:
                marks = ",".join("?" * len(ids))
                for state, n in conn.execute(
                        f"SELECT status, COUNT(*) FROM videos WHERE channel IN ({marks}) GROUP BY status", ids):
                    counts[state] = n
            finally:
                conn.close()
        from .config import dashboard_automation_on

        return jsonify({
            "name": BOT_NAME, "version": API_VERSION, "time": _now(), "key": row["name"],
            "permissions": row["permissions"], "automation_on": dashboard_automation_on(),
            "channels": len(channels), "videos_by_status": counts,
            "jobs_running": sum(1 for j in jobs.values() if j.get("status") in {"queued", "running"}),
        })

    @bp.get("/channels")
    def channels():
        row = _authorize()
        return jsonify({"channels": [_channel_info(c) for c in _visible_channels(row)]})

    @bp.get("/channels/<channel_id>")
    def channel(channel_id):
        row = _authorize()
        return jsonify(_channel_info(_channel(row, channel_id)))

    @bp.get("/channels/<channel_id>/videos")
    def videos(channel_id):
        row = _authorize()
        _channel(row, channel_id)
        try:
            limit = max(1, min(100, int(request.args.get("limit", 20))))
        except ValueError:
            raise ApiError(400, "limit must be a number")
        return jsonify({"videos": _video_rows(channel_id, limit, request.args.get("status") or None)})

    @bp.get("/channels/<channel_id>/topics")
    def topics(channel_id):
        row = _authorize()
        ch = _channel(row, channel_id)
        from . import topic_ideas
        from .lessons import load_topics_for

        bank = load_topics_for(ch)
        scripts = [{"key": key, "title": str(raw.get("title") or key),
                    "source_url": str(raw.get("source_url") or "")} for key, raw in list(bank.items())[-200:]]
        return jsonify({"scripts": scripts, "ideas": topic_ideas.list_ideas(channel_id)})

    def _build(row, ch, subject: str, content_type: str, upload: bool) -> str:
        def job():
            from .genre_topics import generate_from_prompt
            from .lessons import load_lesson_for
            from .pipeline import run_pipeline

            long_form = content_type == "long"
            key = generate_from_prompt(ch, subject, scenes=20 if long_form else 8, long_form=long_form)
            assets = run_pipeline(load_lesson_for(ch, key), upload=upload, channel=ch, content_type=content_type)
            return f"Made video: {key} ({assets.job_id})"

        return _job(row, ch.id, f"build '{subject[:40]}' ({content_type})", job)

    @bp.post("/channels/<channel_id>/topics")
    def add_topics(channel_id):
        row = _authorize(write=True)
        ch = _channel(row, channel_id)
        body = _body()
        items = body.get("topics")
        if not isinstance(items, list) or not items or len(items) > 20:
            raise ApiError(400, "'topics' must be a list of 1-20 topics")
        build = bool(body.get("build"))
        content_type = str(body.get("content_type") or "short")
        if content_type not in {"short", "long"}:
            raise ApiError(400, "content_type must be short or long")
        from . import topic_ideas

        added, job_ids = [], []
        for item in items:
            if isinstance(item, str):
                item = {"title": item}
            if not isinstance(item, dict):
                raise ApiError(400, "each topic is a string or an object with a title")
            try:
                idea = topic_ideas.add_idea(channel_id, str(item.get("title") or ""),
                                            subject=str(item.get("subject") or ""), hook=str(item.get("hook") or ""),
                                            kind=str(item.get("kind") or ("any" if not build else content_type)),
                                            source=f"api:{row['name']}")
            except ValueError as exc:
                raise ApiError(400, str(exc))
            added.append(idea)
            if build:
                job_ids.append(_build(row, ch, idea.get("subject") or idea["title"], content_type,
                                      bool(body.get("upload", True))))
                topic_ideas.mark_used(channel_id, idea["id"], "built via API")
        return jsonify({"added": added, "jobs": job_ids}), 201

    @bp.post("/channels/<channel_id>/generate")
    def generate(channel_id):
        row = _authorize(write=True)
        ch = _channel(row, channel_id)
        body = _body()
        content_type = str(body.get("content_type") or "short")
        if content_type not in {"short", "long"}:
            raise ApiError(400, "content_type must be short or long")
        try:
            count = max(1, min(3, int(body.get("count", 1))))
        except (TypeError, ValueError):
            raise ApiError(400, "count must be 1-3")
        upload = bool(body.get("upload", True))
        topic = " ".join(str(body.get("topic") or "").split())
        if topic:
            return jsonify({"jobs": [_build(row, ch, topic, content_type, upload)]}), 202

        def job():
            if content_type == "long":
                from .daily_runner import run_long_batch

                results = run_long_batch(ch, count=count, upload=upload)
            else:
                from .daily_runner import run_daily_batch

                results = run_daily_batch(count=count, upload=upload, channel=ch)
            return "; ".join(f"{t}:{s}" for t, s in results)

        return jsonify({"jobs": [_job(row, channel_id, f"generate {count} {content_type}", job)]}), 202

    @bp.post("/channels/<channel_id>/videos/<int:video_id>")
    def update_video(channel_id, video_id):
        row = _authorize(write=True)
        ch = _channel(row, channel_id)
        found = _video_rows(channel_id, 1, video_id=video_id)
        if not found:
            raise ApiError(404, "no such video on this channel")
        video = found[0]
        body = _body()
        title = body.get("title")
        description = body.get("description")
        tags = body.get("tags")
        if title is None and description is None and tags is None:
            raise ApiError(400, "send at least one of title, description, tags")
        if title is not None and not isinstance(title, str) or description is not None and not isinstance(description, str):
            raise ApiError(400, "title and description must be text")
        if tags is not None and not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
            raise ApiError(400, "tags must be a list of text")
        from .youtube_upload import check_snippet_limits, update_snippet

        problems = check_snippet_limits(title, description, tags)
        if problems:
            raise ApiError(400, "; ".join(problems))
        on_youtube = False
        if video.get("video_url"):
            from .pending_uploads import _video_id_from_url

            try:
                update_snippet(ch, _video_id_from_url(video["video_url"]), title, description, tags)
                on_youtube = True
            except LookupError as exc:
                raise ApiError(404, str(exc))
            except Exception as exc:
                raise ApiError(502, f"YouTube refused the change: {exc}")
        else:
            # Not uploaded yet: the saved metadata is what will be uploaded.
            path = settings.runs_dir / video["job_id"] / "metadata.json"
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
            if title is not None:
                meta["title"] = title
            if description is not None:
                meta["description"] = description
            if tags is not None:
                meta["tags"] = tags
            if path.parent.exists():
                path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        if title is not None:
            import sqlite3

            conn = sqlite3.connect(settings.db_path)
            try:
                conn.execute("UPDATE videos SET title = ? WHERE id = ? AND channel = ?", (title, video_id, channel_id))
                conn.commit()
            finally:
                conn.close()
        return jsonify({"video": video_id, "updated": [k for k in ("title", "description", "tags")
                                                       if body.get(k) is not None], "on_youtube": on_youtube})

    @bp.get("/jobs/<job_id>")
    def job_status(job_id):
        row = _authorize()
        meta = _load()["jobs"].get(job_id)
        if not meta or not key_allows(row, meta["channel"]) or job_id not in jobs:
            raise ApiError(404, "no such job")
        job = jobs[job_id]
        return jsonify({"job": job_id, "channel": meta["channel"], "label": meta["label"],
                        "status": job.get("status"), "detail": job.get("detail", ""),
                        "created_at": job.get("created_at")})

    return bp


# ------------------------------------------------------- connected bots --

def list_bots() -> list[dict]:
    return [{k: v for k, v in bot.items() if k != "key"} for bot in _load()["bots"]]


def add_bot(name: str, url: str, key: str) -> dict:
    name = " ".join(str(name or "").split())[:60]
    url = str(url or "").strip().rstrip("/")
    if not name or not url.startswith(("http://", "https://")) or not key.strip():
        raise ValueError("a bot needs a name, an http(s) URL and its key")
    if url.endswith("/api/v1"):
        url = url[: -len("/api/v1")]
    with _LOCK:
        data = _load()
        data["bots"] = [b for b in data["bots"] if b["name"].lower() != name.lower()]
        bot = {"name": name, "url": url, "key": key.strip(), "added_at": _now(), "last_test": None}
        data["bots"].append(bot)
        _save(data)
    return {k: v for k, v in bot.items() if k != "key"}


def remove_bot(name: str) -> None:
    with _LOCK:
        data = _load()
        data["bots"] = [b for b in data["bots"] if b["name"].lower() != str(name).lower()]
        _save(data)


def call(name: str, method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
    """Call a connected bot's API: (HTTP status, JSON reply)."""
    bot = next((b for b in _load()["bots"] if b["name"].lower() == str(name).lower()), None)
    if bot is None:
        raise LookupError(f"no connected bot called '{name}'")
    if not path.startswith("/"):
        path = "/" + path
    if not path.startswith("/api/"):
        path = "/api/v1" + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(bot["url"] + path, data=data, method=method.upper(), headers={
        "Authorization": f"Bearer {bot['key']}", "Accept": "application/json",
        **({"Content-Type": "application/json"} if data is not None else {}),
        "User-Agent": f"{BOT_NAME}/{API_VERSION}",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        reply = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        reply = {"raw": raw.decode("utf-8", "replace")[:500]}
    return status, reply


def test_bot(name: str) -> dict:
    """Call the bot's /api/v1 and /api/v1/status; the result is remembered."""
    result: dict = {"at": _now()}
    try:
        status, info = call(name, "GET", "/api/v1")
        result["index"] = {"status": status, "name": info.get("name"), "version": info.get("version")}
        status, state = call(name, "GET", "/api/v1/status")
        result["status"] = {"status": status, "channels": state.get("channels"),
                            "error": state.get("error")}
        result["ok"] = result["index"]["status"] == 200 and status == 200
    except Exception as exc:
        result.update(ok=False, error=str(exc)[:300])
    with _LOCK:
        data = _load()
        for bot in data["bots"]:
            if bot["name"].lower() == str(name).lower():
                bot["last_test"] = result
        _save(data)
    return result
