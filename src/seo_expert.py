"""SEO Expert: a channel audit and per-video optimisation on the channel's real data.

Data (nothing is guessed; what could not be read is listed in `data_gaps`):
  - the latest uploads (YouTube Data API: title, tags, description, views, length)
  - YouTube Analytics, when the channel connected it: per-video views, minutes
    watched, average view duration and % watched, retention curves (where
    viewers drop), the search terms viewers used, traffic sources; impressions
    and click-through rate are tried and the refusal is reported
  - YouTube search suggestions (suggestqueries.google.com, client=firefox,
    ds=yt) as free keyword demand: they show what people type, not volume
  - competitors' best recent videos, when the bot tracks competitors

Applying: only the ticked parts are changed on YouTube; source and credit lines
are always kept; stock filler sentences are stripped. Every applied change is
recorded with the video's views, and 7 days later views per day after vs
before is measured (better / worse / same).
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .config import settings

TITLE_MAX = 70
TAGS_MAX_CHARS = 480
MEASURE_AFTER_DAYS = 7
SUGGEST_URL = "https://suggestqueries.google.com/complete/search"


# ------------------------------------------------------------------ data --

def _youtube(channel):
    from .youtube_upload import _youtube as build_client

    return build_client(channel.client_secret_path, channel.token_path)


def parse_duration(value: str) -> int:
    match = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return 0
    d, h, m, s = (int(x or 0) for x in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


def _age_days(published: str) -> float:
    try:
        when = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
    except ValueError:
        return 1.0
    return max(1.0, (datetime.now(timezone.utc) - when).total_seconds() / 86400)


def latest_uploads(channel, limit: int = 50, youtube=None) -> list[dict]:
    """The channel's latest uploads with their public data and views per day."""
    youtube = youtube or _youtube(channel)
    items = youtube.channels().list(part="contentDetails", mine=True).execute().get("items") or []
    if not items:
        raise RuntimeError("this login has no YouTube channel")
    playlist = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids: list[str] = []
    page = None
    while len(ids) < limit:
        resp = youtube.playlistItems().list(part="contentDetails", playlistId=playlist,
                                            maxResults=min(50, limit - len(ids)), pageToken=page).execute()
        ids += [it["contentDetails"]["videoId"] for it in resp.get("items") or []]
        page = resp.get("nextPageToken")
        if not page:
            break
    videos: list[dict] = []
    for start in range(0, len(ids), 50):
        resp = youtube.videos().list(part="snippet,statistics,contentDetails,status",
                                     id=",".join(ids[start:start + 50])).execute()
        for it in resp.get("items") or []:
            sn, st = it["snippet"], it.get("statistics") or {}
            seconds = parse_duration(it.get("contentDetails", {}).get("duration"))
            published = sn.get("publishedAt") or ""
            views = int(st.get("viewCount") or 0)
            videos.append({
                "id": it["id"], "title": sn.get("title", ""), "description": sn.get("description", ""),
                "tags": sn.get("tags") or [], "category_id": sn.get("categoryId"),
                "published_at": published, "views": views, "likes": int(st.get("likeCount") or 0),
                "comments": int(st.get("commentCount") or 0), "seconds": seconds,
                "short": 0 < seconds <= 180, "privacy": (it.get("status") or {}).get("privacyStatus"),
                "views_per_day": round(views / _age_days(published), 2),
                "age_days": round(_age_days(published), 1),
            })
    return videos


def search_suggestions(query: str, timeout: float = 10) -> list[str]:
    """What people type on YouTube after `query` (demand, not volume)."""
    url = SUGGEST_URL + "?" + urllib.parse.urlencode({"client": "firefox", "ds": "yt", "q": query})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    data = json.loads(raw)
    return [str(s) for s in (data[1] if len(data) > 1 else [])][:10]


