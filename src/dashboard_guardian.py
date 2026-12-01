"""Dashboard tab "Guardian": waiting decisions first, then open findings, resolved ones folded."""
from __future__ import annotations

from flask import flash, redirect, render_template_string, request, url_for

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Guardian</title>{{ style|safe }}
<style>.st-row{display:flex;gap:12px;align-items:flex-start;padding:9px 0;border-top:1px solid var(--line,#283048)}
.st-badge{font-size:12px;white-space:nowrap;padding:2px 8px;border-radius:999px;background:#1d2236}
.st-badge.crit{background:#4a1416;color:#ff9a9a}.st-badge.warn{background:#3a2412;color:#ffb27a}</style></head>
<body><div class="wrap">{{ nav_sidebar(ch.id, "guardian")|safe }}
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
<div class="row" style="justify-content:space-between;align-items:center;gap:12px">
  <div><h2 style="margin:0">🛡 Channel Guardian</h2><div class="muted">Automatic · har daily run ke baad har channel par nazar{% if last_run %} · last run {{last_run|localdt}}{% endif %}{% if not on %} · <b>OFF</b> (GUARDIAN=off){% endif %}</div></div>
  <form method="post" action="/guardian/run"><input type="hidden" name="channel" value="{{ch.id}}"><button class="green sm" type="submit">Check now</button></form>
</div>
{% set waiting = actions|selectattr('status', 'equalto', 'pending')|list %}
{% if waiting %}<div class="card" style="margin:14px 0;padding:12px 16px;border-color:var(--warn)"><b>🙋 Aap ka faisla chahiye ({{waiting|length}})</b>
  {% for a in waiting %}<div class="st-row"><div style="flex:1;white-space:pre-line">{{a.channel}} · {{a.summary}}</div>
    <form method="post" action="/guardian/decide" class="row" style="gap:6px"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="id" value="{{a.id}}">
      <button class="green sm" name="decision" value="approve">Approve</button><button class="ghost sm" name="decision" value="reject">Reject</button></form></div>{% endfor %}</div>{% endif %}
{% set open = findings|selectattr('status', 'equalto', 'open')|list %}
<div class="card" style="margin:14px 0;padding:12px 16px">
  {% for f in open %}<div class="st-row">
    <span class="st-badge {{ 'crit' if f.severity == 'critical' else ('warn' if f.severity == 'warn' else '') }}">{{ {'critical':'🔴 critical','warn':'🟠 dhyan','info':'ℹ️ khabar'}.get(f.severity, f.severity) }}</span>
    <div style="flex:1;min-width:0"><b>{{f.channel}} · {{f.title}}</b>{% if f.detail %}<div class="muted" style="font-size:12px">{{f.detail[:200]}}</div>{% endif %}
      {% if f.done %}<div style="font-size:12px;color:var(--ok)">✔ {{f.done[:160]}}</div>{% endif %}</div>
    <span class="muted" style="font-size:12px">{{f.last_seen[:16].replace('T',' ')}}</span></div>
  {% else %}<div class="muted">✅ Sab theek. Koi khula masla nahi.</div>{% endfor %}
  {% set closed = findings|selectattr('status', 'equalto', 'resolved')|list %}
  {% if closed %}<details style="margin-top:8px"><summary>Hal ho chuke ({{closed|length}})</summary>{% for f in closed %}<div class="muted" style="font-size:12px;padding:3px 0">✓ {{f.channel}} · {{f.title[:90]}}</div>{% endfor %}</details>{% endif %}
</div>
{% set done_actions = actions|rejectattr('status', 'equalto', 'pending')|list %}
{% if done_actions %}<details class="card" style="padding:12px 16px"><summary>Pichhle faisle ({{done_actions|length}})</summary>{% for a in done_actions %}<div class="muted" style="font-size:12px;padding:3px 0">#{{a.id}} {{a.channel}} · {{a.kind}} · {{a.status}} · {{a.result}}</div>{% endfor %}</details>{% endif %}
</div></body></html>"""


def register(app, *, current_channel, page_style, start_job) -> None:
    @app.get("/guardian")
    def guardian_page():
        from src import guardian

        ch = current_channel()
        conn = guardian._conn()
        try:
            row = conn.execute("SELECT v FROM guardian_meta WHERE k = 'last_run'").fetchone()
        finally:
            conn.close()
        return render_template_string(PAGE, style=page_style(), ch=ch, findings=guardian.findings(),
                                      actions=guardian.pending_actions(), last_run=row["v"] if row else None,
                                      on=guardian.enabled())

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
