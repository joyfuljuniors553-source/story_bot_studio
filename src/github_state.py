"""The GitHub runs' own database, read on this PC.

The daily videos are made on GitHub, and each run saves its database to the
bot-state branch. This copies that file to data/github_state.sqlite3 (never
committed: *.sqlite3 is ignored) so the dashboard can show what the runs saw:
their Guardian findings and decisions, and their Video QA reports. Decisions on
those are made with the Telegram buttons, which the runs read.
"""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

BRANCH = "bot-state"


def path() -> Path:
    return settings.root / "data" / "github_state.sqlite3"


def _repo() -> str:
    import re

    url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True,
                         cwd=settings.root).stdout.strip()
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not match:
        raise RuntimeError("this folder has no GitHub remote")
    return f"{match.group(1)}/{match.group(2)}"


def refresh() -> str:
    """Download the runs' database from the bot-state branch."""
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("GitHub CLI (gh) is not installed on this PC")
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    with tmp.open("wb") as handle:
        result = subprocess.run([gh, "api", "-H", "Accept: application/vnd.github.raw",
                                 f"repos/{_repo()}/contents/bot.sqlite3?ref={BRANCH}"],
                                stdout=handle, stderr=subprocess.PIPE, timeout=180)
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"could not download it: {result.stderr.decode('utf-8', 'replace')[-300:]}")
    check = sqlite3.connect(tmp)      # a real database, not an error page
    try:
        check.execute("SELECT 1 FROM sqlite_master LIMIT 1")
    finally:
        check.close()                 # Windows will not move a file that is still open
    tmp.replace(target)
    return f"GitHub runs' state loaded ({target.stat().st_size // 1024} KB)"


def loaded_at() -> str | None:
    p = path()
    if not p.exists():
        return None
    return datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")


def rows(sql: str, params: tuple = ()) -> list[dict]:
    """Read-only rows from the downloaded copy; [] when it or the table is missing."""
    p = path()
    if not p.exists():
        return []
    conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()