def keyword_demand(seeds: list[str], limit: int = 8) -> dict[str, list[str]]:
    demand: dict[str, list[str]] = {}
    for seed in [s for s in dict.fromkeys(" ".join(x.split()).lower() for x in seeds) if s][:limit]:
        try:
            demand[seed] = search_suggestions(seed)
        except Exception as exc:
            demand[seed] = [f"(suggestions unavailable: {str(exc)[:60]})"]
    return demand


def analytics_data(channel, video_ids: list[str], days: int = 90) -> tuple[dict, list[str]]:
    """Per-video and channel analytics; (data, gaps). Each block that fails is a gap, not a guess."""
    from . import youtube_analytics as ya

    gaps: list[str] = []
    if not ya.is_connected(channel):
        return {}, ["YouTube Analytics is not connected for this channel: no watch time, retention, "
                    "search terms or traffic sources (connect it on the dashboard)."]
    try:
        from googleapiclient.discovery import build

        service = build("youtubeAnalytics", "v2", credentials=ya._credentials(channel), cache_discovery=False)
    except Exception as exc:
        return {}, [f"YouTube Analytics could not be opened: {exc}"]
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    s, e = start.isoformat(), end.isoformat()
    out: dict = {"period": f"{s} to {e}"}

    disabled: list[str] = []

    def q(name, **kw):
        if disabled:
            return None
        try:
            return ya._query(service, s, e, **kw)
        except Exception as exc:
            message = _api_message(exc)
            if "has not been used" in message or "is disabled" in message:
                disabled.append(message)
                gaps.append("YouTube Analytics API is switched off in this channel's Google Cloud project, so "
                            "there is no watch time, retention, search-term or traffic data. Enable it: "
                            + (re.search(r"https://\S+", message).group(0).rstrip(".") if "https://" in message
                               else "console.cloud.google.com > APIs > YouTube Analytics API"))
            else:
                gaps.append(f"{name}: the Analytics API refused ({message[:160]})")
            return None

    rows = q("per-video metrics", metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage",
             dimensions="video", sort="-views", maxResults=200)
    if rows is not None:
        out["per_video"] = {str(r["video"]): {k: r[k] for k in r if k != "video"} for r in rows}
    out["search_terms"] = q("search terms", metrics="views", dimensions="insightTrafficSourceDetail",
                            filters="insightTrafficSourceType==YT_SEARCH", sort="-views", maxResults=25)
    out["traffic_sources"] = q("traffic sources", metrics="views,estimatedMinutesWatched",
                               dimensions="insightTrafficSourceType", sort="-views")
    impressions = q("impressions and click-through rate", metrics="impressions,impressionClickThroughRate")
    if impressions is not None:
        out["impressions"] = impressions
    retention: dict[str, list] = {}
    for vid in video_ids[:6]:
        curve = q(f"retention curve of {vid}", metrics="audienceWatchRatio,relativeRetentionPerformance",
                  dimensions="elapsedVideoTimeRatio", filters=f"video=={vid}")
        if curve:
            retention[vid] = curve
    out["retention"] = {vid: summarise_retention(curve) for vid, curve in retention.items()}
    return out, gaps


def _api_message(exc: Exception) -> str:
    """The readable message inside a Google API error."""
    content = getattr(exc, "content", None)
    if content:
        try:
            return str(json.loads(content.decode("utf-8"))["error"]["message"])
        except Exception:
            pass
    return str(exc)


def summarise_retention(curve: list[dict]) -> dict:
    """Where viewers leave: the steepest drops in the audience curve."""
    points = [(float(r["elapsedVideoTimeRatio"]), float(r["audienceWatchRatio"])) for r in curve]
    points.sort()
    drops = sorted(((b[1] - a[1], a[0], b[0]) for a, b in zip(points, points[1:])), key=lambda d: d[0])[:3]
    at = lambda ratio: next((w for t, w in points if t >= ratio), points[-1][1] if points else 0)  # noqa: E731
    return {
        "kept_at_10pct": round(at(0.10), 3), "kept_at_50pct": round(at(0.50), 3),
        "kept_at_90pct": round(at(0.90), 3),
        "steepest_drops": [{"from": f"{a:.0%}", "to": f"{b:.0%}", "lost": round(-d, 3)} for d, a, b in drops if d < 0],
    }


