"""Dashboard tab "Guardian": waiting decisions first, then open findings, resolved ones folded.

Two parts, as in the other bot: what the GitHub runs found (they do the daily
work; their database is loaded from the bot-state branch, decisions there go
through Telegram) and what the Guardian found on this PC.
"""
from __future__ import annotations

from flask import flash, redirect, render_template_string, request, url_for

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Guardian</title>{{ style|safe }}
<style>.st-row{display:flex;gap:12px;align-items:flex-start;padding:9px 0;border-top:1px solid var(--line,#283048)}
.st-badge{font-size:12px;white-space:nowrap;padding:2px 8px;border-radius:999px;background:#1d2236}
.st-badge.crit{background:#4a1416;color:#ff9a9a}.st-badge.warn{background:#3a2412;color:#ffb27a}</style></head>
<body><div class="wrap">{{ nav_sidebar(ch.id, "guardian")|safe }}
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
{% macro g_block(findings, actions, where) %}
{% set waiting = actions|selectattr('status', 'equalto', 'pending')|list %}
{% if waiting %}<div class="card" style="margin:10px 0;padding:12px 16px;border-color:var(--warn)"><b>🙋 Aap ka faisla chahiye ({{waiting|length}})</b>
  {% for a in waiting %}<div class="st-row"><div style="flex:1;white-space:pre-line">{{a.channel}} · {{a.summary}}</div>
    {% if where == 'local' %}<form method="post" action="/guardian/decide" class="row" style="gap:6px"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="id" value="{{a.id}}">
      <button class="green sm" name="decision" value="approve">Approve</button><button class="ghost sm" name="decision" value="reject">Reject</button></form>
    {% else %}<span class="muted" style="font-size:12px">Telegram par Approve / Reject</span>{% endif %}</div>{% endfor %}</div>{% endif %}
{% set open = findings|selectattr('status', 'equalto', 'open')|list %}
<div class="card" style="margin:10px 0;padding:12px 16px">
  {% for f in open %}<div class="st-row">
    <span class="st-badge {{ 'crit' if f.severity == 'critical' else ('warn' if f.severity == 'warn' else '') }}">{{ {'critical':'🔴 critical','warn':'🟠 dhyan','info':'ℹ️ khabar'}.get(f.severity, f.severity) }}</span>
    <div style="flex:1;min-width:0"><b>{{f.channel}} · {{f.title}}</b>{% if f.detail %}<div class="muted" style="font-size:12px">{{f.detail[:200]}}</div>{% endif %}
      {% if f.done %}<div style="font-size:12px;color:var(--ok)">✔ {{f.done[:160]}}</div>{% endif %}</div>
    <span class="muted" style="font-size:12px">{{(f.last_seen or '')[:16].replace('T',' ')}}</span></div>
  {% else %}<div class="muted">{{ '✅ Sab theek. Koi khula masla nahi.' if findings or where == 'local' else 'Abhi koi data nahi.' }}</div>{% endfor %}
  {% set closed = findings|selectattr('status', 'equalto', 'resolved')|list %}
  {% if closed %}<details style="margin-top:8px"><summary>Hal ho chuke ({{closed|length}})</summary>{% for f in closed %}<div class="muted" style="font-size:12px;padding:3px 0">✓ {{f.channel}} · {{f.title[:90]}}</div>{% endfor %}</details>{% endif %}
</div>
{% set done_actions = actions|rejectattr('status', 'equalto', 'pending')|list %}
{% if done_actions %}<details class="card" style="padding:12px 16px"><summary>Pichhle faisle ({{done_actions|length}})</summary>{% for a in done_actions %}<div class="muted" style="font-size:12px;padding:3px 0">#{{a.id}} {{a.channel}} · {{a.kind}} · {{a.status}} · {{a.result}}</div>{% endfor %}</details>{% endif %}
{% endmacro %}
<div class="row" style="justify-content:space-between;align-items:center;gap:12px">
  <div><h2 style="margin:0">🛡 Channel Guardian</h2><div class="muted">Automatic · har daily run ke baad har channel par nazar{% if not on %} · <b>OFF</b> (GUARDIAN=off){% endif %}</div></div>
</div>
<div class="row" style="justify-content:space-between;align-items:center;gap:10px;margin-top:16px">
  <h3 style="margin:0">☁️ GitHub runs (roz ka asal kaam)</h3>
  <div class="row" style="gap:8px;align-items:center"><span class="muted" style="font-size:12px">{% if gh_loaded %}loaded {{gh_loaded|localdt}}{% else %}not loaded yet{% endif %}</span>
  <form method="post" action="/guardian/load-github"><input type="hidden" name="channel" value="{{ch.id}}"><button class="ghost sm" type="submit">GitHub ka haal load karo</button></form></div>
</div>
{{ g_block(gh_findings, gh_actions, 'github') }}
<div class="row" style="justify-content:space-between;align-items:center;gap:10px;margin-top:16px">
  <h3 style="margin:0">💻 Is PC par{% if last_run %} <span class="muted" style="font-size:12px;font-weight:400">· last run {{last_run|localdt}}</span>{% endif %}</h3>
  <form method="post" action="/guardian/run"><input type="hidden" name="channel" value="{{ch.id}}"><button class="green sm" type="submit">Check now</button></form>
</div>
{{ g_block(findings, actions, 'local') }}
</div></body></html>"""

_FINDINGS_SQL = """SELECT * FROM guardian_findings ORDER BY (status = 'open') DESC,
    CASE severity WHEN 'critical' THEN 0 WHEN 'warn' THEN 1 ELSE 2 END, last_seen DESC LIMIT 60"""
_ACTIONS_SQL = "SELECT * FROM guardian_actions ORDER BY (status = 'pending') DESC, id DESC LIMIT 30"


def register(app, *, current_channel, page_style, start_job) -> None:
    @app.get("/guardian")
    def guardian_page():
        from src import github_state, guardian

        ch = current_channel()
        conn = guardian._conn()
        try:
            row = conn.execute("SELECT v FROM guardian_meta WHERE k = 'last_run'").fetchone()
        finally:
            conn.close()
        return render_template_string(
            PAGE, style=page_style(), ch=ch, findings=guardian.findings(), actions=guardian.pending_actions(),
            last_run=row["v"] if row else None, on=guardian.enabled(),
            gh_findings=github_state.rows(_FINDINGS_SQL), gh_actions=github_state.rows(_ACTIONS_SQL),
            gh_loaded=github_state.loaded_at())

    @app.post("/guardian/load-github")
    def guardian_load_github():
        from src import github_state

        ch = current_channel()
        try:
            flash(github_state.refresh(), "ok")
        except Exception as exc:
            flash(f"Not loaded: {exc}", "error")
        return redirect(url_for("guardian_page", channel=ch.id))

    @app.post("/guardian/run")
    def guardian_run_route():
        from src import guardian

        ch = current_channel()
        start_job("[all] Channel Guardian", lambda: " | ".join(guardian.run())[:900])
        flash("Guardian is looking at every channel; refresh this page when the job is done.", "ok")
        return redirect(url_for("guardian_page", channel=ch.id))

    @app.post("/guardian/decide")
    def guardian_decide_route():
        from src import guardian

        ch = current_channel()
        action_id = request.form.get("id", "")
        decision = request.form.get("decision", "")
        if action_id.isdigit() and decision in ("approve", "reject"):
            flash(guardian.decide(int(action_id), decision, who="dashboard"), "ok")
        return redirect(url_for("guardian_page", channel=ch.id))
