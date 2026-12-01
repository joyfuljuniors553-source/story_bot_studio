"""Autopilot: SEO, thumbnails and description cleanup without clicking.

Once a day per channel (the daily GitHub run calls `python -m src.cli autopilot`;
the SEO Expert tab has a "Run autopilot now" button):

  pick      public videos at least MIN_AGE_DAYS old, doing worse than the
            channel's median views per day, not changed in the last COOLDOWN_DAYS
  seo       the SEO_PER_DAY weakest get new title, description, tags and
            hashtags from the SEO Expert, applied on YouTube
  thumbnail THUMBS_PER_DAY gets a new card from the Thumbnail Studio, only if
            it passes the thumbnail check and its shape fits the video
  cleanup   up to CLEANUPS_PER_DAY descriptions that carry stock filler
            sentences lose them (no AI; source and credit lines stay)
  measure   changes that are a week old are measured (before / after)

Everything is logged (shown on the SEO Expert tab) and one summary
notification is sent a day. Settings (.env):

  AUTOPILOT=off | all | seo | thumbnails     (default off: switch it on yourself)
  AUTOPILOT_SKIP=channel_a,channel_b          channels left alone
"""
from __future__ import annotations

import os
import sqlite3
import statistics
from datetime import datetime, timedelta, timezone

from .config import settings

SEO_PER_DAY = 2
THUMBS_PER_DAY = 1
CLEANUPS_PER_DAY = 10
MIN_AGE_DAYS = 3
COOLDOWN_DAYS = 30
THUMB_DIRECTION = "clearer and more curious than the current card; one bold idea, few words"


def mode() -> str:
    value = os.getenv("AUTOPILOT", "off").strip().lower()
    return value if value in {"all", "seo", "thumbnails"} else "off"


def enabled(channel) -> dict:
    skip = {c.strip() for c in os.getenv("AUTOPILOT_SKIP", "").split(",") if c.strip()}
    current = "off" if channel.id in skip else mode()
    return {"seo": current in {"all", "seo"}, "thumbnails": current in {"all", "thumbnails"},
            "cleanup": current != "off"}


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS autopilot_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT, day TEXT, kind TEXT,
        video_id TEXT, title TEXT, result TEXT, at TEXT)""")
    return conn


def log(channel_id: str, kind: str, video_id: str, title: str, result: str) -> None:
    now = datetime.now(timezone.utc)
    conn = _conn()
    try:
        conn.execute("INSERT INTO autopilot_log (channel, day, kind, video_id, title, result, at) VALUES (?,?,?,?,?,?,?)",
                     (channel_id, now.date().isoformat(), kind, video_id, str(title)[:120], str(result)[:400],
                      now.isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()


def done_today(channel_id: str, kind: str) -> int:
    conn = _conn()
    try:
        return int(conn.execute(
            "SELECT COUNT(*) FROM autopilot_log WHERE channel = ? AND kind = ? AND day = ? AND result NOT LIKE 'skipped%'",
            (channel_id, kind, datetime.now(timezone.utc).date().isoformat())).fetchone()[0])
    finally:
        conn.close()


def recent_log(channel_id: str, limit: int = 30) -> list[str]:
    conn = _conn()
    try:
        rows = conn.execute("SELECT at, kind, title, result FROM autopilot_log WHERE channel = ? ORDER BY id DESC LIMIT ?",
                            (channel_id, limit)).fetchall()
    finally:
        conn.close()
    return [f"{r['at'][:16].replace('T', ' ')} · {r['kind']} · {r['title'][:60]} · {r['result']}" for r in rows]


def _recently_changed(channel_id: str) -> set[str]:
    from .seo_expert import changes

    since = (datetime.now(timezone.utc) - timedelta(days=COOLDOWN_DAYS)).isoformat()
    return {c["video_id"] for c in changes(channel_id, 1000) if c["applied_at"] >= since}


def candidates(channel, videos: list[dict]) -> list[dict]:
    """Public videos old enough to judge, below the channel's median pace, weakest first."""
    old = [v for v in videos if v.get("privacy") == "public" and v.get("age_days", 0) >= MIN_AGE_DAYS]
    if not old:
        return []
    median = statistics.median(v["views_per_day"] for v in old)
    skip = _recently_changed(channel.id)
    weak = [v for v in old if v["views_per_day"] < median and v["id"] not in skip]
    return sorted(weak, key=lambda v: v["views_per_day"])


def has_filler(description: str) -> bool:
    from .video_qa import is_filler, sentences

    return any(is_filler(s) for s in sentences(description.replace("\n", " ")))


