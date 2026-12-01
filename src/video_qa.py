"""Video QA gate: every rendered video is checked here before it may be published.

The checks are real measurements of the finished files, not a checklist:

  script     stock filler sentences, sentences reused across videos, the same
             sentence in two scenes, near-duplicate scenes, an ending that trails off
  facts      (fact channels) a traceable source, every dated / named line found in
             it, no future years told as history, no impossible dates
  storyboard each scene's start, narration and the footage actually on screen;
             footage whose description shares no word with its narration
  render     ffprobe / ffmpeg: streams, silence, orientation, aspect, resolution,
             codecs, length against the narration, Shorts length
  subtitles  the subtitle text matches the final narration
  metadata   filler / repeated sentences, hashtags, chapters, credits, source link

Every issue has a severity (critical / review / major / minor), the scene and
time it concerns, the evidence and the fix. The verdict:

  blocked  any critical, or 4+ majors: never published anywhere, never approvable
  review   any review item: held until a person approves or rejects it
  pass     everything else

The report is written to <run>/qa_report.json and to the qa_reports table.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

QA_VERSION = 1
SEVERITY_ORDER = {"critical": 0, "review": 1, "major": 2, "minor": 3}
MAJORS_TO_BLOCK = 4
SUBTITLE_MIN_RATIO = 0.85
MAX_HASHTAGS = 15
MIN_CHAPTER_GAP = 10.0
SHORT_MAX_SECONDS = 180.0
UNSUPPORTED_CRITICAL_SHARE = 0.30
UNRELATED_CRITICAL_SHARE = 0.50
DESCRIPTION_LIMIT = 5000

# Sentences the bot itself used to pad scripts with (genre_topics.py before the
# QA gate), and the stock phrasing of the same kind. A sentence matching one of
# these says nothing about the subject.
FILLER_PATTERNS = [
    r"this scene also reinforces the central idea of",
    r"keep the central subject, .{1,120}, in mind as the explanation continues",
    r"look closely at the details, think about what they teach us",
    r"this detail matters because it changes how the evidence, timeline,? and witness accounts fit together",
    r"the atmosphere grows more unsettling as small details gain meaning",
    r"this moment reveals more about the characters, their feelings, and the choices",
    r"the lesson becomes practical when we connect it to one clear action",
    r"this part matters because it shows how the situation developed, who it affects",
    r"this moment adds useful context, explains why the detail matters",
    r"^as .{3,120} continues, this next moment builds on",
    r"we look at what changes, why it matters, and how it connects with the main idea",
    r"^today we explore .{3,120}, beginning with the most important idea",
    r"^let us begin our complete look at",
    r"^that completes our journey through",
    r"part \d+ follows the investigation through",
    r"a verified detail reshapes the timeline and helps separate physical evidence from rumou?r",
    r"with a fresh, easy-to-follow detail for the viewer",
]
_FILLER_RE = [re.compile(pattern, re.I) for pattern in FILLER_PATTERNS]

_STOP = set("""
a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each even ever every few for from
further had has have having he her here hers him his how i if in into is it its itself just like
made make many may me more most much must my no nor not now of off on once only or other our out
over own part same she should so some such than that the their them then there these they this those
through to too under until up upon very was we were what when where which while who whom why will
with would you your yours one two three first last new still yet into onto across around today
video scene story clip footage shot view close up closeup slow motion background stock 4k hd
""".split())

_MONTHS = {
    "jan": 31, "january": 31, "feb": 29, "february": 29, "mar": 31, "march": 31, "apr": 30,
    "april": 30, "may": 31, "jun": 30, "june": 30, "jul": 31, "july": 31, "aug": 31,
    "august": 31, "sep": 30, "sept": 30, "september": 30, "oct": 31, "october": 31,
    "nov": 30, "november": 30, "dec": 31, "december": 31,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_PAST_TENSE = re.compile(
    r"\b(was|were|did|had|died|born|happened|began|ended|founded|discovered|invented|"
    r"launched|built|fought|won|lost|ruled|became|signed|landed|sank|killed|crowned|"
    r"conquered|ago|in the year)\b", re.I)
_HISTORY_GENRES = ("history", "historic", "celebrity", "biograph", "crime", "paleontolog",
                   "prehistor", "war", "ancient", "documentar")


# ---------------------------------------------------------------- helpers --

def _issue(check: str, severity: str, message: str, fix: str, *, scene: int | None = None,
           time: float | None = None, evidence: str = "") -> dict:
    return {
        "check": check, "severity": severity, "message": message, "fix": fix,
        "scene": scene, "time": None if time is None else round(float(time), 2),
        "time_text": _clock(time) if time is not None else "", "evidence": evidence[:400],
    }


def _clock(seconds: float | None) -> str:
    seconds = max(0, int(seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def sentences(text: str) -> list[str]:
    text = " ".join(str(text or "").split())
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())


def is_filler(sentence: str) -> bool:
    plain = " ".join(str(sentence or "").split())
    return any(pattern.search(plain) for pattern in _FILLER_RE)


def _stem(word: str) -> str:
    for suffix in ("ies", "ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def content_words(text: str) -> set[str]:
    # Tokens with digits in them are ids ("jsc2025m000255"), not words.
    tokens = re.findall(r"[a-z0-9']+", str(text or "").lower())
    words = [token.strip("'") for token in tokens if token.strip("'").isalpha()]
    return {_stem(word) for word in words if len(word) > 2 and word not in _STOP}


def _ffprobe() -> str:
    from .visuals import ffprobe_bin
    return ffprobe_bin()


def _ffmpeg() -> str:
    from .visuals import ffmpeg_bin
    return ffmpeg_bin()


def media_duration(path: Path) -> float:
    try:
        out = subprocess.run(
            [_ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of",
             "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout.strip()
        return float(out or 0)
    except Exception:
        return 0.0


def _scene_at(timings: list[dict], index: int) -> float | None:
    for row in timings:
        if int(row.get("scene") or 0) == index:
            return float(row.get("start") or 0)
    return None


# ----------------------------------------------------------------- script --

def check_script(lesson, timings: list[dict], history: dict[str, int] | None = None) -> list[dict]:
    """history: normalized sentence -> how many OTHER videos used it."""
    issues: list[dict] = []
    history = history or {}
    seen: dict[str, int] = {}
    for index, scene in enumerate(lesson.scenes, start=1):
        at = _scene_at(timings, index)
        for sentence in sentences(scene.line):
            key = normalize(sentence)
            if is_filler(sentence):
                issues.append(_issue(
                    "script.filler", "critical", "Stock filler sentence in the narration",
                    "Remove the sentence; write a line that states something about this subject.",
                    scene=index, time=at, evidence=sentence))
            elif len(key.split()) >= 6 and history.get(key, 0) >= 2:
                issues.append(_issue(
                    "script.reused", "critical",
                    f"Sentence already used in {history[key]} other videos (stock filler)",
                    "Replace it with a sentence written for this video.",
                    scene=index, time=at, evidence=sentence))
            elif len(key.split()) >= 6 and history.get(key, 0) == 1:
                issues.append(_issue(
                    "script.reused", "major", "Sentence already used in another video",
                    "Rewrite the sentence for this video.", scene=index, time=at, evidence=sentence))
            if len(key.split()) >= 4:
                if key in seen and seen[key] != index:
                    issues.append(_issue(
                        "script.repeated_sentence", "major",
                        f"The same sentence is narrated in scene {seen[key]} and scene {index}",
                        "Keep it in one scene only.", scene=index, time=at, evidence=sentence))
                seen.setdefault(key, index)
    lines = [normalize(scene.line) for scene in lesson.scenes]
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            if len(lines[i]) < 20 or len(lines[j]) < 20 or lines[i] == lines[j] and not lines[i]:
                continue
            ratio = difflib.SequenceMatcher(None, lines[i], lines[j], autojunk=False).ratio()
            if ratio >= 0.85:
                issues.append(_issue(
                    "script.near_duplicate", "major",
                    f"Scenes {i + 1} and {j + 1} are near duplicates ({ratio:.0%} the same)",
                    "Rewrite or drop one of the two scenes.",
                    scene=j + 1, time=_scene_at(timings, j + 1),
                    evidence=f"{lesson.scenes[i].line[:150]} || {lesson.scenes[j].line[:150]}"))
    ending = " ".join(str(lesson.outro or "").split()) or (
        " ".join(str(lesson.scenes[-1].line or "").split()) if lesson.scenes else "")
    trailing = re.search(r"\b(and|but|or|so|because|the|a|an|of|to|with|which|that)\W*$", ending, re.I)
    if ending and (ending[-1] not in ".!?\"'”’" or ending.endswith("...") or ending.endswith("…") or trailing):
        issues.append(_issue(
            "script.ending", "major", "The video's ending trails off", "Finish on a complete closing sentence.",
            scene=len(lesson.scenes), time=_scene_at(timings, len(lesson.scenes)), evidence=ending[-200:]))
    return issues


# ------------------------------------------------------------------ facts --

def is_history_channel(channel) -> bool:
    genre = str(getattr(channel, "genre", "") or "").lower()
    return any(word in genre for word in _HISTORY_GENRES)


def needs_fact_check(channel) -> bool:
    if channel is None:
        return False
    try:
        from .verified_facts import is_verified_channel
        if is_verified_channel(channel):
            return True
    except Exception:
        pass
    return is_history_channel(channel)


def source_for(channel, topic_key: str, run_dir: Path) -> tuple[str, str | None]:
    """(source link, full article text) of the script, cached in the run folder.

    The text is None when the article cannot be read (offline, Wikipedia down):
    then the claims cannot be re-checked and the video is held for a person.
    """
    if channel is None:
        return "", None
    try:
        from .verified_facts import _bank_rows, source_url

        url = source_url(channel, topic_key)
        row = _bank_rows(channel).get(topic_key, {}) or {}
    except Exception:
        return "", None
    if not url:
        return "", None
    cache = Path(run_dir) / "source_article.txt"
    if cache.exists() and cache.stat().st_size > 200:
        return url, cache.read_text(encoding="utf-8")
    title = str(row.get("source_title") or "").strip()
    if not title:
        from urllib.parse import unquote
        title = unquote(url.rsplit("/", 1)[-1]).replace("_", " ")
    try:
        from .verified_facts import _api

        data = _api({"action": "query", "prop": "extracts", "explaintext": "1",
                     "redirects": "1", "titles": title})
        pages = data.get("query", {}).get("pages") or []
        text = str((pages[0] if pages else {}).get("extract") or "")
    except Exception as exc:
        print(f"[qa] source article could not be read ({exc})")
        return url, None
    if len(text) < 200:
        return url, None
    cache.write_text(text, encoding="utf-8")
    return url, text


def impossible_dates(text: str) -> list[str]:
    found: list[str] = []
    for match in re.finditer(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", text, re.I):
        if int(match.group(2)) > _MONTHS[match.group(1).lower()] or int(match.group(2)) == 0:
            found.append(match.group(0))
    for match in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_RE})\b", text, re.I):
        if int(match.group(1)) > _MONTHS[match.group(2).lower()] or int(match.group(1)) == 0:
            found.append(match.group(0))
    return found


def future_years_as_history(text: str, now_year: int | None = None) -> list[str]:
    now_year = now_year or datetime.now().year
    found: list[str] = []
    for sentence in sentences(text):
        years = [int(year) for year in re.findall(r"\b(1[0-9]{3}|2[0-9]{3})\b", sentence)]
        if any(year > now_year for year in years) and _PAST_TENSE.search(sentence):
            found.append(sentence)
    return found


def check_facts(lesson, channel, timings: list[dict], source_url: str, source_text: str | None) -> list[dict]:
    issues: list[dict] = []
    if not needs_fact_check(channel):
        return issues
    count = max(1, len(lesson.scenes))
    for index, scene in enumerate(lesson.scenes, start=1):
        at = _scene_at(timings, index)
        for bad in impossible_dates(scene.line):
            issues.append(_issue("facts.impossible_date", "critical", f"Impossible date: {bad}",
                                 "Correct the date from the source.", scene=index, time=at, evidence=scene.line))
        for sentence in future_years_as_history(scene.line):
            issues.append(_issue("facts.future_year", "critical", "A future year is told as history",
                                 "Correct the year from the source.", scene=index, time=at, evidence=sentence))
    if not source_url:
        issues.append(_issue("facts.no_source", "critical",
                             "Fact video has no traceable source article",
                             "Write the script from a source (a Wikipedia article) and keep its link."))
        return issues
    if not source_text:
        issues.append(_issue("facts.source_unreadable", "review",
                             "The source article could not be read, so no claim was re-checked",
                             "Check the script against the source by hand, then approve or reject.",
                             evidence=source_url))
        return issues
    from .verified_facts import Article, _names_in, numbers_in, unsupported_reason

    article = Article(title=str(source_url.rsplit("/", 1)[-1]).replace("_", " "), url=source_url, text=source_text)
    unsupported = 0
    for index, scene in enumerate(lesson.scenes, start=1):
        line = scene.line
        if not (numbers_in(line) or _names_in(line)):
            continue
        reason = unsupported_reason(line, article)
        if reason:
            unsupported += 1
            issues.append(_issue("facts.unsupported", "review", f"Claim not found in the source: {reason}",
                                 "Confirm it in the source or remove the claim.",
                                 scene=index, time=_scene_at(timings, index), evidence=line))
    if unsupported / count > UNSUPPORTED_CRITICAL_SHARE:
        issues.append(_issue("facts.unsupported_share", "critical",
                             f"{unsupported} of {count} scenes ({unsupported / count:.0%}) make claims the source does not support",
                             "Rewrite the script from the source.", evidence=source_url))
    return issues


# ------------------------------------------------------------- storyboard --

def _footage_for_scene(run_dir: Path, index: int, scene) -> dict:
    files = sorted(run_dir.glob(f"clip_scene_{index:02}*.json")) + sorted(
        (run_dir / "gen").glob(f"clip_scene_{index:02}*.json"))
    descriptions, credits = [], []
    for path in files:
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        source = str(row.get("source_page") or "")
        slug = re.sub(r"[-_/]+", " ", source.rstrip("/").rsplit("/", 1)[-1]) if source else ""
        slug = re.sub(r"\b(id|\d+)\b", " ", slug)
        text = " ".join(str(part) for part in (row.get("title"), row.get("query"), row.get("description"), slug) if part)
        descriptions.append(" ".join(text.split()))
        provider = path.name.split(".")[-2] if path.name.count(".") >= 2 else str(row.get("provider") or "")
        credits.append({"provider": provider, "creator": str(row.get("creator") or ""), "source_page": source})
    if descriptions:
        return {"kind": "stock", "description": " | ".join(descriptions), "credits": credits}
    prompt = str(getattr(scene, "image_prompt", "") or "")
    return {"kind": "picture", "description": prompt or Path(str(scene.image or "")).stem.replace("_", " "),
            "credits": []}


_CTA_RE = re.compile(r"\b(subscribe|hit like|like and|comment|follow (?:the|our) (?:page|channel)|tell us)\b", re.I)


def _keys(words: set[str]) -> dict[str, str]:
    """Match words on their first five letters, so volcano/volcanic and
    discuss/discussion count as the same word."""
    return {(word[:5] if len(word) >= 5 else word): word for word in words}


def build_storyboard(lesson, run_dir: Path, timings: list[dict]) -> list[dict]:
    """Each scene: its start, narration and the footage actually on screen.

    `related` is False only when the footage's description shares no word with
    the narration or the video's title. Not judged (counted as related): an AI
    picture (it was drawn from a prompt written for that very line), a
    call-to-action line, and footage whose record carries no words (a bare id).
    """
    board = []
    title_keys = _keys(content_words(lesson.title))
    for index, scene in enumerate(lesson.scenes, start=1):
        footage = _footage_for_scene(run_dir, index, scene)
        narration = _keys(content_words(scene.line))
        on_screen = _keys(content_words(footage["description"]))
        shared = sorted({narration.get(key) or title_keys[key] for key in on_screen
                         if key in narration or key in title_keys})
        if footage["kind"] == "picture":
            related, note = True, "picture made for this line"
        elif _CTA_RE.search(scene.line):
            related, note = True, "call to action (any footage fits)"
        elif not narration or not on_screen:
            related, note = True, "footage record has no description to judge"
        else:
            related, note = bool(shared), ""
        board.append({
            "scene": index, "start": _scene_at(timings, index), "label": scene.label,
            "narration": scene.line, "footage_kind": footage["kind"],
            "footage": footage["description"][:300], "credits": footage["credits"],
            "shared_words": shared[:12], "related": related, "note": note,
        })
    return board


def check_storyboard(board: list[dict]) -> list[dict]:
    issues: list[dict] = []
    if not board:
        return issues
    unrelated = [row for row in board if row["footage"] and not row["related"]]
    for row in unrelated:
        issues.append(_issue("storyboard.unrelated", "minor",
                             f"Footage ({row['footage_kind']}) shares nothing with its narration",
                             "Use footage that shows what this line says, or a picture made from the line.",
                             scene=row["scene"], time=row["start"],
                             evidence=f"Narration: {row['narration'][:150]} || Footage: {row['footage'][:150]}"))
    if len(unrelated) / len(board) > UNRELATED_CRITICAL_SHARE:
        issues.append(_issue("storyboard.unrelated_share", "critical",
                             f"{len(unrelated)} of {len(board)} scenes show footage unrelated to the narration",
                             "Re-edit the flagged scenes with pictures made from their own lines.",
                             evidence=", ".join(str(row["scene"]) for row in unrelated)))
    return issues


# ----------------------------------------------------------------- render --

def probe(video_path: Path) -> dict:
    out = subprocess.run(
        [_ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video_path)],
        capture_output=True, text=True, timeout=60, check=True,
    ).stdout
    return json.loads(out)


def volume(video_path: Path) -> tuple[float | None, float | None]:
    try:
        result = subprocess.run(
            [_ffmpeg(), "-v", "info", "-i", str(video_path), "-af", "volumedetect", "-vn", "-sn", "-dn",
             "-f", "null", os.devnull], capture_output=True, text=True, timeout=300)
    except Exception:
        return None, None
    mean = re.search(r"mean_volume:\s*(-?[0-9.]+|-inf) dB", result.stderr)
    peak = re.search(r"max_volume:\s*(-?[0-9.]+|-inf) dB", result.stderr)

    def value(match):
        if not match:
            return None
        return -200.0 if match.group(1) == "-inf" else float(match.group(1))

    return value(mean), value(peak)


def check_render(video_path: Path, content_type: str, narration_seconds: float,
                 legacy_issues: list[str] | None = None) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    facts: dict = {}
    if not video_path.exists():
        return [_issue("render.missing", "critical", "The video file does not exist", "Render the video again.")], facts
    try:
        data = probe(video_path)
    except Exception as exc:
        return [_issue("render.probe", "critical", "ffprobe could not read the video", "Render the video again.",
                       evidence=str(exc))], facts
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(data.get("format", {}).get("duration") or 0)
    width, height = int((video or {}).get("width") or 0), int((video or {}).get("height") or 0)
    facts.update(duration=round(duration, 2), width=width, height=height,
                 video_codec=(video or {}).get("codec_name"), audio_codec=(audio or {}).get("codec_name"))
    if not video:
        issues.append(_issue("render.video_stream", "critical", "No video stream", "Render the video again."))
    if not audio:
        issues.append(_issue("render.audio_stream", "critical", "No audio stream", "Render the video again with the narration."))
    else:
        mean, peak = volume(video_path)
        facts.update(mean_volume_db=mean, max_volume_db=peak)
        if peak is not None and (peak <= -50 or (mean is not None and mean <= -60)):
            issues.append(_issue("render.silent", "critical", f"The audio is silent (max {peak:.1f} dB)",
                                 "Check the voice track and render again.", evidence=f"mean {mean} dB, max {peak} dB"))
        elif mean is not None and mean < -40:
            issues.append(_issue("render.quiet", "major", f"The audio is very quiet (mean {mean:.1f} dB)",
                                 "Normalise the narration level."))
    if video:
        if content_type == "long" and not width > height:
            issues.append(_issue("render.orientation", "critical", f"A long video must be horizontal ({width}x{height})",
                                 "Render at 1920x1080."))
        if content_type == "short" and not height > width:
            issues.append(_issue("render.orientation", "critical", f"A Short must be vertical ({width}x{height})",
                                 "Render at 1080x1920."))
        ratio = (max(width, height) / max(1, min(width, height)))
        if abs(ratio - 16 / 9) > 0.03:
            issues.append(_issue("render.aspect", "critical", f"Aspect ratio is {width}:{height}, not 16:9 or 9:16",
                                 "Render at 1920x1080 or 1080x1920."))
        if min(width, height) < 1080:
            issues.append(_issue("render.resolution", "critical", f"Resolution {width}x{height} is below 1080p",
                                 "Render at 1080p or higher."))
        if str(video.get("codec_name")) != "h264":
            issues.append(_issue("render.video_codec", "major", f"Video codec is {video.get('codec_name')}, not H.264",
                                 "Encode with libx264."))
    if audio and str(audio.get("codec_name")) != "aac":
        issues.append(_issue("render.audio_codec", "major", f"Audio codec is {audio.get('codec_name')}, not AAC",
                             "Encode the audio as AAC."))
    if narration_seconds and duration + 0.5 < narration_seconds:
        issues.append(_issue("render.too_short", "critical",
                             f"The video ({duration:.1f}s) is shorter than its narration ({narration_seconds:.1f}s)",
                             "Render again so no narration is cut off.", time=duration))
    if content_type == "short" and duration > SHORT_MAX_SECONDS:
        issues.append(_issue("render.short_length", "critical", f"A Short runs {duration:.0f}s (limit 3 minutes)",
                             "Shorten the script or publish it as a long video."))
    # The older quality check (quality.inspect_video) still runs; the problems it
    # finds that the checks above do not cover (file too small, wrong length,
    # long black screen) keep blocking the video as they did before.
    for text in legacy_issues or []:
        lowered = text.lower()
        if lowered.startswith("missing ") or any(word in lowered for word in ("vertical", "orientation", "quiet")):
            continue
        issues.append(_issue("render.basic", "critical", text[:1].upper() + text[1:], "Render the video again."))
    return issues, facts


# -------------------------------------------------------------- subtitles --

def subtitle_text(path: Path) -> str:
    lines = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.isdigit() or "-->" in line:
            continue
        lines.append(re.sub(r"<[^>]+>|\{[^}]+\}", "", line))
    return " ".join(lines)


def check_subtitles(subtitle_path: Path | None, narrations: list[str]) -> tuple[list[dict], float | None]:
    if not subtitle_path or not Path(subtitle_path).exists():
        return [_issue("subtitles.missing", "minor", "No subtitle file", "Generate subtitles from the narration.")], None
    words = normalize(subtitle_text(Path(subtitle_path))).split()
    best = 0.0
    for narration in narrations:
        target = normalize(narration).split()
        if not target:
            continue
        best = max(best, difflib.SequenceMatcher(None, words, target, autojunk=False).ratio())
    if best < SUBTITLE_MIN_RATIO:
        return [_issue("subtitles.mismatch", "major",
                       f"Subtitles match the narration only {best:.0%} (needs {SUBTITLE_MIN_RATIO:.0%})",
                       "Regenerate the subtitles from the final narration.")], round(best, 3)
    return [], round(best, 3)


# --------------------------------------------------------------- metadata --

_CHAPTER_RE = re.compile(r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s+(\S.*)$")


def parse_chapters(description: str) -> list[tuple[float, str]]:
    found = []
    for line in str(description or "").splitlines():
        match = _CHAPTER_RE.match(line)
        if match:
            parts = [int(part) for part in match.group(1).split(":")]
            seconds = parts[-1] + 60 * parts[-2] + (3600 * parts[-3] if len(parts) == 3 else 0)
            found.append((float(seconds), match.group(2).strip()))
    return found


def check_metadata(metadata: dict, timings: list[dict], board: list[dict], channel,
                   source_url: str, duration: float | None) -> list[dict]:
    issues: list[dict] = []
    title = str(metadata.get("title") or "")
    description = str(metadata.get("description") or "")
    if len(description) > DESCRIPTION_LIMIT:
        issues.append(_issue("metadata.description_length", "critical",
                             f"Description is {len(description)} characters (YouTube limit {DESCRIPTION_LIMIT})",
                             "Shorten the story text in the description."))
    if not title.strip() or len(title) > 100:
        issues.append(_issue("metadata.title", "critical", f"Title is empty or over 100 characters ({len(title)})",
                             "Write a title of at most 100 characters.", evidence=title))
    seen: set[str] = set()
    for sentence in sentences(description.replace("\n", " ")):
        if is_filler(sentence):
            issues.append(_issue("metadata.filler", "major", "Stock filler sentence in the description",
                                 "Remove the sentence.", evidence=sentence))
        key = normalize(sentence)
        if len(key.split()) >= 6:
            if key in seen:
                issues.append(_issue("metadata.repeated_sentence", "major", "Sentence repeated in the description",
                                     "Keep it once.", evidence=sentence))
            seen.add(key)
    hashtags = {tag.lower() for tag in re.findall(r"(?<![\w&])#\w+", f"{title}\n{description}")}
    if len(hashtags) > MAX_HASHTAGS:
        issues.append(_issue("metadata.hashtags", "major", f"{len(hashtags)} hashtags (at most {MAX_HASHTAGS})",
                             "Keep the 3-5 most relevant hashtags.", evidence=" ".join(sorted(hashtags))[:300]))
    tags = metadata.get("tags") or []
    if sum(len(str(tag)) for tag in tags) + max(0, len(tags) - 1) > 500:
        issues.append(_issue("metadata.tags", "minor", "Tags exceed YouTube's 500 characters",
                             "Drop the weakest tags."))
    chapters = parse_chapters(description)
    if chapters:
        starts = [float(row.get("start") or 0) for row in timings]
        if chapters[0][0] != 0:
            issues.append(_issue("metadata.chapters_start", "major", "Chapters do not start at 0:00",
                                 "Make the first chapter 0:00."))
        for (left, _), (right, label) in zip(chapters, chapters[1:]):
            if right - left < MIN_CHAPTER_GAP:
                issues.append(_issue("metadata.chapters_gap", "major",
                                     f"Chapter '{label}' is only {right - left:.0f}s after the previous one",
                                     "Keep chapters at least 10 seconds apart.", time=right))
        if duration and chapters[-1][0] >= duration:
            issues.append(_issue("metadata.chapters_past_end", "major",
                                 f"A chapter starts at {_clock(chapters[-1][0])}, after the video ends",
                                 "Build chapters from the real scene timings.", time=chapters[-1][0]))
        if starts:
            off = [(at, label) for at, label in chapters[1:] if min(abs(at - start) for start in starts) > 2.0]
            if off:
                issues.append(_issue("metadata.chapters_timing", "major",
                                     f"{len(off)} chapters do not match a real scene start",
                                     "Build chapters from the scene timings written at render time.",
                                     time=off[0][0], evidence=", ".join(f"{_clock(a)} {b}" for a, b in off[:6])))
        else:
            issues.append(_issue("metadata.chapters_unverified", "minor",
                                 "No scene timings, so chapters could not be checked", "Render with scene timings."))
    missing_credit = []
    for row in board:
        for credit in row.get("credits") or []:
            if credit.get("provider") in {"", "generated"}:
                continue
            creator, page = credit.get("creator", ""), credit.get("source_page", "")
            if not ((creator and creator in description) or (page and page in description)):
                missing_credit.append(f"scene {row['scene']}: {creator or page or credit.get('provider')}")
    if missing_credit:
        issues.append(_issue("metadata.credits", "major", f"{len(missing_credit)} stock clips are not credited",
                             "Add a credit line for every clip (creator and source).",
                             evidence="; ".join(missing_credit[:8])))
    if needs_fact_check(channel) and source_url and source_url not in description:
        issues.append(_issue("metadata.source_link", "major", "The description does not carry the source link",
                             "Add 'Source: <article link>' to the description.", evidence=source_url))
    return issues


# ---------------------------------------------------------------- verdict --

def verdict_for(issues: list[dict]) -> str:
    if any(issue["severity"] == "critical" for issue in issues):
        return "blocked"
    if sum(issue["severity"] == "major" for issue in issues) >= MAJORS_TO_BLOCK:
        return "blocked"
    if any(issue["severity"] == "review" for issue in issues):
        return "review"
    return "pass"


def summary(report: dict, limit: int = 3) -> str:
    top = [issue for issue in report.get("issues", []) if issue["severity"] in {"critical", "review", "major"}]
    parts = [f"{issue['severity']}: {issue['message']}" + (f" (scene {issue['scene']})" if issue.get("scene") else "")
             for issue in top[:limit]]
    return f"QA {report.get('verdict')}: " + ("; ".join(parts) if parts else "no issues")


def load_timings(run_dir: Path) -> list[dict]:
    path = Path(run_dir) / "scene_timings.json"
    try:
        return list(json.loads(path.read_text(encoding="utf-8")).get("scenes") or [])
    except Exception:
        return []


def narration_seconds(run_dir: Path) -> float:
    parts = sorted(Path(run_dir).glob("voice_scene_*.mp3"))
    if parts:
        return sum(media_duration(path) for path in parts)
    voice = Path(run_dir) / "voice.mp3"
    return media_duration(voice) if voice.exists() else 0.0


def run_qa(*, lesson, channel, content_type: str, run_dir: Path, video_path: Path,
           subtitle_path: Path | None, metadata: dict, source_url: str = "",
           source_text: str | None = None, legacy_issues: list[str] | None = None,
           history: dict[str, int] | None = None, save: bool = True) -> dict:
    run_dir = Path(run_dir)
    timings = load_timings(run_dir)
    if history is None:
        history = sentence_history(exclude_job=run_dir.name, exclude_topic=lesson.topic_key)
    board = build_storyboard(lesson, run_dir, timings)
    render_issues, render_facts = check_render(Path(video_path), content_type, narration_seconds(run_dir), legacy_issues)
    subtitle_issues, subtitle_ratio = check_subtitles(subtitle_path, [lesson.narration, lesson.spoken_narration,
                                                                      " ".join(s.line for s in lesson.scenes)])
    issues = [
        *check_script(lesson, timings, history),
        *check_facts(lesson, channel, timings, source_url, source_text),
        *check_storyboard(board),
        *render_issues,
        *subtitle_issues,
        *check_metadata(metadata, timings, board, channel, source_url, render_facts.get("duration")),
    ]
    issues.sort(key=lambda issue: (SEVERITY_ORDER[issue["severity"]], issue.get("scene") or 0))
    report = {
        "qa_version": QA_VERSION,
        "job_id": run_dir.name,
        "channel": getattr(channel, "id", "kids") if channel is not None else "kids",
        "topic": lesson.topic_key,
        "title": str(metadata.get("title") or lesson.title),
        "content_type": content_type,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict_for(issues),
        "counts": {name: sum(issue["severity"] == name for issue in issues) for name in SEVERITY_ORDER},
        "issues": issues,
        "storyboard": board,
        "render": render_facts,
        "subtitle_match": subtitle_ratio,
        "source_url": source_url,
        "video_path": str(video_path),
        "sentences": sorted({normalize(s) for scene in lesson.scenes for s in sentences(scene.line)
                             if len(normalize(s).split()) >= 6}),
    }
    if save:
        (run_dir / "qa_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        save_report(report)
    print(f"[qa] {summary(report)}")
    return report


# --------------------------------------------------------------- database --

def _connect():
    from .db import connect

    conn = connect()
    conn.execute(
        """CREATE TABLE IF NOT EXISTS qa_reports (
            job_id TEXT PRIMARY KEY,
            video_id INTEGER,
            channel TEXT,
            topic TEXT,
            title TEXT,
            content_type TEXT,
            verdict TEXT NOT NULL,
            decision TEXT,
            decided_at TEXT,
            created_at TEXT NOT NULL,
            report_json TEXT NOT NULL,
            sentences_json TEXT
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS qa_reports_video ON qa_reports(video_id)")
    return conn


def save_report(report: dict) -> None:
    conn = _connect()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO qa_reports
               (job_id, video_id, channel, topic, title, content_type, verdict, decision, decided_at,
                created_at, report_json, sentences_json)
               VALUES (?, (SELECT video_id FROM qa_reports WHERE job_id = ?), ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)""",
            (report["job_id"], report["job_id"], report["channel"], report["topic"], report["title"],
             report["content_type"], report["verdict"], report["created_at"],
             json.dumps({k: v for k, v in report.items() if k != "sentences"}, ensure_ascii=False),
             json.dumps(report.get("sentences") or [], ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def link_video(job_id: str, video_id: int) -> None:
    conn = _connect()
    try:
        conn.execute("UPDATE qa_reports SET video_id = ? WHERE job_id = ?", (int(video_id), job_id))
        conn.commit()
    finally:
        conn.close()


def sentence_history(exclude_job: str = "", exclude_topic: str = "") -> dict[str, int]:
    """How many earlier videos used each sentence (from saved QA reports and the script banks)."""
    counts: dict[str, int] = {}
    try:
        conn = _connect()
        try:
            rows = conn.execute("SELECT job_id, topic, sentences_json FROM qa_reports").fetchall()
        finally:
            conn.close()
    except Exception:
        rows = []
    topics_seen: set[str] = set()
    for job_id, topic, raw in rows:
        if job_id == exclude_job or topic == exclude_topic or topic in topics_seen:
            continue
        topics_seen.add(topic)
        for key in set(json.loads(raw or "[]")):
            counts[key] = counts.get(key, 0) + 1
    try:
        from .config import settings

        for path in (settings.root / "data").glob("*lessons*.json"):
            try:
                bank = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            for topic, row in (bank.items() if isinstance(bank, dict) else []):
                if topic == exclude_topic or topic in topics_seen or not isinstance(row, dict):
                    continue
                topics_seen.add(topic)
                keys = {normalize(s) for scene in row.get("scenes") or [] for s in sentences(scene.get("line", ""))}
                for key in keys:
                    if len(key.split()) >= 6:
                        counts[key] = counts.get(key, 0) + 1
    except Exception:
        pass
    return counts


def list_reports(channel: str | None = None, limit: int = 50) -> list[dict]:
    conn = _connect()
    try:
        sql = "SELECT job_id, video_id, verdict, decision, decided_at, report_json FROM qa_reports"
        params: list = []
        if channel:
            sql += " WHERE channel = ?"
            params.append(channel)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    reports = []
    for job_id, video_id, verdict, decision, decided_at, raw in rows:
        report = json.loads(raw)
        report.update(job_id=job_id, video_id=video_id, verdict=verdict, decision=decision, decided_at=decided_at)
        reports.append(report)
    return reports


def report_for_video(video_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT job_id, verdict, decision FROM qa_reports WHERE video_id = ? ORDER BY created_at DESC LIMIT 1",
            (int(video_id),)).fetchone()
    finally:
        conn.close()
    return None if not row else {"job_id": row[0], "verdict": row[1], "decision": row[2]}


def upload_gate(video_id: int) -> tuple[bool, str]:
    """May this video be published? Blocked never; held only once approved.

    Videos made before the QA gate existed have no report and keep their old
    behaviour (they passed the earlier quality check to get into the queue).
    """
    report = report_for_video(video_id)
    if report is None:
        return True, "no QA report (made before the QA gate)"
    if report["verdict"] == "blocked":
        return False, "blocked by Video QA"
    if report["decision"] == "rejected":
        return False, "rejected in QA review"
    if report["verdict"] == "review" and report["decision"] != "approved":
        return False, "held for QA review (approve it on the QA page)"
    return True, "passed Video QA" if report["verdict"] == "pass" else "approved in QA review"


def decide(video_id: int, approve: bool) -> str:
    """Record a person's decision on a held video. A blocked video can never be approved."""
    report = report_for_video(video_id)
    if report is None:
        raise ValueError("This video has no QA report.")
    if report["verdict"] == "blocked":
        raise ValueError("A blocked video can never be approved.")
    if report["verdict"] != "review":
        raise ValueError("Only a video held for review needs a decision.")
    decision = "approved" if approve else "rejected"
    conn = _connect()
    try:
        conn.execute("UPDATE qa_reports SET decision = ?, decided_at = ? WHERE job_id = ?",
                     (decision, datetime.now(timezone.utc).isoformat(), report["job_id"]))
        row = conn.execute("SELECT COALESCE(is_daily, 0) FROM videos WHERE id = ?", (int(video_id),)).fetchone()
        if approve:
            status = "daily_upload_pending" if row and row[0] else "rendered"
            conn.execute("UPDATE videos SET status = ?, error = NULL WHERE id = ? AND status = 'qa_review'",
                         (status, int(video_id)))
        else:
            conn.execute("UPDATE videos SET status = 'quality_failed', error = 'Rejected in QA review' WHERE id = ?",
                         (int(video_id),))
        conn.commit()
    finally:
        conn.close()
    return decision
