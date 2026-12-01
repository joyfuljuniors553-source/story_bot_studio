"""Thumbnail Studio: design cards for a video in its channel's own style, redraw a
card with your own words, and set one on YouTube.

  design   1-3 cards from the video's title (and an optional direction), each
           made by the channel's own card design (pipeline.channel_thumbnail)
  redraw   the same picture with edited words: the card's saved plan is drawn
           again with `reuse_scene`, so no new AI image is made
  set      refused when the card fails the thumbnail check, when a 16:9 card
           would go on a Short or a 9:16 card on a long video, or when the video
           is not on this login's channel; the card is stored (as made, never
           reshaped) so thumbnail_memory checks later that YouTube shows it

Cards live in runs/thumbnail_studio/<channel>/<video>/<card>/.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

PLAN_FILES = ("cosmic_plan.json", "earth_plan.json", "cinematic_plan.json", "topic_plan.json", "plain_plan.json")
# The words a person may edit in each plan (the picture fields are kept).
EDITABLE = {
    "cosmic_plan.json": ("white", "gold"),
    "earth_plan.json": ("top", "white", "gold"),
    "cinematic_plan.json": ("name", "words"),
    "topic_plan.json": ("headline",),
    "plain_plan.json": ("headline",),
}


def _root(channel_id: str, video_id: str) -> Path:
    return settings.runs_dir / "thumbnail_studio" / channel_id / re.sub(r"[^\w-]", "", video_id)


def video_info(channel, video_id: str) -> dict:
    """Title and shape of a video on this channel (from YouTube)."""
    from .seo_expert import parse_duration
    from .youtube_upload import _youtube

    youtube = _youtube(channel.client_secret_path, channel.token_path)
    items = youtube.videos().list(part="snippet,contentDetails", id=video_id).execute().get("items") or []
    if not items:
        raise LookupError(f"video {video_id} was not found")
    seconds = parse_duration(items[0]["contentDetails"].get("duration"))
    short = _bot_content_type(video_id) == "short" if _bot_content_type(video_id) else 0 < seconds <= 180
    return {"id": video_id, "title": items[0]["snippet"]["title"], "short": short, "seconds": seconds,
            "channel_id": items[0]["snippet"].get("channelId")}


def _bot_content_type(video_id: str) -> str | None:
    import sqlite3

    if not settings.db_path.exists():
        return None
    conn = sqlite3.connect(settings.db_path)
    try:
        row = conn.execute("SELECT content_type FROM videos WHERE video_url LIKE ? ORDER BY id DESC LIMIT 1",
                           (f"%{video_id}%",)).fetchone()
    finally:
        conn.close()
    return str(row[0]) if row and row[0] else None


def _lesson_for(channel, video: dict):
    import sqlite3

    from .thumbnail_audit import _title_lesson

    if settings.db_path.exists():
        conn = sqlite3.connect(settings.db_path)
        try:
            row = conn.execute("SELECT topic FROM videos WHERE video_url LIKE ? AND channel = ? ORDER BY id DESC LIMIT 1",
                               (f"%{video['id']}%", channel.id)).fetchone()
        finally:
            conn.close()
        if row:
            try:
                from .lessons import load_lesson_for

                return load_lesson_for(channel, row[0])
            except Exception:
                pass
    title = re.split(r"\s+\|\s+", video["title"])[0]
    return _title_lesson(title, channel)


def _card_record(folder: Path) -> dict:
    from .thumbnail_check import check_thumbnail

    card = folder / "card.jpg"
    meta = json.loads((folder / "card.json").read_text(encoding="utf-8")) if (folder / "card.json").exists() else {}
    check = check_thumbnail(card)
    plan_file = next((name for name in PLAN_FILES if (folder / name).exists()), "")
    plan = json.loads((folder / plan_file).read_text(encoding="utf-8")) if plan_file else {}
    fields = {k: (" • ".join(plan[k]) if isinstance(plan.get(k), list) else str(plan.get(k) or ""))
              for k in EDITABLE.get(plan_file, ())}
    return {**meta, "id": folder.name, "file": str(card), "check": "ok" if check.ok else check.summary,
            "width": check.width, "height": check.height, "tall": check.height > check.width,
            "plan_file": plan_file, "fields": fields}


def cards(channel_id: str, video_id: str) -> list[dict]:
    root = _root(channel_id, video_id)
    if not root.exists():
        return []
    folders = sorted((f for f in root.iterdir() if (f / "card.jpg").exists()), key=lambda f: f.stat().st_mtime,
                     reverse=True)
    return [_card_record(f) for f in folders]


def design(channel, video_id: str, count: int = 1, direction: str = "") -> list[dict]:
    """Design 1-3 cards in the channel's own style; returns their records."""
    from .pipeline import channel_thumbnail
    from .thumbnails import DESIGN_DIRECTION

    count = max(1, min(3, int(count)))
    video = video_info(channel, video_id)
    lesson = _lesson_for(channel, video)
    made, errors = [], []
    for _ in range(count):
        folder = _root(channel.id, video_id) / uuid.uuid4().hex[:8]
        folder.mkdir(parents=True, exist_ok=True)
        token = DESIGN_DIRECTION.set(direction)
        try:
            channel_thumbnail(lesson, channel, folder / "card.jpg", None,
                              "short" if video["short"] else "long", keep_work=folder)
            _tidy(folder)
            (folder / "card.json").write_text(json.dumps({
                "video_id": video_id, "title": video["title"], "direction": direction, "short_video": video["short"],
                "made_at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
            made.append(_card_record(folder))
        except Exception as exc:
            errors.append(str(exc))
            shutil.rmtree(folder, ignore_errors=True)
        finally:
            DESIGN_DIRECTION.reset(token)
    if not made:
        raise RuntimeError(f"no card could be made: {'; '.join(errors)[:300]}")
    return made


def _tidy(folder: Path) -> None:
    """Keep the card, its plan and its pictures; drop text files and layers."""
    keep = {"card.jpg", "card.json", *PLAN_FILES}
    for path in folder.iterdir():
        if path.is_file() and path.name not in keep and path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            path.unlink(missing_ok=True)


def redraw(channel, video_id: str, card_id: str, fields: dict[str, str]) -> dict:
    """The same picture with the edited words. No new AI image is made."""
    folder = _root(channel.id, video_id) / card_id
    record = _card_record(folder)
    plan_file = record["plan_file"]
    if not plan_file:
        raise ValueError("this card has no saved plan to redraw from")
    plan = json.loads((folder / plan_file).read_text(encoding="utf-8"))
    for key in EDITABLE[plan_file]:
        if key in fields:
            value = " ".join(str(fields[key]).split())[:80]
            plan[key] = [w.strip() for w in value.split("•") if w.strip()] if isinstance(plan.get(key), list) else value
    vertical = bool(record.get("tall"))
    new = _root(channel.id, video_id) / uuid.uuid4().hex[:8]
    shutil.copytree(folder, new)
    (new / "card.jpg").unlink(missing_ok=True)
    out = new / "card.jpg"
    title = str(record.get("title") or "")
    if plan_file == "cosmic_plan.json":
        from .cosmic_thumbnail import compose

        compose(title, out, channel, vertical=vertical, plan=plan, reuse_scene=True)
    elif plan_file == "earth_plan.json":
        from .earth_poster_thumbnail import compose

        compose(title, out, channel, vertical=vertical, plan=plan, reuse_scene=True)
    elif plan_file == "cinematic_plan.json":
        from .cinematic_thumbnail import compose

        photo = next((p for p in (new / "article_photo.jpg", new / "story_portrait.jpg") if p.exists()), None)
        if photo is None:
            raise ValueError("the person's photo of this card was not kept")
        compose(str(plan.get("name") or title), photo, out, channel, vertical=vertical, plan=plan, reuse_scene=True)
    elif plan_file == "topic_plan.json":
        photo = Path(str(plan.get("photo") or ""))
        local = new / photo.name
        photo = local if local.exists() else photo
        style = plan.get("style")
        if style == "money":
            from .money_thumbnail import compose_money_thumbnail

            compose_money_thumbnail(plan["headline"], photo if photo.is_file() else None, out, channel,
                                    scene=plan.get("scene", ""), vertical=vertical)
        else:
            if not photo.is_file():
                raise ValueError("the photo of this card was not kept")
            module = {"space": "space_thumbnail", "earth": "earth_thumbnail", "ocean": "ocean_thumbnail"}[style]
            import importlib

            compose = getattr(importlib.import_module(f".{module}", __package__), f"compose_{style}_thumbnail")
            extra = {"kind": plan["kind"]} if style == "ocean" and plan.get("kind") else {}
            compose(plan["headline"], photo, out, channel, scene=plan.get("scene", ""), vertical=vertical, **extra)
    else:
        from .thumbnail_audit import _title_lesson
        from .thumbnails import compose_thumbnail

        art = Path(str(plan.get("art") or ""))
        art = new / art.name if (new / art.name).exists() else art
        if not art.is_file():
            raise ValueError("the picture of this card was not kept")
        compose_thumbnail(_title_lesson(title, channel), art, out, channel,
                          "short" if vertical else "long", headline=plan["headline"])
    (new / plan_file).write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    meta = json.loads((new / "card.json").read_text(encoding="utf-8"))
    meta.update(made_at=datetime.now(timezone.utc).isoformat(), redrawn_from=card_id)
    (new / "card.json").write_text(json.dumps(meta), encoding="utf-8")
    return _card_record(new)


def shape_problem(card_tall: bool, video_short: bool) -> str | None:
    if video_short and not card_tall:
        return "a 16:9 card cannot go on a Short (the Shorts shelf shows a 9:16 picture)"
    if card_tall and not video_short:
        return "a 9:16 card cannot go on a long video"
    return None


def set_on_youtube(channel, video_id: str, card_id: str, source: str = "studio") -> str:
    from .thumbnail_memory import video_on_login_channel
    from .youtube_upload import set_thumbnail

    folder = _root(channel.id, video_id) / card_id
    record = _card_record(folder)
    if record["check"] != "ok":
        raise ValueError(f"the card fails the thumbnail check: {record['check']}")
    video = video_info(channel, video_id)
    problem = shape_problem(record["tall"], video["short"])
    if problem:
        raise ValueError(problem)
    if not video_on_login_channel(channel, video_id):
        raise ValueError("the video is not on this login's YouTube channel")
    # set_thumbnail stores the card as made in thumbnail_memory, which later
    # checks that YouTube shows it (and sets it again, at most 4 times).
    set_thumbnail(video_id, Path(record["file"]), attempts=2, client_secret_file=channel.client_secret_path,
                  token_file=channel.token_path, channel_id=channel.id)
    try:
        from .seo_expert import latest_uploads, record_change

        current = next((v for v in latest_uploads(channel, 50) if v["id"] == video_id), None)
        if current:
            record_change(channel.id, video_id, ["thumbnail"], {"title": current["title"], "card": "previous"},
                          {"card": record["file"]}, current["views"], current["published_at"], source)
    except Exception as exc:
        print(f"[studio] change not recorded for measuring: {exc}")
    return record["file"]