def clean_description(description: str) -> str:
    """The description without its stock filler sentences; everything else as it was."""
    from .video_qa import is_filler, sentences

    out = []
    for line in description.split("\n"):
        parts = sentences(line)
        if parts and any(is_filler(s) for s in parts):
            kept = [s for s in parts if not is_filler(s)]
            if kept:
                out.append(" ".join(kept))
            continue
        out.append(line)
    import re

    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def run_channel(channel, *, only_video: str | None = None, seo_limit: int | None = None,
                thumb_limit: int | None = None, cleanup_limit: int | None = None, force: bool = False) -> list[str]:
    """One day's autopilot for one channel. `only_video` + `force` is the one-video live trial."""
    from . import seo_expert, thumbnail_studio
    from .youtube_upload import update_snippet

    switch = enabled(channel) if not force else {"seo": True, "thumbnails": True, "cleanup": True}
    if not any(switch.values()):
        return [f"{channel.id}: autopilot off"]
    notes: list[str] = []
    try:
        measured = seo_expert.measure_due(channel)
        for line in measured:
            log(channel.id, "measure", line.split(":")[0], "", line)
        if measured:
            notes.append(f"{channel.id}: measured {len(measured)} change(s) from a week ago")
    except Exception as exc:
        notes.append(f"{channel.id}: measuring failed: {exc}")
    try:
        videos = seo_expert.latest_uploads(channel, 50)
    except Exception as exc:
        return notes + [f"{channel.id}: could not read the channel's videos: {exc}"]
    if only_video:
        videos = [v for v in videos if v["id"] == only_video]
        if not videos:
            return notes + [f"{channel.id}: {only_video} is not among the latest 50 uploads"]
    weak = videos if only_video else candidates(channel, videos)

    if switch["cleanup"]:
        room = (cleanup_limit if cleanup_limit is not None else CLEANUPS_PER_DAY) - done_today(channel.id, "cleanup")
        for video in [v for v in videos if has_filler(v["description"])][:max(0, room)]:
            try:
                clean = clean_description(video["description"])
                update_snippet(channel, video["id"], description=clean)
                log(channel.id, "cleanup", video["id"], video["title"],
                    f"filler removed ({len(video['description'])} -> {len(clean)} chars)")
                notes.append(f"{channel.id}: filler removed from '{video['title'][:50]}'")
            except Exception as exc:
                log(channel.id, "cleanup", video["id"], video["title"], f"skipped: {exc}")

    if switch["seo"]:
        room = (seo_limit if seo_limit is not None else SEO_PER_DAY) - done_today(channel.id, "seo")
        for video in weak[:max(0, room)]:
            try:
                suggestion = seo_expert.optimise_video(channel, video["id"])
                if not suggestion["titles"]:
                    raise ValueError("no title passed the rules")
                seo_expert.save_suggestion(channel.id, suggestion)
                seo_expert.apply(channel, suggestion, title=suggestion["titles"][0], description=True,
                                 tags=True, hashtags=True, source="autopilot")
                log(channel.id, "seo", video["id"], video["title"], f"applied: {suggestion['titles'][0]}")
                notes.append(f"{channel.id}: SEO '{video['title'][:45]}' -> '{suggestion['titles'][0]}'")
            except Exception as exc:
                log(channel.id, "seo", video["id"], video["title"], f"skipped: {exc}")
                notes.append(f"{channel.id}: SEO skipped on '{video['title'][:45]}': {str(exc)[:120]}")

    if switch["thumbnails"]:
        from .pending_uploads import thumbnail_upload_allowed

        room = (thumb_limit if thumb_limit is not None else THUMBS_PER_DAY) - done_today(channel.id, "thumbnail")
        if not thumbnail_upload_allowed(channel.id):
            room = 0
            notes.append(f"{channel.id}: thumbnails not allowed on this channel yet (verify it on YouTube)")
        for video in weak[:max(0, room)]:
            try:
                card = next((c for c in thumbnail_studio.design(channel, video["id"], 1, THUMB_DIRECTION)
                             if c["check"] == "ok"), None)
                if card is None:
                    raise ValueError("the new card did not pass the thumbnail check")
                thumbnail_studio.set_on_youtube(channel, video["id"], card["id"], source="autopilot")
                log(channel.id, "thumbnail", video["id"], video["title"], f"new card set: {card['file']}")
                notes.append(f"{channel.id}: new thumbnail on '{video['title'][:50]}'")
            except Exception as exc:
                log(channel.id, "thumbnail", video["id"], video["title"], f"skipped: {exc}")
                notes.append(f"{channel.id}: thumbnail skipped on '{video['title'][:45]}': {str(exc)[:120]}")
    return notes or [f"{channel.id}: nothing to do today"]


def run_all() -> list[str]:
    from .channels import load_channels
    from .notifier import notify

    if mode() == "off":
        return ["autopilot is off (AUTOPILOT=all|seo|thumbnails in .env switches it on)"]
    notes: list[str] = []
    for channel in load_channels():
        if not channel.token_path.exists():
            continue
        try:
            notes += run_channel(channel)
        except Exception as exc:
            notes.append(f"{channel.id}: autopilot failed: {exc}")
    changed = [n for n in notes if "->" in n or "new thumbnail" in n or "filler removed" in n or "measured" in n]
    if changed:
        notify("🤖 Autopilot today\n" + "\n".join(f"• {n}" for n in changed)[:3400])
    return notes
