"""Competitor hook analysis: what makes competitors' best recent videos work.

From the competitors' best videos of the last 30 days (views per day against
their own usual, title, start of description, tags: all public data) the
stronger model writes hook patterns and why they work, title formulas,
thumbnail text styles, gaps nobody covers, what underperforms, and 8 original
hooks + titles for this channel, each addable to the topic bank.

Never copied: a suggested title that repeats a competitor's (competitors.
too_similar) is dropped and the drop is listed. Hooks must be true. The
latest analysis per channel is stored and shown on the SEO Expert tab.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

SCHEMA = (
    '{"hook_patterns": [{"pattern": str, "example_from": str, "why_it_works": str}], '
    '"title_formulas": [{"formula": str, "why": str}], '
    '"thumbnail_text_styles": [{"style": str, "seen_on": str}], '
    '"gaps": [{"gap": str, "evidence": str}], '
    '"underperforms": [{"what": str, "evidence": str}], '
    '"our_hooks": [{"title": str, "hook": str, "subject": str, "why": str}], "data_gaps": [str]}'
)


def gather(channel, limit: int = 25) -> dict:
    """The competitors' recent videos with their public description start and tags."""
    from .competitors import _service, overview

    videos = overview(channel.id, limit=limit)["videos"]
    gaps: list[str] = []
    details: dict[str, dict] = {}
    if videos:
        try:
            youtube = _service(channel)
            ids = [v["video_id"] for v in videos]
            for start in range(0, len(ids), 50):
                resp = youtube.videos().list(part="snippet", id=",".join(ids[start:start + 50])).execute()
                for item in resp.get("items") or []:
                    sn = item["snippet"]
                    details[item["id"]] = {"description_start": sn.get("description", "")[:300],
                                           "tags": (sn.get("tags") or [])[:15]}
        except Exception as exc:
            gaps.append(f"descriptions and tags could not be read: {str(exc)[:160]}")
    else:
        gaps.append("no competitor videos from the last 30 days (add competitors on the dashboard)")
    rows = [{
        "title": v["title"], "channel": v["competitor_name"], "views": v["views"], "age": v["age"],
        "views_vs_their_usual": round(float(v["ratio"] or 0), 2), "short": bool(v["short"]),
        **details.get(v["video_id"], {}),
    } for v in videos]
    from .seo_expert import latest_uploads

    try:
        ours = [{"title": v["title"], "views_per_day": v["views_per_day"]} for v in latest_uploads(channel, 25)]
    except Exception as exc:
        ours = []
        gaps.append(f"our own uploads could not be read: {str(exc)[:120]}")
    return {"channel": {"name": channel.name, "genre": channel.genre,
                        "fact_channel": bool(getattr(channel, "verified_facts", False))},
            "competitor_videos": rows, "our_recent_videos": ours, "data_gaps": gaps}


def analyse(channel, data: dict | None = None) -> dict:
    from .competitors import too_similar
    from .seo_expert import RULES, strong_json

    data = data or gather(channel)
    if not data["competitor_videos"]:
        result = {"our_hooks": [], "data_gaps": data["data_gaps"]}
        save(channel.id, result)
        return result
    prompt = (
        "You are a YouTube strategist studying competitors' best recent videos for our channel.\n" + RULES +
        "views_vs_their_usual is views per day divided by that channel's usual: above 1 means it beat "
        "their normal video. Explain hook patterns and WHY they work, title formulas, the thumbnail text "
        "styles their titles suggest (say when you are inferring), gaps nobody here covers, and what "
        "underperforms. Then write 8 ORIGINAL hooks for OUR channel: a title (under 70 characters) that "
        "shares no wording with any competitor title, a first spoken line that is true, and the real "
        "subject (a Wikipedia article name for a fact channel). Name the person or thing in the title "
        "and the subject; no anonymous 'this star' teasers. Never copy a title, line or thumbnail.\n"
        f"Return ONLY JSON: {SCHEMA}\n\nDATA:\n{json.dumps(data, ensure_ascii=False)[:40000]}"
    )
    result = strong_json(prompt)
    theirs = [v["title"] for v in data["competitor_videos"]]
    kept, dropped = [], []
    for hook in result.get("our_hooks") or []:
        title = " ".join(str(hook.get("title") or "").split())
        if not title or len(title) >= 70:
            dropped.append(f"'{title[:80]}': empty or 70+ characters")
        elif any(too_similar(title, t) for t in theirs):
            dropped.append(f"'{title}': too close to a competitor's title")
        else:
            kept.append({**hook, "title": title})
    from .seo_expert import check_hooks

    kept, untrue = check_hooks(channel, kept)
    result["our_hooks"] = kept[:8]
    result["dropped"] = dropped + untrue
    result["data_gaps"] = list(dict.fromkeys(list(result.get("data_gaps") or []) + data["data_gaps"]))
    result["videos_studied"] = len(data["competitor_videos"])
    save(channel.id, result)
    return result


def _conn():
    from .db import connect

    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS competitor_hooks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, created_at TEXT NOT NULL, result_json TEXT NOT NULL)""")
    return conn


def save(channel_id: str, result: dict) -> None:
    conn = _conn()
    try:
        conn.execute("INSERT INTO competitor_hooks (channel, created_at, result_json) VALUES (?, ?, ?)",
                     (channel_id, datetime.now(timezone.utc).isoformat(), json.dumps(result, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def latest(channel_id: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT created_at, result_json FROM competitor_hooks WHERE channel = ? ORDER BY id DESC LIMIT 1",
                           (channel_id,)).fetchone()
    finally:
        conn.close()
    return None if not row else {"created_at": row[0], **json.loads(row[1])}