def competitor_data(channel_id: str, limit: int = 15) -> list[dict]:
    try:
        from .competitors import overview

        return [{"title": v["title"], "channel": v["competitor_name"], "views": v["views"],
                 "vs_their_usual": round(float(v["ratio"] or 0), 2), "age": v["age"], "short": bool(v["short"])}
                for v in overview(channel_id, limit=limit)["videos"]]
    except Exception:
        return []


# --------------------------------------------------------------------- AI --

def strong_json(prompt: str) -> dict:
    """The stronger model available: SEO_MODEL (Gemini Pro first), SEO_OPENAI_MODEL,
    then the bot's usual chain of free models."""
    import os

    from .genre_topics import _gemini, _openai_json, _script_json

    errors: list[str] = []
    # gemini-2.5-pro and -flash are closed to new users (404 since Dec 2026):
    # every SEO call fell through to the small models.
    models = [m.strip() for m in os.getenv("SEO_MODEL", "gemini-3-flash-preview,gemini-flash-latest").split(",")
              if m.strip()]
    for key in [k for k in (settings.gemini_api_key, settings.gemini_api_key_2) if k]:
        for model in models:
            try:
                return _gemini(prompt, model=model, key=key)
            except Exception as exc:
                errors.append(f"{model}: {str(exc)[:80]}")
    if settings.openai_api_key:
        try:
            return _openai_json(prompt, model=os.getenv("SEO_OPENAI_MODEL", "gpt-4.1"))
        except Exception as exc:
            errors.append(f"openai: {str(exc)[:80]}")
    print(f"[seo] stronger models unavailable ({'; '.join(errors)[:200]}); using the usual chain")
    return _script_json(prompt)


RULES = (
    "RULES: Use ONLY the DATA below. Name videos by their exact title, never by id. When a number you "
    "would need is missing from the DATA, say it is missing (put it in data_gaps) instead of guessing. "
    "Keyword demand comes from YouTube search suggestions: it shows what people type, NOT search volume; "
    "never invent volumes. Hooks and topics must be truthful for a fact channel: no conspiracy framing, "
    "no invented facts or numbers, and anything uncertain is phrased as a question. Never copy a "
    "competitor's title or wording.\n"
)


def relevant_passages(text: str, claim: str, budget: int = 6000) -> str:
    """The article's opening plus the paragraphs that share the most words with the claim."""
    from .video_qa import content_words

    paragraphs = [p.strip() for p in str(text).split("\n") if len(p.strip()) > 40]
    if not paragraphs:
        return str(text)[:budget]
    wanted = content_words(claim)
    scored = sorted(range(1, len(paragraphs)), key=lambda i: -len(wanted & content_words(paragraphs[i])))
    chosen = [0] + [i for i in scored if wanted & content_words(paragraphs[i])]
    out, used = [], 0
    for i in sorted(dict.fromkeys(chosen), key=lambda i: (i != 0, chosen.index(i))):
        if used + len(paragraphs[i]) > budget:
            continue
        out.append(paragraphs[i])
        used += len(paragraphs[i])
    return "\n".join(out)


