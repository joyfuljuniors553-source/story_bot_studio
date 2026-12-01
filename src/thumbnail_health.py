"""Thumbnail health: what YouTube really shows for every public video, and the fix.

For each public video of a channel the picture viewers see is fetched (a Short:
sardefault.jpg, or maxresdefault.jpg where YouTube does not serve it; a long
video: mqdefault.jpg) and labelled:

  ok           our card (or a custom card) is shown
  frame        YouTube's own auto frame: no custom card is set
  wrong_shape  a 16:9 card on a Short, or a 9:16 card on a long video
  no_picture   a blank card, or nearly one colour
  text_cut     text runs into the picture's left or right edge
  different    a different card than the one the bot stored for this video
  waiting      not public yet (checked later)

The result is saved per video with a time (thumb_health). A fix sets the stored
card again when the bot has the card made for this video and its shape fits;
otherwise the Thumbnail Studio designs a new card in the channel's style from
the video's current title and sets it, only if it passes the card check and its
shape fits. The scheduled job (the Guardian) fixes at most FIXES_PER_DAY per
channel a day; the Thumbnail Studio tab has "Fix" per video and "Fix all".
"""
from __future__ import annotations

import io
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

FIXES_PER_DAY = 3
PROBLEMS = {"frame", "wrong_shape", "no_picture", "text_cut", "different"}
LABELS = {
    "ok": "✅ OK",
    "frame": "❌ YouTube's auto frame (no card)",
    "wrong_shape": "❌ Card of the wrong shape",
    "no_picture": "❌ Card with no picture",
    "text_cut": "⚠️ Text cut off",
    "different": "❌ Not the card we stored",
    "waiting": "⏳ Not public yet",
}


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS thumb_health (
        channel TEXT, video_id TEXT, title TEXT, short INTEGER, state TEXT, note TEXT,
        checked_at TEXT, fixed_at TEXT, PRIMARY KEY (channel, video_id))""")
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------- pictures --

def shown_picture(video_id: str, short: bool):
    """(PIL grey image, url) of what viewers see, or (None, '') when it cannot be fetched."""
    from PIL import Image

    from .pending_uploads import youtube_picture_urls

    for url in youtube_picture_urls(video_id, short):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 story-bot-studio"})
            with urllib.request.urlopen(req, timeout=20) as response:
                return Image.open(io.BytesIO(response.read())).convert("L"), url
        except Exception:
            continue
    return None, ""


def card_for(video_id: str, channel) -> Path | None:
    """The card the bot made for this video: still in thumbnail memory, or its run's thumbnail.jpg."""
    try:
        from .thumbnail_memory import _card_file, _conn as memory_conn

        with memory_conn() as conn:
            row = conn.execute("SELECT channel, card FROM thumb_memory WHERE video_id = ?", (video_id,)).fetchone()
        if row and row[1] and row[0] == channel.id:
            return _card_file(row[1], video_id)
    except Exception:
        pass
    try:
        from .thumbnail_audit import _bot_row

        own = _bot_row(video_id)
        if own is not None and own["thumbnail_path"] and Path(own["thumbnail_path"]).is_file():
            return Path(own["thumbnail_path"])
    except Exception:
        pass
    return None


def _sharpness(image) -> float:
    import numpy as np
    from PIL import ImageFilter

    edges = np.asarray(image.filter(ImageFilter.FIND_EDGES), dtype=float)
    return float(edges.mean())


def card_area(shown, short: bool):
    """For a Short shown on maxresdefault (16:9), the tall card sits in the middle on a blur."""
    if short and shown.width > shown.height:
        width = round(shown.height * 9 / 16)
        left = (shown.width - width) // 2
        return shown.crop((left, 0, left + width, shown.height)), shown
    return shown, None


