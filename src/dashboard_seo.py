"""Dashboard tab "SEO Expert", per channel: audit, per-video optimisation, change log."""
from __future__ import annotations

from flask import flash, redirect, render_template_string, request, url_for

from . import seo_expert, topic_ideas

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SEO Expert · {{ch.name}}</title>{{ style|safe }}
<style>.s-card{margin:14px 0;padding:14px 16px}.s-t{width:100%;border-collapse:collapse;font-size:13px}
.s-t td,.s-t th{border-top:1px solid var(--line,#283048);padding:6px 8px;text-align:left;vertical-align:top}
.ev{color:#9aa3c0;font-size:12px}.score{font-size:34px;font-weight:800}.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;background:#1d2236}
.better{background:#123524;color:#7ee2a8}.worse{background:#331617;color:#ff8b8b}.same{background:#1d2236}
textarea{width:100%;min-height:160px;background:#12162a;color:inherit;border:1px solid var(--line,#283048);border-radius:8px;padding:8px}</style>
</head><body><div class="wrap">{{ nav_sidebar(ch.id, "seo")|safe }}
<div class="tabs">{% for c in channels %}<a class="tab {{'active' if c.id==ch.id else ''}}" href="/seo?channel={{c.id}}">{{c.name}}</a>{% endfor %}</div>
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
<h2>SEO Expert · {{ch.name}}</h2>

{% if suggestion %}
<div class="card s-card"><strong>Optimise: {{suggestion.current.title}}</strong>
<div class="ev">{{suggestion.views}} views · {{suggestion.views_per_day}}/day · keyword: <b>{{suggestion.primary_keyword}}</b> · made {{suggestion.created_at|localdt}}</div>
<form method="post" action="/seo/apply">
<input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{suggestion.video_id}}">
<p><label class="chk"><input type="checkbox" name="do_title"> <b>Title</b></label></p>
{% for t in suggestion.titles %}<label class="chk" style="display:block"><input type="radio" name="title" value="{{t}}" {{'checked' if loop.first else ''}}> {{t}} <span class="ev">({{t|length}})</span></label>{% endfor %}
<div class="ev">Now: {{suggestion.current.title}}</div>
<p><label class="chk"><input type="checkbox" name="do_description"> <b>Description</b></label> <span class="ev">source and credit lines are kept; filler sentences removed</span></p>
<textarea readonly>{{suggestion.description}}</textarea>
<p><label class="chk"><input type="checkbox" name="do_tags"> <b>Tags</b> ({{suggestion.tags|length}}, {{suggestion.tags|join(', ')|length}} chars)</label></p>
<div class="ev">{{suggestion.tags|join(', ')}}</div>
<p><label class="chk"><input type="checkbox" name="do_hashtags"> <b>Hashtags</b></label> {{suggestion.hashtags|join(' ')}}</p>
{% if suggestion.reasoning %}<div class="ev">Why: {{suggestion.reasoning}}</div>{% endif %}
{% for n in suggestion.notes %}<div class="ev">Note: {{n}}</div>{% endfor %}
{% for g in suggestion.data_gaps %}<div class="ev">Missing data: {{g}}</div>{% endfor %}
<p><button class="green" type="submit" onclick="return confirm('Change the ticked parts on YouTube now?')">Apply ticked parts on YouTube</button>
<a class="tab" href="/seo?channel={{ch.id}}">Close</a></p></form></div>
{% endif %}

<div class="card s-card">
<div class="row" style="justify-content:space-between;align-items:center"><div><strong>Channel audit</strong>
<div class="ev"><span class="pill same">Automatic</span> weekly, and a new topic goes to the topic bank every day{% if audit %} · last {{audit.created_at|localdt}}{% endif %}</div></div>
<form method="post" action="/seo/audit"><input type="hidden" name="channel" value="{{ch.id}}"><button class="ghost sm" type="submit">now</button></form></div>
{% if audit %}
<div class="row" style="gap:18px;align-items:center"><div class="score">{{audit.score}}</div><div>{{audit.summary}}<div class="ev">{{audit.created_at|localdt}}</div></div></div>
<h4>Strengths</h4><table class="s-t">{% for s in audit.strengths %}<tr><td>{{s.point}}</td><td class="ev">{{s.evidence}}</td></tr>{% endfor %}</table>
<h4>Problems</h4><table class="s-t"><tr><th>Problem</th><th>Evidence</th><th>Fix</th></tr>{% for p in audit.problems %}<tr><td>{{p.problem}}</td><td class="ev">{{p.evidence}}</td><td>{{p.fix}}</td></tr>{% endfor %}</table>
<h4>Keywords</h4><table class="s-t">{% for k in audit.keywords %}<tr><td>{{k.keyword}}</td><td><span class="pill">{{k.intent}}</span></td><td class="ev">{{k.evidence}}</td></tr>{% endfor %}</table>
<h4>Title formulas</h4><table class="s-t">{% for f in audit.title_formulas %}<tr><td>{{f.formula}}</td><td>{{f.example}}</td><td class="ev">{{f.why}}</td></tr>{% endfor %}</table>
<h4>Next topics</h4><table class="s-t">{% for t in audit.next_topics %}<tr><td><b>{{t.title}}</b><div class="ev">Hook: {{t.hook}}</div></td><td class="ev">{{t.why}}</td>
<td><form method="post" action="/seo/add-topic"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="title" value="{{t.title}}"><input type="hidden" name="hook" value="{{t.hook}}">
<button class="ghost sm" type="submit" {{'disabled' if t.title in waiting else ''}}>{{'In topic bank' if t.title in waiting else 'Add to topic bank'}}</button></form></td></tr>{% endfor %}</table>
{% for d in audit.dropped_topics or [] %}<div class="ev">Topic dropped by the fact check: {{d}}</div>{% endfor %}
{% if audit.data_gaps %}<h4>Missing data</h4>{% for g in audit.data_gaps %}<div class="ev">• {{g}}</div>{% endfor %}{% endif %}
{% else %}<div class="ev">No audit yet.</div>{% endif %}
</div>

<div class="card s-card">
<div class="row" style="justify-content:space-between;align-items:center"><strong>Competitor hooks</strong>
<form method="post" action="/seo/hooks"><input type="hidden" name="channel" value="{{ch.id}}"><button class="ghost sm" type="submit">now</button></form></div>
{% if hooks %}<div class="ev">{{hooks.videos_studied or 0}} competitor videos from the last 30 days · {{hooks.created_at|localdt}}</div>
<h4>Hook patterns</h4><table class="s-t">{% for h in hooks.hook_patterns or [] %}<tr><td>{{h.pattern}}</td><td class="ev">{{h.example_from}}</td><td>{{h.why_it_works}}</td></tr>{% endfor %}</table>
<h4>Title formulas</h4><table class="s-t">{% for f in hooks.title_formulas or [] %}<tr><td>{{f.formula}}</td><td class="ev">{{f.why}}</td></tr>{% endfor %}</table>
<h4>Thumbnail text styles</h4><table class="s-t">{% for t in hooks.thumbnail_text_styles or [] %}<tr><td>{{t.style}}</td><td class="ev">{{t.seen_on}}</td></tr>{% endfor %}</table>
<h4>Gaps nobody covers</h4><table class="s-t">{% for g in hooks.gaps or [] %}<tr><td>{{g.gap}}</td><td class="ev">{{g.evidence}}</td></tr>{% endfor %}</table>
<h4>What underperforms</h4><table class="s-t">{% for u in hooks.underperforms or [] %}<tr><td>{{u.what}}</td><td class="ev">{{u.evidence}}</td></tr>{% endfor %}</table>
<h4>Original hooks for {{ch.name}}</h4><table class="s-t">{% for h in hooks.our_hooks or [] %}<tr><td><b>{{h.title}}</b><div class="ev">Hook: {{h.hook}}</div><div class="ev">Subject: {{h.subject}}</div></td><td class="ev">{{h.why}}</td>
<td><form method="post" action="/seo/add-topic"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="title" value="{{h.title}}"><input type="hidden" name="hook" value="{{h.hook}}"><input type="hidden" name="subject" value="{{h.subject}}"><input type="hidden" name="source" value="competitor hooks">
<button class="ghost sm" type="submit" {{'disabled' if h.title in waiting else ''}}>{{'In topic bank' if h.title in waiting else 'Add to topic bank'}}</button></form></td></tr>{% endfor %}</table>
{% for d in hooks.dropped or [] %}<div class="ev">Dropped: {{d}}</div>{% endfor %}
{% for g in hooks.data_gaps or [] %}<div class="ev">Missing data: {{g}}</div>{% endfor %}
{% else %}<div class="ev">No analysis yet.</div>{% endif %}</div>

<div class="card s-card"><strong>Optimise a video</strong>
<form method="post" action="/seo/optimise" class="row" style="gap:8px;margin-top:8px"><input type="hidden" name="channel" value="{{ch.id}}">
<input type="text" name="video" placeholder="YouTube video id or link" required style="min-width:320px"><button class="green sm" type="submit">Suggest</button></form>
<div class="ev">Nothing changes on YouTube until you tick parts and press Apply.</div></div>

<div class="card s-card"><strong>Applied changes</strong> <span class="ev">views per day in the 7 days after vs before (whole life before the change)</span>
{% if changes %}<table class="s-t"><tr><th>Video</th><th>Changed</th><th>When</th><th>Before /day</th><th>After /day</th><th>Result</th></tr>
{% for c in changes %}<tr><td>{{c.title_after}}{% if c.title_before and c.title_before != c.title_after %}<div class="ev">was: {{c.title_before}}</div>{% endif %}</td><td>{{c.parts}} <span class="ev">({{c.source}})</span></td>
<td>{{c.applied_at|localdt}}</td><td>{{'%.1f'|format(c.per_day_before or 0)}}</td><td>{{'%.1f'|format(c.per_day_after) if c.per_day_after is not none else 'in 7 days'}}</td>
<td>{% if c.outcome %}<span class="pill {{c.outcome}}">{{c.outcome}}</span>{% endif %}</td></tr>{% endfor %}</table>{% else %}<div class="ev">No changes applied yet.</div>{% endif %}
<form method="post" action="/seo/autopilot" style="margin-top:10px" onsubmit="return confirm('Run the autopilot on this channel now? It changes videos on YouTube.')"><input type="hidden" name="channel" value="{{ch.id}}">
<span class="pill same">Automatic</span> <span class="ev">daily autopilot: {{autopilot_mode}}{% if log %} · last: {{log[0][:16]}}{% endif %}</span> <button class="ghost sm" type="submit">now</button></form>
{% if log %}<h4>Autopilot log</h4>{% for line in log %}<div class="ev">{{line}}</div>{% endfor %}{% endif %}
</div></div></body></html>"""


def _video_id(raw: str) -> str:
    import re

    raw = (raw or "").strip()
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", raw)
    return match.group(1) if match else raw


def _hooks(channel_id: str):
    from .competitor_hooks import latest

    return latest(channel_id)


def _mode() -> str:
    from .autopilot import mode

    return mode()


def register(app, *, current_channel, load_channels, page_style, start_job, autopilot_log=None) -> None:
    @app.get("/seo")
    def seo_page():
        ch = current_channel()
        video = request.args.get("video")
        suggestion = seo_expert.get_suggestion(ch.id, video) if video else None
        waiting = {i["title"] for i in topic_ideas.list_ideas(ch.id, "waiting")}
        return render_template_string(
            PAGE, style=page_style(), ch=ch, channels=load_channels(), audit=seo_expert.latest_audit(ch.id),
            suggestion=suggestion, changes=seo_expert.changes(ch.id), waiting=waiting, hooks=_hooks(ch.id),
            log=(autopilot_log(ch.id) if autopilot_log else []), autopilot_mode=_mode())

    @app.post("/seo/audit")
    def seo_audit():
        ch = current_channel()

        def job():
            result = seo_expert.run_audit(ch)
            try:
                seo_expert.measure_due(ch)
            except Exception as exc:
                print(f"[seo] measuring skipped: {exc}")
            return f"SEO audit done: score {result.get('score')}"

        start_job(f"[{ch.id}] SEO audit", job)
        flash("Auditing the channel on its real data. Refresh in a minute or two.", "ok")
        return redirect(url_for("seo_page", channel=ch.id))

    @app.post("/seo/optimise")
    def seo_optimise():
        ch = current_channel()
        video = _video_id(request.form.get("video", ""))

        def job():
            seo_expert.save_suggestion(ch.id, seo_expert.optimise_video(ch, video))
            return f"SEO suggestions ready for {video}"

        start_job(f"[{ch.id}] SEO suggestions for {video}", job)
        flash("Writing suggestions. Refresh shortly to see them.", "ok")
        return redirect(url_for("seo_page", channel=ch.id, video=video))

    @app.post("/seo/apply")
    def seo_apply():
        ch = current_channel()
        video = request.form.get("video", "")
        suggestion = seo_expert.get_suggestion(ch.id, video)
        if not suggestion:
            flash("No suggestion for this video.", "error")
            return redirect(url_for("seo_page", channel=ch.id))
        title = request.form.get("title") if request.form.get("do_title") else None
        if title and title not in suggestion["titles"]:
            flash("Pick one of the suggested titles.", "error")
            return redirect(url_for("seo_page", channel=ch.id, video=video))
        try:
            result = seo_expert.apply(ch, suggestion, title=title, description=bool(request.form.get("do_description")),
                                      tags=bool(request.form.get("do_tags")), hashtags=bool(request.form.get("do_hashtags")))
            flash(f"Changed on YouTube: {', '.join(result['applied'])}. Its effect is measured in 7 days.", "ok")
        except Exception as exc:
            flash(f"Not applied: {exc}", "error")
        return redirect(url_for("seo_page", channel=ch.id, video=video))

    @app.post("/seo/autopilot")
    def seo_autopilot():
        ch = current_channel()
        from . import autopilot

        if autopilot.mode() == "off":
            flash("The autopilot is off. Set AUTOPILOT=all (or seo / thumbnails) in .env and restart.", "error")
            return redirect(url_for("seo_page", channel=ch.id))
        start_job(f"[{ch.id}] Autopilot", lambda: "; ".join(autopilot.run_channel(ch)))
        flash("Autopilot running for this channel; its log appears below.", "ok")
        return redirect(url_for("seo_page", channel=ch.id))

    @app.post("/seo/hooks")
    def seo_hooks():
        ch = current_channel()

        def job():
            from .competitor_hooks import analyse

            result = analyse(ch)
            return f"Competitor hooks: {len(result.get('our_hooks') or [])} original hooks"

        start_job(f"[{ch.id}] Competitor hook analysis", job)
        flash("Studying competitors' best recent videos. Refresh in a minute.", "ok")
        return redirect(url_for("seo_page", channel=ch.id))

    @app.post("/seo/add-topic")
    def seo_add_topic():
        ch = current_channel()
        try:
            topic_ideas.add_idea(ch.id, request.form.get("title", ""), hook=request.form.get("hook", ""),
                                 subject=request.form.get("subject", ""),
                                 source=request.form.get("source", "seo")[:40])
            flash("Added to the topic bank: the daily run uses it before choosing a subject itself.", "ok")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for("seo_page", channel=ch.id))