def check_hooks(channel, items: list[dict]) -> tuple[list[dict], list[str]]:
    """On a fact channel, keep only hooks/topics whose title and hook the subject's
    Wikipedia article supports. Returns (kept, why each other one was dropped).

    Models repeat popular myths in hooks ("Hedy Lamarr invented Wi-Fi"); the
    article is the judge, as it is for the scripts themselves.
    """
    if not items or not getattr(channel, "verified_facts", False):
        return items, []
    from .verified_facts import search_article

    sources: dict[int, str] = {}
    dropped: list[str] = []
    for index, item in enumerate(items):
        subject = str(item.get("subject") or item.get("title") or "")
        try:
            article = search_article(subject, long_form=True)
            sources[index] = f"{article.title}: {relevant_passages(article.text, f'{item.get('title')} {item.get('hook')}')}"
        except Exception as exc:
            dropped.append(f"'{item.get('title')}': no Wikipedia article found to check it ({str(exc)[:80]})")
    if not sources:
        return [], dropped
    listing = "\n\n".join(f"#{i}\nTITLE: {items[i].get('title')}\nHOOK: {items[i].get('hook')}\nSOURCE: {text}"
                          for i, text in sources.items())
    raw = strong_json(
        "You are a fact checker. For each numbered item, find the CONCRETE factual claims in its TITLE "
        "and HOOK (a name, number, date, place, event, achievement, invention, cause). The item is "
        "supported when every such claim is stated by or clearly follows from its SOURCE. Opinion, "
        "teaser wording ('surprising', 'few know') and questions are fine and are not claims. A famous "
        "myth the source does not state (e.g. 'invented Wi-Fi') is NOT supported.\n"
        'Return ONLY JSON: {"items": [{"n": number, "supported": true|false, "problem": str}]}\n\n' + listing)
    verdicts = {int(v.get("n")): v for v in raw.get("items") or [] if str(v.get("n", "")).lstrip("-").isdigit()}
    kept = []
    for index in sources:
        verdict = verdicts.get(index)
        if verdict and verdict.get("supported") is True:
            kept.append(items[index])
        else:
            problem = (verdict or {}).get("problem") or "the fact check gave no verdict"
            dropped.append(f"'{items[index].get('title')}': {problem}")
    return kept, dropped


def _compact_uploads(videos: list[dict], per_video: dict) -> list[dict]:
    rows = []
    for v in videos:
        a = per_video.get(v["id"]) or {}
        rows.append({
            "title": v["title"], "short": v["short"], "age_days": v["age_days"], "views": v["views"],
            "views_per_day": v["views_per_day"], "seconds": v["seconds"], "tags": v["tags"][:12],
            "description_start": v["description"][:160],
            **({"avg_view_seconds": a.get("averageViewDuration"), "avg_pct_watched": a.get("averageViewPercentage"),
                "minutes_watched": a.get("estimatedMinutesWatched")} if a else {}),
        })
    return rows


def gather(channel, limit: int = 40) -> dict:
    gaps: list[str] = []
    try:
        videos = latest_uploads(channel, limit)
    except Exception as exc:
        videos = []
        gaps.append(f"uploads could not be read: {str(exc)[:200]}")
    weakest = sorted(videos, key=lambda v: v["views_per_day"])[:3]
    strongest = sorted(videos, key=lambda v: -v["views_per_day"])[:3]
    analytics, more = analytics_data(channel, [v["id"] for v in strongest + weakest])
    gaps += more
    titles = {v["id"]: v["title"] for v in videos}
    analytics["retention"] = {titles.get(k, k): r for k, r in (analytics.get("retention") or {}).items()}
    seeds = list(getattr(channel, "keywords", ()) or ())[:4] + [v["title"].split("|")[0] for v in strongest]
    seeds += [str(r.get("insightTrafficSourceDetail")) for r in (analytics.get("search_terms") or [])[:3]]
    competitors = competitor_data(channel.id)
    if not competitors:
        gaps.append("no competitor data (the bot tracks no competitors for this channel, or none posted lately)")
    return {
        "channel": {"name": channel.name, "genre": channel.genre, "language": getattr(channel, "language", "en"),
                    "fact_channel": bool(getattr(channel, "verified_facts", False))},
        "uploads": _compact_uploads(videos, analytics.get("per_video") or {}),
        "analytics": {k: v for k, v in analytics.items() if k != "per_video"},
        "keyword_demand": keyword_demand([s for s in seeds if s and s != "None"]),
        "competitors": competitors, "data_gaps": gaps,
        "_videos": videos,
    }


