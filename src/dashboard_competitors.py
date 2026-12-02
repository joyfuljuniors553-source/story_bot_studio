"""Dashboard tab "Competitors": their best recent videos, and why each one gets views."""
from __future__ import annotations

from flask import flash, redirect, render_template_string, request, url_for

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Competitors · {{ch.name}}</title>{{ style|safe }}
<style>.cv{display:flex;gap:14px;padding:12px 0;border-top:1px solid var(--line,#283048)}.cv img{width:200px;border-radius:8px;flex:0 0 auto}
.ev{color:#9aa3c0;font-size:12px}.an{margin-top:8px;padding:10px 12px;border-radius:10px;background:#14192d;font-size:13px}
.an h5{margin:8px 0 2px}</style></head>
<body><div class="wrap">{{ nav_sidebar(ch.id, "competitors")|safe }}
<div class="tabs">{% for c in channels %}<a class="tab {{'active' if c.id==ch.id else ''}}" href="/competitors?channel={{c.id}}">{{c.name}}</a>{% endfor %}</div>
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
<h2>🥊 Competitors · {{ch.name}}</h2>
<div class="ev"><span class="pill">Automatic</span> the daily run reads their new videos; a 5x hit is reported by the Guardian</div>
<div class="card" style="padding:6px 16px;margin-top:12px">
{% for v in videos %}<div class="cv"><a href="https://www.youtube.com/watch?v={{v.video_id}}" target="_blank" rel="noopener"><img src="{{v.thumb}}" alt=""></a>
<div style="flex:1;min-width:0"><b>{{v.title}}</b>
<div class="ev">{{v.competitor_name}} · {{v.views_text}} views · {{ '%.1f'|format(v.ratio or 0) }}x their usual · published {{v.published_at[:10]}} · {{'Short' if v.short else 'long video'}}</div>
{% set a = analyses.get(v.video_id) %}
{% if a %}<div class="an"><b>{{a.verdict}}</b> <span class="ev">({{ 'thumbnail read' if a.saw_thumbnail else 'thumbnail NOT read: judged from the title' }})</span>
<h5>Hook</h5>{{a.hook.promise if a.hook else ''}} <span class="ev">· {{a.hook.emotion if a.hook else ''}} · opening (inferred): {{a.hook.likely_opening if a.hook else ''}}</span>
{% if a.thumbnail %}<h5>Thumbnail</h5>Words: {{a.thumbnail.text_words}} · colours: {{a.thumbnail.colours}} · focus: {{a.thumbnail.focus}} · faces: {{'yes' if a.thumbnail.faces_present else 'no'}}<div class="ev">{{a.thumbnail.layout}}</div>{% endif %}
{% if a.seo %}<h5>SEO</h5>Keyword: {{a.seo.main_keyword}} · in title: {{(a.seo.keywords_in_title or [])|join(', ')}} · in first lines: {{(a.seo.keywords_in_first_lines or [])|join(', ')}}<div class="ev">{{a.seo.tags_strategy}}</div>{% endif %}
<h5>Length and timing</h5>{{a.length_and_timing}}
<h5>3 lessons</h5>{% for l in a.lessons or [] %}<div>• {{l}}</div>{% endfor %}
<h5>Ideas for {{ch.name}}</h5>{% for i in a.our_ideas or [] %}<div class="row" style="gap:8px;align-items:center;margin:4px 0"><div style="flex:1"><b>{{i.title}}</b><div class="ev">Hook: {{i.hook}} · subject: {{i.subject}}</div></div>
<form method="post" action="/competitors/idea"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="title" value="{{i.title}}"><input type="hidden" name="hook" value="{{i.hook}}"><input type="hidden" name="subject" value="{{i.subject}}"><button class="ghost sm" name="do" value="bank">Add to topic bank</button> <button class="green sm" name="do" value="make">Make video</button></form></div>{% else %}<div class="ev">No idea passed the checks.</div>{% endfor %}
{% for d in a.dropped or [] %}<div class="ev">Dropped: {{d}}</div>{% endfor %}
<div class="ev">Analysed {{a.created_at|localdt}}</div></div>
{% else %}<form method="post" action="/competitors/analyse" style="margin-top:6px"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{v.video_id}}"><button class="ghost sm" type="submit">Analyse</button></form>{% endif %}
</div></div>{% else %}<div class="ev" style="padding:12px 0">No competitor videos from the last 30 days.</div>{% endfor %}
</div></div></body></html>"""


def register(app, *, current_channel, load_channels, page_style, start_job) -> None:
    @app.get("/competitors")
    def competitors_page():
        from . import competitor_video
        from .competitors import overview

        ch = current_channel()
        videos = overview(ch.id, limit=120)["videos"]
        analyses = {vid: competitor_video.cached(ch.id, vid) for vid in competitor_video.analysed_ids(ch.id)}
        return render_template_string(PAGE, style=page_style(), ch=ch, channels=load_channels(), videos=videos,
                                      analyses=analyses)

    @app.post("/competitors/analyse")
    def competitors_analyse():
        from . import competitor_video

        ch = current_channel()
        video = request.form.get("video", "")
        start_job(f"[{ch.id}] Analyse competitor video {video}",
                  lambda: competitor_video.analyse(ch, video).get("verdict", "done"))
        flash("Analysing their video and thumbnail. Refresh in a minute.", "ok")
        return redirect(url_for("competitors_page", channel=ch.id))

    @app.post("/competitors/idea")
    def competitors_idea():
        from . import topic_ideas

        ch = current_channel()
        title, hook, subject = (request.form.get(k, "") for k in ("title", "hook", "subject"))
        if request.form.get("do") == "make":
            def job():
                from .genre_topics import generate_from_prompt
                from .lessons import load_lesson_for
                from .pipeline import run_pipeline

                key = generate_from_prompt(ch, subject or title, scenes=8)
                assets = run_pipeline(load_lesson_for(ch, key), upload=True, channel=ch)
                return f"Made video: {key} ({assets.job_id})"

            start_job(f"[{ch.id}] Video from competitor idea: {title[:40]}", job)
            flash("Making the video. It goes through Video QA like every video.", "ok")
        else:
            topic_ideas.add_idea(ch.id, title, subject=subject, hook=hook, source="competitor video")
            flash("Added to the topic bank.", "ok")
        return redirect(url_for("competitors_page", channel=ch.id))
