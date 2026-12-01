"""Re-edit a video Video QA blocked only because its stock footage was off-topic.

Such a video is not thrown away. The flagged scenes are made again with a
picture generated from that scene's own line (never stock), every other scene
and the narration are kept as they are, the scenes are joined again and the
video goes through QA again. At most MAX_REEDITS times; after that it stays
blocked. Problems of any other kind (facts, script, render, metadata) are never
re-edited: a new picture cannot fix them.

State lives in <run>/reedit_state.json so a resumed render honours it:
    {"attempts": 1, "no_stock_scenes": [2, 4, 7], "history": [...]}
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

MAX_REEDITS = 2
STATE_FILE = "reedit_state.json"
# The checks a re-edit can fix.
_FOOTAGE_CHECKS = {"storyboard.unrelated", "storyboard.unrelated_share"}


def load_state(run_dir: Path) -> dict:
    try:
        state = json.loads((Path(run_dir) / STATE_FILE).read_text(encoding="utf-8"))
        return {"attempts": int(state.get("attempts") or 0),
                "no_stock_scenes": sorted({int(n) for n in state.get("no_stock_scenes") or []}),
                "history": list(state.get("history") or [])}
    except Exception:
        return {"attempts": 0, "no_stock_scenes": [], "history": []}


def save_state(run_dir: Path, state: dict) -> None:
    (Path(run_dir) / STATE_FILE).write_text(json.dumps(state, indent=2), encoding="utf-8")


def no_stock_scenes(run_dir: Path) -> set[int]:
    return set(load_state(run_dir)["no_stock_scenes"])


def blocked_only_by_footage(report: dict) -> bool:
    """True when footage is the sole reason the video is blocked."""
    if report.get("verdict") != "blocked":
        return False
    issues = report.get("issues") or []
    criticals = [i for i in issues if i.get("severity") == "critical"]
    majors = [i for i in issues if i.get("severity") == "major"]
    from .video_qa import MAJORS_TO_BLOCK

    return (bool(criticals) and all(i.get("check") in _FOOTAGE_CHECKS for i in criticals)
            and len(majors) < MAJORS_TO_BLOCK)


def flagged_scenes(report: dict) -> list[int]:
    """Scenes whose stock footage shares nothing with their narration."""
    return sorted(int(row["scene"]) for row in report.get("storyboard") or []
                  if row.get("footage_kind") == "stock" and not row.get("related"))


def reedit_scenes(report: dict, run_dir: Path) -> list[int]:
    """The scenes to make again now, or [] when this video is not re-edited."""
    if not blocked_only_by_footage(report):
        return []
    state = load_state(run_dir)
    if state["attempts"] >= MAX_REEDITS:
        print(f"[reedit] already re-edited {state['attempts']} times; the video stays blocked")
        return []
    scenes = [n for n in flagged_scenes(report) if n not in state["no_stock_scenes"]]
    return scenes


def prepare_reedit(run_dir: Path, scenes: list[int]) -> dict:
    """Record the attempt and remove the flagged scenes' files so only they are rendered again."""
    run_dir = Path(run_dir)
    state = load_state(run_dir)
    state["attempts"] += 1
    state["no_stock_scenes"] = sorted(set(state["no_stock_scenes"]) | set(scenes))
    state["history"].append({"attempt": state["attempts"], "scenes": sorted(scenes),
                             "at": datetime.now(timezone.utc).isoformat()})
    save_state(run_dir, state)
    for number in scenes:
        stem = f"scene_{number:02}"
        (run_dir / "motion" / f"{stem}.done").unlink(missing_ok=True)  # its overlay is laid again
        for pattern in (f"{stem}.mp4", f"clip_{stem}.mp4", f"clip_{stem}_*.mp4", f"clip_{stem}*.json"):
            for path in list(run_dir.glob(pattern)) + list((run_dir / "gen").glob(pattern)):
                path.unlink(missing_ok=True)
    print(f"[reedit] attempt {state['attempts']}/{MAX_REEDITS}: remaking scenes {scenes} "
          "with pictures made from their own lines (no stock)")
    return state


def line_picture_scene(scene, number: int):
    """The scene with an image prompt taken from its own narration line."""
    line = " ".join(str(scene.line or "").split())
    base = Path(str(scene.image or f"scene_{number:02}.jpg"))
    return replace(
        scene,
        image=str(base.with_name(f"{base.stem}_line{base.suffix or '.jpg'}")),
        image_prompt=f"{line} Documentary illustration of exactly this, no text, no captions, no logos",
    )