AUDIT_SCHEMA = (
    '{"score": 0-100, "summary": str, "strengths": [{"point": str, "evidence": str}], '
    '"problems": [{"problem": str, "evidence": str, "fix": str}], '
    '"keywords": [{"keyword": str, "intent": "learn|watch story|compare|news|other", "evidence": str}], '
    '"title_formulas": [{"formula": str, "example": str, "why": str}], '
    '"next_topics": [{"title": str, "hook": str, "why": str}], "data_gaps": [str]}'
)


def run_audit(channel, data: dict | None = None) -> dict:
    data = data or gather(channel)
    public = {k: v for k, v in data.items() if not k.startswith("_")}
    prompt = (
        "You are a senior YouTube SEO and growth strategist. Audit this channel.\n" + RULES +
        "Every strength and problem must cite evidence from the DATA (a title, a number). Give 5-8 "
        "keywords with the viewer's intent, 3-5 title formulas, and 6 next topics, each with a first-line "
        "hook (one spoken sentence) that fits this channel. Use only facts in the data for a fact channel.\n"
        f"Return ONLY JSON: {AUDIT_SCHEMA}\n\nDATA:\n{json.dumps(public, ensure_ascii=False)[:60000]}"
    )
    result = strong_json(prompt)
    topics, untrue = check_hooks(channel, list(result.get("next_topics") or []))
    result["next_topics"] = topics
    result["dropped_topics"] = untrue
    result["data_gaps"] = list(dict.fromkeys(list(result.get("data_gaps") or []) + data["data_gaps"]))
    try:
        result["score"] = max(0, min(100, int(result.get("score") or 0)))
    except (TypeError, ValueError):
        result["score"] = 0
    save_audit(channel.id, public, result)
    return result


# -------------------------------------------------------- per-video work --

_PROTECTED = re.compile(r"^\s*(source:|credits?:|- stock footage|- .+\((cc|pexels|pixabay|nasa|wikimedia)|ماخذ)", re.I)


def protected_lines(description: str) -> list[str]:
    """Source and credit lines (and the whole Credits block), which are always kept."""
    keep, in_credits = [], False
    for line in str(description or "").splitlines():
        if re.match(r"^\s*credits?:\s*$", line, re.I):
            in_credits = True
            keep.append(line)
            continue
        if in_credits and line.strip().startswith(("-", "▶")):
            keep.append(line)
            continue
        in_credits = False
        if re.match(r"^\s*watch next:?\s*$", line, re.I):
            in_credits = True  # the "Watch next" links to the channel's own videos are kept too
            keep.append(line)
            continue
        if in_credits and line.strip().startswith(("▶", "-")):
            keep.append(line)
            continue
        if _PROTECTED.match(line) or "wikipedia.org" in line:
            keep.append(line)
    return keep


def strip_filler(text: str) -> str:
    from .video_qa import is_filler, sentences

    out = []
    for paragraph in str(text or "").split("\n"):
        kept = [s for s in sentences(paragraph) if not is_filler(s)]
        if paragraph.strip() and not kept and sentences(paragraph):
            continue
        out.append(" ".join(kept) if sentences(paragraph) else paragraph)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def pack_tags(tags: list[str], limit: int = TAGS_MAX_CHARS) -> list[str]:
    from .youtube_upload import check_snippet_limits

    out: list[str] = []
    for tag in tags:
        tag = " ".join(str(tag).replace("<", "").replace(">", "").replace("#", "").split())[:60]
        if not tag or tag.lower() in {t.lower() for t in out}:
            continue
        if check_snippet_limits(tags=out + [tag]) or sum(len(t) + 3 for t in out + [tag]) > limit:
            break
        out.append(tag)
    return out[:15]


