"""Telegram notifications to the owner's phone, with Approve / Reject buttons.

Set TELEGRAM_BOT_TOKEN (from @BotFather) and TELEGRAM_CHAT_ID in .env (the
dashboard's System tab does it: Save token, Connect & test, Send to GitHub).

  - every upload, Video QA block or hold, and autopilot change is sent here
  - a video held for review comes with Approve / Reject buttons; the daily
    GitHub run reads the presses at its start (telegram_commands.py), so an
    approved video uploads in that same run
  - /status in the chat answers with today's numbers

Only presses and commands from TELEGRAM_CHAT_ID are acted on.
"""
from __future__ import annotations

import json
import os
import urllib.request

from .config import settings


def is_configured() -> bool:
    return bool(settings.telegram_bot_token and settings.telegram_chat_id)


def api(method: str, payload: dict, timeout: int = 20) -> dict:
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/{method}"
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def on_github() -> bool:
    """Buttons only work where the decision is read back: the GitHub runs' database."""
    return os.getenv("GITHUB_ACTIONS", "").lower() == "true"


def notify(message: str, buttons: list[list[tuple[str, str]]] | None = None) -> bool:
    """Send a message; buttons are rows of (text, callback data or https:// link)."""
    if not is_configured():
        return False
    payload: dict = {"chat_id": settings.telegram_chat_id, "text": message[:3800],
                     "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": [
            [{"text": text, ("url" if value.startswith("https://") else "callback_data"): value}
             for text, value in row] for row in buttons]}
    try:
        return bool(api("sendMessage", payload).get("ok"))
    except Exception as exc:
        print(f"[notify] Telegram message not sent: {exc}")
        return False


def video_event(channel_name: str, title: str, status: str, url: str | None = None,
                qa: dict | None = None, video_id: int | None = None) -> None:
    """One message per finished video: uploaded, held for review, or blocked."""
    if not is_configured():
        return
    lines = []
    if status in ("uploaded", "scheduled"):
        lines.append(f"✅ {channel_name}: uploaded" + (" (scheduled)" if status == "scheduled" else ""))
    elif status in ("qa_review", "awaiting_approval"):
        lines.append(f"🟡 {channel_name}: waiting for your approval")
    elif status == "quality_failed":
        lines.append(f"🚫 {channel_name}: blocked by Video QA (not published anywhere)")
    else:
        return
    lines.append(title)
    if url:
        lines.append(url)
    issues = list((qa or {}).get("issues") or [])
    if issues:
        top = [i for i in issues if i.get("severity") in ("critical", "review")][:4] or issues[:2]
        lines.append("")
        for issue in top:
            where = f" (scene {issue['scene']})" if issue.get("scene") else ""
            lines.append(f"• [{issue.get('severity')}]{where} {str(issue.get('message'))[:140]}")
    buttons = None
    if status == "qa_review" and video_id:
        if on_github():
            buttons = [[("✅ Approve", f"qa:approve:{video_id}"), ("❌ Reject", f"qa:reject:{video_id}")]]
            lines.append("\nApprove = it uploads on the next run.")
        else:
            lines.append(f"\nApprove on the dashboard: Video QA → video #{video_id}")
    notify("\n".join(lines), buttons)
