"""Topic bank of ideas waiting to become videos, per channel.

Ideas come from the Bot API (another bot), the SEO Expert and the competitor
hook analysis. The daily run takes the oldest waiting idea before choosing a
subject itself (verified_facts.write_next_lesson). Stored in
data/topic_ideas.json, which travels with the bot's state in CI.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone

from .config import settings

_LOCK = threading.Lock()
MAX_TRIES = 2


def _path():
    return settings.root / "data" / "topic_ideas.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def add_idea(channel_id: str, title: str, *, subject: str = "", hook: str = "", kind: str = "any",
             source: str = "manual") -> dict:
    """Add one idea; an idea with the same title or subject already waiting is returned instead."""
    title = " ".join(str(title or "").split())[:200]
    if not title:
        raise ValueError("an idea needs a title")
    if kind not in {"short", "long", "any"}:
        raise ValueError("kind must be short, long or any")
    with _LOCK:
        data = _load()
        ideas = data.setdefault(channel_id, [])
        for idea in ideas:
            if idea["status"] == "waiting" and (
                    _norm(idea["title"]) == _norm(title) or (subject and _norm(idea.get("subject")) == _norm(subject))):
                return idea
        idea = {"id": uuid.uuid4().hex[:12], "title": title, "subject": " ".join(str(subject or "").split())[:200],
                "hook": " ".join(str(hook or "").split())[:300], "kind": kind, "source": source,
                "added_at": datetime.now(timezone.utc).isoformat(), "status": "waiting", "tries": 0,
                "video_topic": ""}
        ideas.append(idea)
        _save(data)
        return idea


def list_ideas(channel_id: str, status: str | None = None) -> list[dict]:
    return [idea for idea in _load().get(channel_id, []) if status is None or idea["status"] == status]


def next_idea(channel_id: str, kind: str) -> dict | None:
    for idea in list_ideas(channel_id, "waiting"):
        if idea["kind"] in {kind, "any"}:
            return idea
    return None


def _update(channel_id: str, idea_id: str, **changes) -> None:
    with _LOCK:
        data = _load()
        for idea in data.get(channel_id, []):
            if idea["id"] == idea_id:
                idea.update(changes)
        _save(data)


def mark_used(channel_id: str, idea_id: str, topic_key: str) -> None:
    _update(channel_id, idea_id, status="used", video_topic=topic_key,
            used_at=datetime.now(timezone.utc).isoformat())


def mark_failed(channel_id: str, idea_id: str, error: str) -> None:
    idea = next((i for i in list_ideas(channel_id) if i["id"] == idea_id), None)
    if not idea:
        return
    tries = int(idea.get("tries") or 0) + 1
    _update(channel_id, idea_id, tries=tries, error=str(error)[:200],
            status="failed" if tries >= MAX_TRIES else "waiting")


def remove_idea(channel_id: str, idea_id: str) -> bool:
    with _LOCK:
        data = _load()
        before = len(data.get(channel_id, []))
        data[channel_id] = [i for i in data.get(channel_id, []) if i["id"] != idea_id]
        _save(data)
        return len(data[channel_id]) < before