def finish_description(body: str, original: str, hashtags: list[str]) -> str:
    """The new body, filler removed, then the original source/credit lines and hashtags."""
    from .youtube_upload import youtube_description

    body = strip_filler(body)
    kept = [line for line in protected_lines(original) if line.strip() not in body]
    # Each kept block (Credits, Watch next, Source) keeps its blank line before it.
    blocks: list[str] = []
    for line in kept:
        starts_block = bool(re.match(r"^\s*(credits?:|watch next:?|source:|ماخذ)", line, re.I))
        if starts_block or not blocks:
            blocks.append(line)
        else:
            blocks[-1] += "\n" + line
    tags_line = " ".join(hashtags)
    text = "\n\n".join(part for part in (body.strip(), *[b.strip() for b in blocks], tags_line) if part)
    return youtube_description(text)


def _hashtag(word: str) -> str:
    return "#" + re.sub(r"[^\w]", "", str(word).replace("#", ""))


def optimise_video(channel, video_id: str) -> dict:
    videos = latest_uploads(channel, 50)
    video = next((v for v in videos if v["id"] == video_id), None)
    if video is None:
        raise LookupError("this video is not among the channel's latest 50 uploads")
    analytics, gaps = analytics_data(channel, [video_id])
    per = (analytics.get("per_video") or {}).get(video_id)
    terms = None
    try:
        from . import youtube_analytics as ya

        if ya.is_connected(channel):
            from googleapiclient.discovery import build

            service = build("youtubeAnalytics", "v2", credentials=ya._credentials(channel), cache_discovery=False)
            end = date.today() - timedelta(days=1)
            terms = ya._query(service, (end - timedelta(days=89)).isoformat(), end.isoformat(), metrics="views",
                              dimensions="insightTrafficSourceDetail",
                              filters=f"video=={video_id};insightTrafficSourceType==YT_SEARCH",
                              sort="-views", maxResults=15)
    except Exception as exc:
        gaps.append(f"this video's search terms: refused ({str(exc)[:120]})")
    seeds = [video["title"].split("|")[0]] + video["tags"][:3]
    data = {
        "video": {k: video[k] for k in ("title", "description", "tags", "views", "views_per_day", "age_days",
                                        "seconds", "short")},
        "analytics": per, "search_terms_for_this_video": terms,
        "retention": (analytics.get("retention") or {}).get(video_id),
        "keyword_demand": keyword_demand(seeds, limit=4),
        "channel": {"name": channel.name, "genre": channel.genre,
                    "fact_channel": bool(getattr(channel, "verified_facts", False))},
        "data_gaps": gaps,
    }
    prompt = (
        "You are a senior YouTube SEO editor. Improve this ONE video's metadata.\n" + RULES +
        "The primary keyword is 1-4 words people actually type: take it from the search terms or the "
        "keyword demand data, never the current title. "
        f"Give exactly 3 different titles, each under {TITLE_MAX} characters, truthful to the video. Pick "
        "the primary keyword from the demand/search-term data. Write a description body (no hashtags, no "
        "source or credit lines: those are added after) whose first 150 characters contain the primary "
        "keyword, 2-4 short paragraphs, no filler. Give 10-15 tags and 3 hashtags.\n"
        'Return ONLY JSON: {"primary_keyword": str, "titles": [str, str, str], "description": str, '
        '"tags": [str], "hashtags": [str], "reasoning": str, "data_gaps": [str]}\n\n'
        f"DATA:\n{json.dumps(data, ensure_ascii=False)[:30000]}"
    )
    raw = strong_json(prompt)
    return validate_suggestion(raw, video, gaps)


