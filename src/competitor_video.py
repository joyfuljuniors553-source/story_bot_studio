"""Why one competitor video is getting views, read from its public data and its thumbnail.

The thumbnail image goes to a vision model (Gemini) with the public facts: title,
description, tags, views, views per day against that channel's usual, publish
date (its age is counted from published_at), length. The answer covers the hook
(title + thumbnail together), the curiosity or emotion used, the thumbnail
layout (words, colours, focus, faces present yes/no), the SEO, length and timing,
3 lessons, and 3 original title + hook ideas for our channel, each addable to
the topic bank or made into a video with one click.

Rules given to the model and enforced after: no person is identified from their
face (only "a person"); their title, lines and picture are never copied (titles
too close to theirs are dropped); hooks must be true (on a fact channel each idea
is checked against its Wikipedia article). The last analysis per video is kept,
so a reload does not call the AI again.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.request
from datetime import datetime, timezone

from .config import settings

SCHEMA = (
    '{"verdict": "<one sentence: the main reason it works>", '
    '"hook": {"promise": "<what title + thumbnail promise together>", "emotion": "<curiosity|fear|awe|urgency|...>", '
    '"likely_opening": "<what the first seconds most likely say, marked as inferred>"}, '
    '"thumbnail": {"text_words": "<words on it, or none>", "colours": "...", "focus": "<what the eye goes to>", '
    '"faces_present": true|false, "layout": "<where things sit>"}, '
    '"seo": {"main_keyword": "...", "keywords_in_title": ["..."], "keywords_in_first_lines": ["..."], '
    '"tags_strategy": "..."}, '
    '"length_and_timing": "<length, age when it took off, why the length suits it>", '
    '"lessons": ["...", "...", "..."], '
    '"our_ideas": [{"title": "<our original title, under 70 chars>", "hook": "<our true first line, under 20 words>", '
    '"subject": "<the Wikipedia article it would be written from>"}]}'
)


def _conn():
    from .db import connect

    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS competitor_video_analysis (
        channel TEXT NOT NULL, video_id TEXT NOT NULL, created_at TEXT NOT NULL, result_json TEXT NOT NULL,
        PRIMARY KEY (channel, video_id))""")
    return conn


def cached(channel_id: str, video_id: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT created_at, result_json FROM competitor_video_analysis WHERE channel = ? AND video_id = ?",
                           (channel_id, video_id)).fetchone()
    finally:
        conn.close()
    return None if not row else {"created_at": row[0], **json.loads(row[1])}


def analysed_ids(channel_id: str) -> set[str]:
    conn = _conn()
    try:
        return {r[0] for r in conn.execute("SELECT video_id FROM competitor_video_analysis WHERE channel = ?",
                                           (channel_id,))}
    finally:
        conn.close()


