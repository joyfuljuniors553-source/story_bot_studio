"""Sound design: a hit, transitions and an ambient bed under the narration.

Every sound is synthesised with ffmpeg (lavfi noise, sine sweeps, envelopes), so
there is nothing to download or license. Each channel style has a palette,
placed from the real scene timings (scene_timings.json, written at render):

    hit         on the first frame (a boom; a sparkle for cartoon channels)
    transition  0.35 s before each cut (whoosh, deep whoosh, pop)
    bed         a quiet ambience under the whole video (about -32 dB, faded)

It is mixed in before the background music (music.py), which then ducks under
the voice as before. The narration is not touched: the effects are added on top
of it, at levels low enough that its loudness moves by well under 1 dB (see
tests/test_sound_design.py). Off with ENABLE_SOUND_DESIGN=false; anything that
fails leaves the video as it was.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .visuals import ffmpeg_bin, ffprobe_bin

SR = 48000
LEAD = 0.35          # a transition starts this long before the cut it leads into
HIT_DB = -14
BED_DB = -32

SOUNDS = {
    "whoosh": ("anoisesrc=color=pink:r={sr}:d=0.7,highpass=f=300,lowpass=f=5000,"
               "afade=t=in:st=0:d=0.45:curve=exp,afade=t=out:st=0.45:d=0.25"),
    "deep_whoosh": ("anoisesrc=color=brown:r={sr}:d=0.9,lowpass=f=1500,"
                    "afade=t=in:st=0:d=0.55:curve=exp,afade=t=out:st=0.55:d=0.35,volume=1.4"),
    "boom": "aevalsrc='0.9*sin(2*PI*(70-30*t)*t)*exp(-3.2*t)+0.25*(random(0)-0.5)*exp(-30*t)':s={sr}:d=1.4",
    "pop": "aevalsrc='0.8*sin(2*PI*(700-2600*t)*t)*exp(-22*t)':s={sr}:d=0.18",
    "sparkle": ("aevalsrc='0.35*(sin(2*PI*1760*t)+sin(2*PI*2349*t)*exp(-6*t)+sin(2*PI*2637*t)*exp(-9*t))"
                "*exp(-4*t)':s={sr}:d=1.0"),
    "wind_bed": "anoisesrc=color=brown:r={sr}:d={d},lowpass=f=500,tremolo=f=0.15:d=0.6",
    "hum_bed": ("aevalsrc='0.3*sin(2*PI*55*t)+0.15*sin(2*PI*110*t)+0.05*sin(2*PI*220*t)*sin(2*PI*0.2*t)':"
                "s={sr}:d={d},lowpass=f=900"),
    "deep_bed": "anoisesrc=color=brown:r={sr}:d={d},lowpass=f=220,tremolo=f=0.08:d=0.5",
}

# style -> (hit, transition, bed, transition level dB)
PALETTES = {
    "space": ("boom", "whoosh", "hum_bed", -12),         # boom + whoosh + machine hum
    "earth": ("boom", "deep_whoosh", "wind_bed", -13),   # boom + deep whoosh + wind
    "ocean": ("boom", "deep_whoosh", "deep_bed", -13),   # boom + deep whoosh + deep water
    "money": ("pop", "whoosh", None, -14),
    "cartoon": ("sparkle", "pop", None, -12),            # sparkle + pop for cartoons
    "story": ("boom", "deep_whoosh", "wind_bed", -13),   # true stories about people
}


def enabled() -> bool:
    return os.getenv("ENABLE_SOUND_DESIGN", "true").strip().lower() not in ("false", "0", "off", "no")


def palette(channel) -> tuple:
    if getattr(channel, "visuals", "") == "cartoon":
        return PALETTES["cartoon"]
    style = str(getattr(channel, "thumbnail_style", "") or "")
    return PALETTES.get(style, PALETTES["story"])


def make_sound(name: str, out: Path, duration: float = 0.0) -> Path:
    graph = SOUNDS[name].replace("{sr}", str(SR)).replace("{d}", f"{max(1.0, duration):.2f}")
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", graph,
                    "-ac", "2", "-ar", str(SR), str(out)], check=True, timeout=120)
    return out


def duration_of(path: Path) -> float:
    out = subprocess.run([ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, timeout=60)
    return float(out.stdout.strip() or 0)


def scene_starts(run_dir: Path) -> list[float]:
    data = json.loads((Path(run_dir) / "scene_timings.json").read_text(encoding="utf-8"))
    return [float(row["start"]) for row in data.get("scenes") or []]


def add_sound_design(video_path: Path, run_dir: Path, channel) -> Path:
    """Mix the hit, transitions and bed into the video's audio; returns the video."""
    if not enabled():
        return video_path
    run_dir = Path(run_dir)
    try:
        starts = scene_starts(run_dir)
    except Exception:
        print("[sound] no scene timings; sound design skipped")
        return video_path
    try:
        hit_name, move_name, bed_name, move_db = palette(channel)
        total = duration_of(video_path)
        folder = run_dir / "sfx"
        folder.mkdir(exist_ok=True)
        hit = make_sound(hit_name, folder / f"{hit_name}.wav")
        move = make_sound(move_name, folder / f"{move_name}.wav")
        inputs = ["-i", str(video_path), "-i", str(hit), "-i", str(move)]
        chains = [f"[1:a]volume={HIT_DB}dB[h]"]
        labels = ["[h]"]
        cuts = [s for s in starts[1:] if LEAD < s < total]
        if cuts:
            chains.append(f"[2:a]asplit={len(cuts)}" + "".join(f"[m{i}]" for i in range(len(cuts))))
            for i, start in enumerate(cuts):
                at = int((start - LEAD) * 1000)
                chains.append(f"[m{i}]volume={move_db}dB,adelay={at}|{at}[t{i}]")
                labels.append(f"[t{i}]")
        if bed_name:
            bed = make_sound(bed_name, folder / f"{bed_name}.wav", total)
            inputs += ["-i", str(bed)]
            chains.append(f"[3:a]volume={BED_DB}dB,afade=t=in:st=0:d=2,"
                          f"afade=t=out:st={max(0.0, total - 2):.2f}:d=2[bed]")
            labels.append("[bed]")
        mix = "".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest[fx]"
        # The voice is passed through unchanged and the effects are added on top
        # (no limiter, no normalising: the narration's level is not moved).
        final = "[0:a][fx]amix=inputs=2:normalize=0:duration=first[a]"
        out = run_dir / "video_with_sfx.mp4"
        subprocess.run([ffmpeg_bin(), "-y", "-v", "error", *inputs, "-filter_complex",
                        ";".join([*chains, mix, final]), "-map", "0:v", "-map", "[a]",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
                        "-movflags", "+faststart", str(out)], check=True, timeout=900)
        out.replace(video_path)
        print(f"[sound] {hit_name} hit, {len(cuts)} {move_name}s{', ' + bed_name if bed_name else ''}")
    except Exception as exc:
        print(f"[sound] sound design skipped: {exc}")
    return video_path