def validate_suggestion(raw: dict, video: dict, gaps: list[str]) -> dict:
    """Make the model's answer fit the rules; problems are listed, not hidden."""
    notes: list[str] = []
    keyword = " ".join(str(raw.get("primary_keyword") or "").split())
    if len(keyword.split()) > 5 or keyword.lower() in video["title"].lower() and len(keyword.split()) > 4:
        notes.append(f"the model's keyword '{keyword[:60]}' was a whole phrase; the first tag is used instead")
        keyword = str((raw.get("tags") or [""])[0])
    titles = []
    for title in raw.get("titles") or []:
        title = " ".join(str(title).replace("<", "").replace(">", "").split())
        if title and len(title) < TITLE_MAX and title not in titles:
            titles.append(title)
        elif title:
            notes.append(f"dropped a title over {TITLE_MAX - 1} characters: {title[:80]}")
    body = strip_filler(str(raw.get("description") or ""))
    if keyword and keyword.lower() not in body[:150].lower():
        notes.append("the keyword was not in the first 150 characters; the opening sentence was added")
        body = f"{keyword[:1].upper()}{keyword[1:]}: {body}"
    hashtags = [_hashtag(h) for h in (raw.get("hashtags") or []) if _hashtag(h) != "#"][:3]
    tags = pack_tags(list(raw.get("tags") or []))
    if len(tags) < 10:
        notes.append(f"only {len(tags)} tags fit the rules")
    return {
        "video_id": video["id"], "current": {k: video[k] for k in ("title", "description", "tags")},
        "primary_keyword": keyword, "titles": titles[:3], "body": body,
        "description": finish_description(body, video["description"], hashtags),
        "tags": tags, "hashtags": hashtags, "reasoning": str(raw.get("reasoning") or ""),
        "data_gaps": list(dict.fromkeys(list(raw.get("data_gaps") or []) + gaps)), "notes": notes,
        "views": video["views"], "views_per_day": video["views_per_day"], "published_at": video.get("published_at"),
    }


def apply(channel, suggestion: dict, *, title: str | None, description: bool, tags: bool,
          hashtags: bool, source: str = "seo") -> dict:
    """Change only the ticked parts on YouTube and record the change for measuring."""
    from .youtube_upload import update_snippet

    current = suggestion["current"]
    new_title = title if title else None
    new_description = None
    if description:
        new_description = suggestion["description"] if hashtags else finish_description(
            suggestion["body"], current["description"], [])
    elif hashtags:
        base = strip_filler(re.sub(r"(?m)^(#\w+\s*)+$", "", current["description"]).strip())
        new_description = finish_description(base, current["description"], suggestion["hashtags"])
    new_tags = suggestion["tags"] if tags else None
    if not any(x is not None for x in (new_title, new_description, new_tags)):
        raise ValueError("nothing was ticked")
    update_snippet(channel, suggestion["video_id"], new_title, new_description, new_tags)
    parts = [p for p, on in (("title", new_title), ("description", description), ("tags", tags),
                             ("hashtags", hashtags)) if on]
    record_change(channel.id, suggestion["video_id"], parts, current,
                  {"title": new_title, "description": new_description, "tags": new_tags},
                  suggestion.get("views") or 0, suggestion.get("published_at") or "", source)
    return {"applied": parts}


# --------------------------------------------------------------- storage --

