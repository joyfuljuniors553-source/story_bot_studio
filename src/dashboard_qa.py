"""Dashboard page for the Video QA gate: reports, storyboards, Approve / Reject."""
from __future__ import annotations

import json

from flask import flash, redirect, render_template_string, request, url_for

from . import video_qa

QA_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Video QA · {{ch.name}}</title>{{ style|safe }}
<style>
 .qa-v{display:inline-block;padding:3px 10px;border-radius:999px;font-weight:700;font-size:12px}
 .qa-pass{background:#123524;color:#7ee2a8}.qa-review{background:#3a2f12;color:#ffd479}.qa-blocked{background:#331617;color:#ff8b8b}
 .sev{font-size:11px;font-weight:700;text-transform:uppercase;padding:2px 7px;border-radius:6px}
 .sev-critical{background:#4a1416;color:#ff9a9a}.sev-review{background:#3a2f12;color:#ffd479}
 .sev-major{background:#3a2412;color:#ffb27a}.sev-minor{background:#1d2236;color:#a9b3d6}
 table.qa{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}
 table.qa td,table.qa th{border-top:1px solid var(--line,#283048);padding:6px 8px;vertical-align:top;text-align:left}
 .qa-card{margin:14px 0;padding:14px 16px}
 .ev{color:#9aa3c0;font-size:12px}
 details summary{cursor:pointer;margin-top:8px}
</style></head><body><div class="wrap">{{ nav_sidebar(ch.id, "qa")|safe }}
  <div class="tabs">{% for c in channels %}<a class="tab {{'active' if c.id==ch.id else ''}}" href="/qa?channel={{c.id}}">{{c.name}}</a>{% endfor %}</div>
  {% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
  <h2>Video QA · {{ch.name}}</h2>
  <div class="muted">Every rendered video is checked before it can be published. <b>Blocked</b>: never published anywhere and cannot be approved. <b>Held</b>: waits for your Approve / Reject. <b>Pass</b>: goes out normally.</div>
  {% macro r_list(reports, where) %}
  {% if not reports %}<div class="card qa-card">{{ 'No QA reports yet for this channel.' if where == 'local' else 'Nothing loaded yet: press the button above.' }}</div>{% endif %}
  {% for r in reports %}
  <div class="card qa-card">
    <div class="row" style="justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
      <div><span class="qa-v qa-{{r.verdict}}">{{ {'pass':'PASS','review':'HELD FOR REVIEW','blocked':'BLOCKED'}[r.verdict] }}</span>
        <strong style="margin-left:8px">{{r.title}}</strong>
        <div class="ev">{{r.content_type}} · video #{{r.video_id or '—'}} · {{r.job_id}} · {{r.created_at|localdt if r.created_at else ''}}
          · critical {{r.counts.critical}} · review {{r.counts.review}} · major {{r.counts.major}} · minor {{r.counts.minor}}
          {% if r.decision %} · <b>{{r.decision}}</b> {{r.decided_at|localdt if r.decided_at else ''}}{% endif %}</div></div>
      {% if r.verdict == 'review' and not r.decision and r.video_id and where == 'github' %}<span class="ev">Approve / Reject on Telegram</span>{% endif %}
      {% if r.verdict == 'review' and not r.decision and r.video_id and where == 'local' %}
      <div class="row" style="gap:8px">
        <form method="post" action="/qa/decide"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="id" value="{{r.video_id}}"><input type="hidden" name="decision" value="approve"><button class="green sm" type="submit">Approve &amp; upload</button></form>
        <form method="post" action="/qa/decide" onsubmit="return confirm('Reject this video? It will never be published.')"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="id" value="{{r.video_id}}"><input type="hidden" name="decision" value="reject"><button class="ghost sm" type="submit">Reject</button></form>
      </div>{% endif %}
    </div>
    {% if r.issues %}
    <table class="qa"><tr><th>Severity</th><th>Check</th><th>Scene / time</th><th>Problem</th><th>Fix</th></tr>
      {% for i in r.issues %}<tr><td><span class="sev sev-{{i.severity}}">{{i.severity}}</span></td><td>{{i.check}}</td>
        <td>{% if i.scene %}#{{i.scene}}{% endif %} {{i.time_text}}</td>
        <td>{{i.message}}{% if i.evidence %}<div class="ev">{{i.evidence}}</div>{% endif %}</td><td>{{i.fix}}</td></tr>{% endfor %}
    </table>{% else %}<div class="ev" style="margin-top:8px">No issues found.</div>{% endif %}
    <details><summary>Storyboard ({{r.storyboard|length}} scenes) · render {{r.render.width}}x{{r.render.height}}, {{r.render.duration}}s, {{r.render.video_codec}}/{{r.render.audio_codec}}, mean {{r.render.mean_volume_db}} dB · subtitles match {{ ((r.subtitle_match or 0) * 100)|round|int }}%</summary>
      <table class="qa"><tr><th>#</th><th>Start</th><th>Narration</th><th>On screen</th><th>Shared words</th></tr>
      {% for s in r.storyboard %}<tr><td>{{s.scene}}</td><td>{{ '%d:%02d'|format((s.start or 0)//60, (s.start or 0)%60) }}</td>
        <td>{{s.narration}}</td><td><span class="sev sev-{{'minor' if s.related else 'major'}}">{{s.footage_kind}}</span> {{s.footage}}</td>
        <td>{{ s.shared_words|join(', ') if s.shared_words else ('—' if s.related else 'none') }}</td></tr>{% endfor %}
      </table>
      {% if r.source_url %}<div class="ev">Source: <a href="{{r.source_url}}" target="_blank" rel="noopener">{{r.source_url}}</a></div>{% endif %}
    </details>
  </div>
  {% endfor %}
  {% endmacro %}
  <div class="row" style="justify-content:space-between;align-items:center;gap:10px;margin-top:14px"><h3 style="margin:0">☁️ GitHub runs</h3>
  <div class="row" style="gap:8px;align-items:center"><span class="ev">{% if gh_loaded %}loaded {{gh_loaded|localdt}}{% else %}not loaded yet{% endif %}</span>
  <form method="post" action="/qa/load-github"><input type="hidden" name="channel" value="{{ch.id}}"><button class="ghost sm" type="submit">GitHub ka haal load karo</button></form></div></div>
  {{ r_list(gh_reports, 'github') }}
  <h3 style="margin-top:18px">💻 Is PC par</h3>
  {{ r_list(reports, 'local') }}
</div></body></html>"""


def register(app, *, current_channel, load_channels, page_style, start_job) -> None:
    @app.get("/qa")
    def qa_page():
        ch = current_channel()
        reports = video_qa.list_reports(ch.id, limit=60)
        from . import github_state

        gh_reports = []
        for row in github_state.rows("SELECT job_id, video_id, verdict, decision, decided_at, report_json FROM qa_reports "
                                     "WHERE channel = ? ORDER BY created_at DESC LIMIT 60", (ch.id,)):
            try:
                report = json.loads(row.pop("report_json"))
            except Exception:
                continue
            report.update(row)
            gh_reports.append(report)
        return render_template_string(QA_PAGE, ch=ch, channels=load_channels(), reports=reports, style=page_style(),
                                      gh_reports=gh_reports, gh_loaded=github_state.loaded_at())

    @app.post("/qa/load-github")
    def qa_load_github():
        from . import github_state

        ch = current_channel()
        try:
            flash(github_state.refresh(), "ok")
        except Exception as exc:
            flash(f"Not loaded: {exc}", "error")
        return redirect(url_for("qa_page", channel=ch.id))

    @app.post("/qa/decide")
    def qa_decide():
        ch = current_channel()
        video_id = int(request.form.get("id") or 0)
        approve = request.form.get("decision") == "approve"
        try:
            decision = video_qa.decide(video_id, approve)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("qa_page", channel=ch.id))
        if decision == "approved":
            def job():
                from .pending_uploads import upload_one
                from .social_publish import auto_publish_video

                result = upload_one(video_id, bypass_safety_cap=True)
                if "not uploaded" in result or ": failed" in result.lower():
                    raise RuntimeError(result)
                try:
                    for message in auto_publish_video(video_id, ch.id):
                        print(f"[social] {message}")
                except Exception as exc:
                    print(f"[social] automatic publish skipped: {exc}")
                return result

            start_job(f"[{ch.id}] Approved video #{video_id}: upload", job)
            flash("Approved. The video is uploading now.", "ok")
        else:
            flash("Rejected. The video will never be published.", "ok")
        return redirect(url_for("qa_page", channel=ch.id))