def wrong_shape(shown, short: bool) -> bool:
    """A 16:9 card on a Short fills the whole 16:9 frame instead of a blurred background
    around a tall card; a 9:16 card on a long video leaves blurred or plain bars."""
    import numpy as np

    width = shown.width
    side = shown.crop((0, 0, width // 5, shown.height))
    middle = shown.crop((width * 2 // 5, 0, width * 3 // 5, shown.height))
    side_sharp, middle_sharp = _sharpness(side), _sharpness(middle)
    if short and width > shown.height:
        # Our tall card: the sides are a soft blur of it. A wide card: sides as sharp as the middle.
        return side_sharp > 0.7 * middle_sharp and side_sharp > 4
    if not short:
        bars = float(np.asarray(side, dtype=float).std()) < 6 or side_sharp < 0.25 * max(middle_sharp, 1)
        return bars and middle_sharp > 4
    return False


def no_picture(card) -> bool:
    import numpy as np

    pixels = np.asarray(card.resize((64, 64)), dtype=float)
    return float(pixels.std()) < 12


def text_cut(card) -> bool:
    """Bright, sharp strokes (text) touching the card's left or right edge column."""
    import numpy as np
    from PIL import ImageFilter

    small = card.resize((320, round(320 * card.height / card.width)))
    edges = np.asarray(small.filter(ImageFilter.FIND_EDGES), dtype=float)
    pixels = np.asarray(small, dtype=float)
    columns = [edges[:, :3], edges[:, -3:]]
    inner = edges[:, 12:-12].mean() or 1
    for column, bright in ((columns[0], pixels[:, :3]), (columns[1], pixels[:, -3:])):
        strokes = (column > 60) & (bright > 200)
        if strokes.mean() > 0.06 and column.mean() > 2.5 * inner:
            return True
    return False


def classify(video: dict, shown, stored: Path | None) -> tuple[str, str]:
    from PIL import Image

    from .pending_uploads import pictures_match
    from .thumbnail_audit import thumbnail_state

    if thumbnail_state(video["id"]) == "missing":
        return "frame", "YouTube shows a frame it picked itself"
    card, _frame = card_area(shown, video["short"])
    if wrong_shape(shown, video["short"]):
        return "wrong_shape", "16:9 card on a Short" if video["short"] else "9:16 card on a long video"
    if no_picture(card):
        return "no_picture", "the card is blank or nearly one colour"
    if stored is not None:
        with Image.open(stored) as ours:
            if not pictures_match(shown, ours.convert("L")):
                return "different", "YouTube shows another picture than the card the bot made"
    if text_cut(card):
        return "text_cut", "text touches the edge of the card"
    return "ok", ""


# ------------------------------------------------------------------ check --

def check_channel(channel, limit: int = 30, videos: list[dict] | None = None) -> dict:
    """Label every recent public video and save the result; returns counts per label."""
    from .seo_expert import latest_uploads

    videos = videos if videos is not None else latest_uploads(channel, limit)
    counts: dict[str, int] = {}
    conn = _conn()
    try:
        for video in videos[:limit]:
            if video.get("privacy") != "public":
                state, note = "waiting", str(video.get("privacy") or "")
            else:
                shown, url = shown_picture(video["id"], video["short"])
                if shown is None:
                    state, note = "waiting", "no public picture yet"
                else:
                    try:
                        state, note = classify(video, shown, card_for(video["id"], channel))
                    except Exception as exc:
                        state, note = "waiting", f"could not be checked: {str(exc)[:120]}"
            counts[state] = counts.get(state, 0) + 1
            conn.execute("""INSERT INTO thumb_health (channel, video_id, title, short, state, note, checked_at)
                            VALUES (?,?,?,?,?,?,?) ON CONFLICT(channel, video_id) DO UPDATE SET
                            title=excluded.title, short=excluded.short, state=excluded.state,
                            note=excluded.note, checked_at=excluded.checked_at""",
                         (channel.id, video["id"], video["title"], 1 if video["short"] else 0, state, note, _now()))
        conn.commit()
    finally:
        conn.close()
    return counts


def health(channel_id: str) -> list[dict]:
    conn = _conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM thumb_health WHERE channel = ? ORDER BY (state IN ('frame','wrong_shape','no_picture',"
            "'text_cut','different')) DESC, checked_at DESC", (channel_id,))]
    finally:
        conn.close()
    for row in rows:
        row["label"] = LABELS.get(row["state"], row["state"])
        row["problem"] = row["state"] in PROBLEMS
    return rows


def fixes_today(channel_id: str) -> int:
    conn = _conn()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM thumb_health WHERE channel = ? AND substr(fixed_at, 1, 10) = ?",
                                (channel_id, datetime.now(timezone.utc).date().isoformat())).fetchone()[0])
    finally:
        conn.close()


# -------------------------------------------------------------------- fix --

def fix(channel, video_id: str) -> str:
    """Put the right card on: the stored one when its shape fits, else a new design."""
    from PIL import Image

    from . import thumbnail_studio
    from .thumbnail_memory import video_on_login_channel
    from .youtube_upload import set_thumbnail

    video = thumbnail_studio.video_info(channel, video_id)
    if not video_on_login_channel(channel, video_id):
        raise ValueError("the video is not on this login's YouTube channel")
    result = ""
    stored = card_for(video_id, channel)
    if stored is not None:
        from .thumbnail_check import check_thumbnail

        with Image.open(stored) as card:
            fits = (card.height > card.width) == bool(video["short"])
        if fits and check_thumbnail(stored).ok:
            set_thumbnail(video_id, stored, attempts=2, client_secret_file=channel.client_secret_path,
                          token_file=channel.token_path, channel_id=channel.id)
            result = "the card made for this video was set again"
    if not result:
        made = thumbnail_studio.design(channel, video_id, 1, f"headline idea from the current title: {video['title']}")
        card = next((c for c in made if c["check"] == "ok"), None)
        if card is None:
            raise ValueError("the new card did not pass the thumbnail check")
        thumbnail_studio.set_on_youtube(channel, video_id, card["id"], source="thumbnail health")
        result = "a new card in the channel's style was set"
    conn = _conn()
    try:
        conn.execute("UPDATE thumb_health SET state = 'ok', note = ?, fixed_at = ? WHERE channel = ? AND video_id = ?",
                     (result, _now(), channel.id, video_id))
        conn.commit()
    finally:
        conn.close()
    return result


def fix_all(channel, limit: int = 10) -> list[str]:
    notes = []
    for row in [r for r in health(channel.id) if r["problem"]][:limit]:
        try:
            notes.append(f"{row['title'][:50]}: {fix(channel, row['video_id'])}")
        except Exception as exc:
            notes.append(f"{row['title'][:50]}: not fixed ({str(exc)[:120]})")
    return notes


def daily(channel) -> list[str]:
    """The scheduled job: check, then fix at most FIXES_PER_DAY a day."""
    counts = check_channel(channel)
    room = FIXES_PER_DAY - fixes_today(channel.id)
    notes = [f"{channel.id}: thumbnails {counts}"]
    if room > 0:
        notes += fix_all(channel, room)
    return notes
