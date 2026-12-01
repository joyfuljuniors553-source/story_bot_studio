"""Dashboard tab "Thumbnail Studio": design, redraw with your words, set on YouTube."""
from __future__ import annotations

import re

from flask import abort, flash, jsonify, redirect, render_template_string, request, send_file, url_for

from . import thumbnail_studio as studio

GRID = """<div class="grid">{% for c in cards %}<div class="card cardbox {{'tall' if c.tall else ''}}">
<img src="/studio/card/{{ch.id}}/{{video_id}}/{{c.id}}.jpg?v={{c.made_at}}" alt="">
<div class="ev">{{c.width}}x{{c.height}} · <span class="{{'ok' if c.check=='ok' else 'bad'}}">{{'check ok' if c.check=='ok' else c.check}}</span>{% if c.direction %} · “{{c.direction}}”{% endif %}{% if c.redrawn_from %} · redrawn{% endif %}</div>
{% if c.fields %}<form method="post" action="/studio/redraw" style="margin-top:6px"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{video_id}}"><input type="hidden" name="card" value="{{c.id}}">
{% for k, v in c.fields.items() %}<label class="field" style="display:block">{{k}} <input type="text" name="f_{{k}}" value="{{v}}" maxlength="80"></label>{% endfor %}
<button class="ghost sm" type="submit">Redraw with my text</button></form>{% endif %}
<form method="post" action="/studio/set" style="margin-top:6px" onsubmit="return confirm('Set this card on YouTube?')"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{video_id}}"><input type="hidden" name="card" value="{{c.id}}">
<button class="green sm" type="submit" {{'disabled' if c.check!='ok' else ''}}>Set on YouTube</button></form>
</div>{% else %}<div class="ev">No cards yet for this video.</div>{% endfor %}</div>"""

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Thumbnail Studio · {{ch.name}}</title>{{ style|safe }}
<style>.grid{display:flex;flex-wrap:wrap;gap:16px}.cardbox{width:300px;padding:10px}.cardbox img{width:100%;border-radius:8px;display:block}
.cardbox.tall img{width:60%;margin:auto}.ev{color:#9aa3c0;font-size:12px}.bad{color:#ff8b8b}.ok{color:#7ee2a8}
.vlist{display:flex;flex-wrap:wrap;gap:10px}.vlist a{width:170px;font-size:12px;text-decoration:none;color:inherit}.vlist img{width:170px;border-radius:6px}</style>
</head><body><div class="wrap">{{ nav_sidebar(ch.id, "studio")|safe }}
<div class="tabs">{% for c in channels %}<a class="tab {{'active' if c.id==ch.id else ''}}" href="/studio?channel={{c.id}}">{{c.name}}</a>{% endfor %}</div>
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
<h2>Thumbnail Studio · {{ch.name}}</h2>
<div class="card" style="padding:14px 16px;margin:12px 0">
<form method="get" action="/studio" class="row" style="gap:8px"><input type="hidden" name="channel" value="{{ch.id}}">
<input type="text" name="video" value="{{video_id or ''}}" placeholder="YouTube video id or link" style="min-width:320px"><button class="ghost sm" type="submit">Open</button></form>
{% if uploads %}<div class="vlist" style="margin-top:10px">{% for v in uploads %}<a href="/studio?channel={{ch.id}}&video={{v.id}}"><img src="https://i.ytimg.com/vi/{{v.id}}/mqdefault.jpg" alt=""><div>{{v.title[:60]}}</div><div class="ev">{{'Short' if v.short else 'Long'}} · {{v.views}} views</div></a>{% endfor %}</div>{% endif %}
</div>
{% if not video_id %}
<div class="card" style="padding:14px 16px;margin:12px 0">
<div class="row" style="justify-content:space-between;align-items:center;gap:10px"><div><strong>Thumbnail health</strong>
<div class="ev">Automatic · the Guardian checks after every daily run and fixes up to 3 a day{% if health_checked %} · last check {{health_checked|localdt}}{% endif %}</div></div>
<div class="row" style="gap:8px"><form method="post" action="/studio/health-check"><input type="hidden" name="channel" value="{{ch.id}}"><button class="ghost sm" type="submit">Check now</button></form>
<form method="post" action="/studio/fix-all" onsubmit="return confirm('Fix every problem on YouTube now?')"><input type="hidden" name="channel" value="{{ch.id}}"><button class="green sm" type="submit">Fix all</button></form></div></div>
{% if health %}<table class="s-t" style="width:100%;border-collapse:collapse;font-size:13px;margin-top:8px">
{% for h in health %}<tr style="border-top:1px solid var(--line,#283048)"><td style="padding:6px"><img src="https://i.ytimg.com/vi/{{h.video_id}}/mqdefault.jpg" alt="" style="width:120px;border-radius:6px"></td>
<td style="padding:6px">{{h.title[:70]}}<div class="ev">{{'Short' if h.short else 'Long'}} · {{h.note}}</div></td><td style="padding:6px;white-space:nowrap">{{h.label}}</td>
<td style="padding:6px">{% if h.problem %}<form method="post" action="/studio/fix"><input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{h.video_id}}"><button class="ghost sm" type="submit">Fix</button></form>{% endif %}</td></tr>{% endfor %}
</table>{% else %}<div class="ev">Not checked yet.</div>{% endif %}
</div>
{% endif %}
{% if video_id %}
<div class="card" style="padding:14px 16px;margin:12px 0"><strong>Design cards</strong>
<form method="post" action="/studio/design" class="row" style="gap:8px;flex-wrap:wrap;margin-top:8px">
<input type="hidden" name="channel" value="{{ch.id}}"><input type="hidden" name="video" value="{{video_id}}">
<select name="count"><option>1</option><option>2</option><option>3</option></select>
<input type="text" name="direction" placeholder="Optional direction, e.g. darker, ask a question" style="min-width:320px">
<button class="green sm" type="submit">Design in {{ch.name}}'s style</button></form>
<div class="ev">A Short gets 9:16 cards, a long video 16:9. A card without a picture is never made.</div></div>
<div id="studio-progress" class="ev" style="margin:8px 0"></div>
<div id="studio-grid">{{ grid|safe }}</div>
{% endif %}
<script>
const progress = document.getElementById('studio-progress');
async function refreshGrid(){
  const u = new URL(location.href); u.pathname = '/studio/grid';
  const r = await fetch(u, {headers:{'X-Requested-With':'fetch'}});
  const grid = document.getElementById('studio-grid'); if (grid && r.ok) grid.innerHTML = await r.text();
}
async function watchJob(id, label){
  for (let i = 0; i < 200; i++) {
    const r = await fetch('/studio/job/' + encodeURIComponent(id), {headers:{'X-Requested-With':'fetch'}});
    const j = await r.json();
    progress.textContent = label + ' · ' + j.status + (j.detail ? ' · ' + j.detail : '');
    if (j.status === 'done' || j.status === 'error') { await refreshGrid(); return; }
    await new Promise(ok => setTimeout(ok, 3000));
  }
}
document.addEventListener('submit', async (e) => {
  const form = e.target;
  const kind = form.getAttribute('action');
  if (kind !== '/studio/design' && kind !== '/studio/redraw') return;
  e.preventDefault();
  progress.textContent = kind === '/studio/design' ? 'Designing…' : 'Redrawing…';
  const r = await fetch(kind, {method:'POST', body:new FormData(form), headers:{'X-Requested-With':'fetch'}});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { progress.textContent = 'Not done: ' + (j.error || r.status); return; }
  if (j.job) { watchJob(j.job, 'Designing'); } else { progress.textContent = j.message || 'Done'; await refreshGrid(); }
});
</script>
</div></body></html>"""


def _video_id(raw: str) -> str:
    raw = (raw or "").strip()
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", raw)
    return match.group(1) if match else re.sub(r"[^\w-]", "", raw)[:20]


def _wants_json() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def register(app, *, current_channel, load_channels, page_style, start_job, jobs=None) -> None:
    jobs = jobs if jobs is not None else {}

    def _grid(ch, video_id) -> str:
        return render_template_string(GRID, ch=ch, video_id=video_id, cards=studio.cards(ch.id, video_id))

    @app.get("/studio/grid")
    def studio_grid():
        ch = current_channel()
        return _grid(ch, _video_id(request.args.get("video", "")))

    @app.get("/studio/job/<job_id>")
    def studio_job(job_id):
        job = jobs.get(job_id) or {}
        return jsonify({"status": job.get("status", "unknown"), "detail": str(job.get("detail") or "")[:200]})

    @app.get("/studio")
    def studio_page():
        ch = current_channel()
        video_id = _video_id(request.args.get("video", "")) or None
        uploads = []
        if not video_id:
            try:
                from .seo_expert import latest_uploads

                uploads = latest_uploads(ch, 24)
            except Exception as exc:
                flash(f"Uploads could not be read: {exc}", "error")
        from . import thumbnail_health

        health = thumbnail_health.health(ch.id) if not video_id else []
        return render_template_string(PAGE, style=page_style(), ch=ch, channels=load_channels(), video_id=video_id,
                                      uploads=uploads, grid=_grid(ch, video_id) if video_id else "",
                                      health=health, health_checked=max((h["checked_at"] for h in health), default=None))

    @app.post("/studio/health-check")
    def studio_health_check():
        from . import thumbnail_health

        ch = current_channel()
        start_job(f"[{ch.id}] Thumbnail health check", lambda: str(thumbnail_health.check_channel(ch)))
        flash("Checking what YouTube shows for each video. Refresh in a minute.", "ok")
        return redirect(url_for("studio_page", channel=ch.id))

    @app.post("/studio/fix-all")
    def studio_fix_all():
        from . import thumbnail_health

        ch = current_channel()
        start_job(f"[{ch.id}] Fix all thumbnails", lambda: " | ".join(thumbnail_health.fix_all(ch)))
        flash("Fixing every thumbnail problem. Refresh in a few minutes.", "ok")
        return redirect(url_for("studio_page", channel=ch.id))

    @app.post("/studio/fix")
    def studio_fix():
        from . import thumbnail_health

        ch = current_channel()
        video_id = _video_id(request.form.get("video", ""))
        start_job(f"[{ch.id}] Fix thumbnail {video_id}", lambda: thumbnail_health.fix(ch, video_id))
        flash("Fixing this thumbnail. Refresh in a minute.", "ok")
        return redirect(url_for("studio_page", channel=ch.id))

    @app.get("/studio/card/<channel_id>/<video_id>/<card_id>.jpg")
    def studio_card(channel_id, video_id, card_id):
        if not all(re.fullmatch(r"[\w-]{1,40}", x) for x in (channel_id, video_id, card_id)):
            abort(404)
        path = studio._root(channel_id, video_id) / card_id / "card.jpg"
        if not path.is_file():
            abort(404)
        return send_file(path, mimetype="image/jpeg")

    @app.post("/studio/design")
    def studio_design():
        ch = current_channel()
        video_id = _video_id(request.form.get("video", ""))
        count = int(request.form.get("count", "1") or 1)
        direction = request.form.get("direction", "")

        def job():
            made = studio.design(ch, video_id, count, direction)
            return f"{len(made)} card(s) designed for {video_id}"

        job_id = start_job(f"[{ch.id}] Thumbnail Studio: design {count} for {video_id}", job)
        if _wants_json():
            return jsonify({"job": job_id})
        flash("Designing. Refresh in a minute to see the cards.", "ok")
        return redirect(url_for("studio_page", channel=ch.id, video=video_id))

    @app.post("/studio/redraw")
    def studio_redraw():
        ch = current_channel()
        video_id = _video_id(request.form.get("video", ""))
        fields = {k[2:]: v for k, v in request.form.items() if k.startswith("f_")}
        try:
            studio.redraw(ch, video_id, request.form.get("card", ""), fields)
            if _wants_json():
                return jsonify({"message": "Redrawn with your text on the same picture."})
            flash("Redrawn with your text on the same picture.", "ok")
        except Exception as exc:
            if _wants_json():
                return jsonify({"error": str(exc)}), 400
            flash(f"Not redrawn: {exc}", "error")
        return redirect(url_for("studio_page", channel=ch.id, video=video_id))

    @app.post("/studio/set")
    def studio_set():
        ch = current_channel()
        video_id = _video_id(request.form.get("video", ""))
        try:
            studio.set_on_youtube(ch, video_id, request.form.get("card", ""))
            flash("Set on YouTube. The bot checks later that YouTube really shows it.", "ok")
        except Exception as exc:
            flash(f"Not set: {exc}", "error")
        return redirect(url_for("studio_page", channel=ch.id, video=video_id))