def _conn():
    from .db import connect

    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS seo_audits (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, created_at TEXT NOT NULL,
        data_json TEXT, result_json TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS seo_suggestions (
        channel TEXT NOT NULL, video_id TEXT NOT NULL, created_at TEXT NOT NULL, suggestion_json TEXT NOT NULL,
        PRIMARY KEY (channel, video_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS seo_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, video_id TEXT NOT NULL,
        applied_at TEXT NOT NULL, parts TEXT NOT NULL, before_json TEXT, after_json TEXT,
        views_before INTEGER, published_at TEXT, source TEXT,
        measured_at TEXT, views_after INTEGER, per_day_before REAL, per_day_after REAL, outcome TEXT)""")
    return conn


def save_audit(channel_id: str, data: dict, result: dict) -> None:
    conn = _conn()
    try:
        conn.execute("INSERT INTO seo_audits (channel, created_at, data_json, result_json) VALUES (?, ?, ?, ?)",
                     (channel_id, datetime.now(timezone.utc).isoformat(), json.dumps(data, ensure_ascii=False),
                      json.dumps(result, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def latest_audit(channel_id: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT created_at, result_json FROM seo_audits WHERE channel = ? ORDER BY id DESC LIMIT 1",
                           (channel_id,)).fetchone()
    finally:
        conn.close()
    return None if not row else {"created_at": row[0], **json.loads(row[1])}


def save_suggestion(channel_id: str, suggestion: dict) -> None:
    conn = _conn()
    try:
        conn.execute("INSERT OR REPLACE INTO seo_suggestions VALUES (?, ?, ?, ?)",
                     (channel_id, suggestion["video_id"], datetime.now(timezone.utc).isoformat(),
                      json.dumps(suggestion, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def get_suggestion(channel_id: str, video_id: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT created_at, suggestion_json FROM seo_suggestions WHERE channel = ? AND video_id = ?",
                           (channel_id, video_id)).fetchone()
    finally:
        conn.close()
    return None if not row else {"created_at": row[0], **json.loads(row[1])}


def record_change(channel_id: str, video_id: str, parts: list[str], before: dict, after: dict,
                  views_before: int, published_at: str, source: str) -> None:
    age = _age_days(published_at) if published_at else 1.0
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO seo_changes (channel, video_id, applied_at, parts, before_json, after_json, views_before,
               published_at, source, per_day_before) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (channel_id, video_id, datetime.now(timezone.utc).isoformat(), ",".join(parts),
             json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), int(views_before),
             published_at, source, round(int(views_before) / age, 3)))
        conn.commit()
    finally:
        conn.close()


def outcome(per_day_before: float, per_day_after: float) -> str:
    if per_day_after > per_day_before * 1.10 + 0.05:
        return "better"
    if per_day_after < per_day_before * 0.90 - 0.05:
        return "worse"
    return "same"


def measure_due(channel, youtube=None) -> list[str]:
    """Measure every change on this channel applied at least 7 days ago and not yet measured."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=MEASURE_AFTER_DAYS)).isoformat()
    conn = _conn()
    try:
        rows = conn.execute("""SELECT id, video_id, applied_at, views_before, per_day_before FROM seo_changes
                               WHERE channel = ? AND measured_at IS NULL AND applied_at <= ?""",
                            (channel.id, cutoff)).fetchall()
    finally:
        conn.close()
    if not rows:
        return []
    youtube = youtube or _youtube(channel)
    ids = sorted({r[1] for r in rows})
    views: dict[str, int] = {}
    for start in range(0, len(ids), 50):
        resp = youtube.videos().list(part="statistics", id=",".join(ids[start:start + 50])).execute()
        views.update({it["id"]: int((it.get("statistics") or {}).get("viewCount") or 0) for it in resp.get("items") or []})
    messages = []
    conn = _conn()
    try:
        for change_id, vid, applied_at, before, per_before in rows:
            if vid not in views:
                continue
            days = max(1.0, (datetime.now(timezone.utc) - datetime.fromisoformat(applied_at)).total_seconds() / 86400)
            per_after = (views[vid] - int(before or 0)) / days
            result = outcome(float(per_before or 0), per_after)
            conn.execute("""UPDATE seo_changes SET measured_at = ?, views_after = ?, per_day_after = ?, outcome = ?
                            WHERE id = ?""", (datetime.now(timezone.utc).isoformat(), views[vid],
                                              round(per_after, 3), result, change_id))
            messages.append(f"{vid}: {per_before:.1f}/day before, {per_after:.1f}/day after -> {result}")
        conn.commit()
    finally:
        conn.close()
    return messages


def changes(channel_id: str, limit: int = 50) -> list[dict]:
    conn = _conn()
    conn.row_factory = __import__("sqlite3").Row
    try:
        rows = conn.execute("SELECT * FROM seo_changes WHERE channel = ? ORDER BY id DESC LIMIT ?",
                            (channel_id, limit)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        row = dict(r)
        before = json.loads(row.get("before_json") or "{}")
        after = json.loads(row.get("after_json") or "{}")
        row["title_before"] = before.get("title")
        row["title_after"] = after.get("title") or before.get("title")
        out.append(row)
    return out


def last_change_at(channel_id: str, video_id: str) -> str | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT MAX(applied_at) FROM seo_changes WHERE channel = ? AND video_id = ?",
                           (channel_id, video_id)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None