def _save(channel_id: str, video_id: str, result: dict) -> None:
    conn = _conn()
    try:
        conn.execute("INSERT OR REPLACE INTO competitor_video_analysis VALUES (?, ?, ?, ?)",
                     (channel_id, video_id, datetime.now(timezone.utc).isoformat(), json.dumps(result, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def _vision_json(prompt: str, image: bytes | None) -> dict:
    """Gemini with the thumbnail attached; the text-only chain when that fails."""
    from .genre_topics import _extract_json
    from .seo_expert import strong_json

    if image:
        keys = [k for k in (settings.gemini_api_key, settings.gemini_api_key_2) if k]
        for model in dict.fromkeys(["gemini-3-flash-preview", settings.gemini_model]):
            for key in keys:
                body = json.dumps({
                    "contents": [{"parts": [{"text": prompt}, {"inline_data": {
                        "mime_type": "image/jpeg", "data": base64.b64encode(image).decode()}}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.6},
                }).encode("utf-8")
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
                try:
                    with urllib.request.urlopen(urllib.request.Request(
                            url, data=body, headers={"Content-Type": "application/json"}), timeout=120) as r:
                        payload = json.loads(r.read())
                    result = _extract_json(payload["candidates"][0]["content"]["parts"][0]["text"])
                    result["saw_thumbnail"] = True
                    return result
                except Exception as exc:
                    print(f"[competitors] vision with {model} failed: {str(exc)[:120]}")
    result = strong_json(prompt + "\n(The thumbnail image could not be attached; say so and judge it from the "
                                  "title only.)")
    result["saw_thumbnail"] = False
    return result


def analyse(channel, video_id: str, force: bool = False) -> dict:
    """The analysis of one competitor video (the stored one unless `force`)."""
    from .competitors import _conn as comp_conn, _service, too_similar
    from .seo_expert import check_hooks, parse_duration

    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id or ""):
        raise ValueError("bad video id")
    if not force:
        old = cached(channel.id, video_id)
        if old:
            return old
    items = _service(channel).videos().list(part="snippet,statistics,contentDetails", id=video_id).execute().get("items") or []
    if not items:
        raise ValueError("that video is not available")
    v = items[0]
    snip, stats = v["snippet"], v.get("statistics", {})
    conn = comp_conn()
    try:
        row = conn.execute("SELECT ratio FROM competitor_videos WHERE channel = ? AND video_id = ?",
                           (channel.id, video_id)).fetchone()
    finally:
        conn.close()
    ratio = float(row["ratio"] or 0) if row else 0.0
    published = snip.get("publishedAt", "")
    try:
        age_days = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(published.replace("Z", "+00:00")))
                       .total_seconds() / 86400)
    except ValueError:
        age_days = 0.0
    views = int(stats.get("viewCount", 0) or 0)
    seconds = parse_duration(v["contentDetails"].get("duration", ""))
    image = None
    for name in ("maxresdefault", "hqdefault"):
        try:
            with urllib.request.urlopen(f"https://i.ytimg.com/vi/{video_id}/{name}.jpg", timeout=20) as r:
                image = r.read()
            break
        except Exception:
            continue
    facts = (f'Video: "{snip.get("title")}" by {snip.get("channelTitle")}\n'
             f"Published {published[:10]} ({age_days:.1f} days ago), {seconds // 60}:{seconds % 60:02d} long "
             f"({'Short' if 0 < seconds <= 180 else 'long video'}).\n"
             f"Views {views} ({views / max(age_days, 1):.0f} a day), likes {stats.get('likeCount')}, "
             f"comments {stats.get('commentCount')}; {ratio:.1f}x that channel's usual views per day.\n"
             f"Tags: {', '.join(snip.get('tags') or []) or 'none'}\n"
             f"Description (start):\n{snip.get('description', '')[:1500]}")
    result = _vision_json(
        "You are a senior YouTube strategist. Explain precisely why this competitor video is getting views. "
        "Never identify a real person from their face: say only 'a person' and describe expression, pose and "
        "framing (a name is fine only when it is written in the title or on the image). Never copy their title, "
        "lines or thumbnail. Our 3 ideas must be original and true (speculation only as a question), on subjects "
        "that fit OUR channel.\n\n"
        f"OUR CHANNEL: {channel.name} ({channel.genre}); fact channel: {bool(getattr(channel, 'verified_facts', False))}\n\n"
        f"{facts}\n\nThe attached image is their thumbnail.\n\nReturn JSON only:\n{SCHEMA}", image)
    ideas, dropped = [], []
    for idea in result.get("our_ideas") or []:
        title = " ".join(str(idea.get("title") or "").split())
        if not title or len(title) >= 70 or too_similar(title, str(snip.get("title"))):
            dropped.append(f"'{title[:80]}': too close to their title or too long")
        else:
            ideas.append({**idea, "title": title})
    ideas, untrue = check_hooks(channel, ideas)
    result.update({"our_ideas": ideas[:3], "dropped": dropped + untrue, "video_id": video_id,
                   "their_title": snip.get("title"), "channel_title": snip.get("channelTitle"), "views": views,
                   "ratio": ratio, "published_at": published, "age_days": round(age_days, 1), "seconds": seconds})
    _save(channel.id, video_id, result)
    return result
