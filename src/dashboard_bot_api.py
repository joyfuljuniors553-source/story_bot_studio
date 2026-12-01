"""Dashboard tab "Bot API": keys for other bots, and the bots this one connects to."""
from __future__ import annotations

import ipaddress

from flask import abort, flash, jsonify, redirect, render_template_string, request, url_for

from . import bot_api

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bot API</title>{{ style|safe }}
<style>.k-table{width:100%;border-collapse:collapse;font-size:13px}.k-table td,.k-table th{border-top:1px solid var(--line,#283048);padding:7px 8px;text-align:left;vertical-align:top}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;background:#1d2236;margin:1px}.pill.bad{background:#331617;color:#ff8b8b}.pill.ok{background:#123524;color:#7ee2a8}
.chks{display:flex;flex-wrap:wrap;gap:6px 14px;margin:6px 0}</style></head><body><div class="wrap">{{ nav_sidebar(channels[0].id if channels else "", "bot-api")|safe }}
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}<div class="flash {{cat}}">{{m}}</div>{% endfor %}{% endwith %}
<h2>Bot API</h2>
<div class="muted">Other bots read and manage this bot at <code>{{base}}/api/v1</code> with <code>Authorization: Bearer &lt;key&gt;</code>. The contract is in <code>docs/BOT_API.md</code>.</div>

<div class="card" style="margin:14px 0;padding:14px 16px">
<strong>Create a key</strong>
<form method="post" action="/bot-api/keys">
  <label class="field">Name <input type="text" name="name" required maxlength="60" placeholder="e.g. Shorts helper bot"></label>
  <div class="chks"><label class="chk"><input type="checkbox" checked disabled> Read</label>
    <label class="chk"><input type="checkbox" name="write"> Write (make videos, add topics, change titles)</label></div>
  <div class="hint">Channels this key may use:</div>
  <div class="chks"><label class="chk"><input type="checkbox" name="all_channels" id="allch"> <b>All channels, new ones too</b></label>
    {% for c in channels %}<label class="chk"><input type="checkbox" name="channels" value="{{c.id}}" class="onech"> {{c.name}}</label>{% endfor %}</div>
  <button class="green" type="submit">Create key</button>
  <span class="hint">Use <b>Copy</b> in the list below to copy a key.</span>
</form></div>

<div class="card" style="margin:14px 0;padding:14px 16px"><strong>Keys</strong>
{% if not keys %}<div class="hint">No keys yet.</div>{% else %}
<table class="k-table"><tr><th>Name</th><th>Permissions</th><th>Channels</th><th>Created</th><th>Last used</th><th></th></tr>
{% for k in keys %}<tr><td>{{k.name}} {% if k.revoked_at %}<span class="pill bad">revoked</span>{% endif %}</td>
<td>{% for p in k.permissions %}<span class="pill">{{p}}</span>{% endfor %}</td>
<td>{% if k.all_channels %}<span class="pill ok">all, new ones too</span>{% else %}{% for c in k.channels %}<span class="pill">{{names.get(c, c)}}</span>{% endfor %}{% endif %}</td>
<td>{{k.created_at|localdt}}</td><td>{{k.last_used_at|localdt if k.last_used_at else '—'}}</td>
<td style="white-space:nowrap">{% if not k.revoked_at %}<button class="ghost sm" type="button" onclick="copyKey('{{k.id}}', this)">Copy</button>
<form method="post" action="/bot-api/keys/{{k.id}}/revoke" style="display:inline" onsubmit="return confirm('Revoke this key? Bots using it stop working.')"><button class="ghost sm" type="submit">Revoke</button></form>{% endif %}
<form method="post" action="/bot-api/keys/{{k.id}}/delete" style="display:inline" onsubmit="return confirm('Delete this key for good?')"><button class="ghost sm" type="submit">Delete</button></form></td></tr>{% endfor %}
</table>{% endif %}</div>

<div class="card" style="margin:14px 0;padding:14px 16px"><strong>Connected bots</strong>
<div class="hint">Bots this bot calls. Their keys stay on this computer.</div>
<form method="post" action="/bot-api/bots" class="row" style="gap:8px;flex-wrap:wrap;margin:8px 0">
  <input type="text" name="name" placeholder="Name" required maxlength="60">
  <input type="text" name="url" placeholder="https://other-bot.example.com" required>
  <input type="password" name="key" placeholder="Its API key" required autocomplete="new-password">
  <button class="green sm" type="submit">Add bot</button></form>
{% if bots %}<table class="k-table"><tr><th>Name</th><th>URL</th><th>Last test</th><th></th></tr>
{% for b in bots %}<tr><td>{{b.name}}</td><td>{{b.url}}</td>
<td>{% if b.last_test %}{% if b.last_test.ok %}<span class="pill ok">OK</span> {{b.last_test.index.name}} v{{b.last_test.index.version}} · {{b.last_test.status.channels}} channels{% else %}<span class="pill bad">failed</span> {{b.last_test.error or b.last_test.status}}{% endif %} <span class="hint">{{b.last_test.at|localdt}}</span>{% else %}—{% endif %}</td>
<td style="white-space:nowrap"><form method="post" action="/bot-api/bots/test" style="display:inline"><input type="hidden" name="name" value="{{b.name}}"><button class="ghost sm" type="submit">Test</button></form>
<form method="post" action="/bot-api/bots/remove" style="display:inline"><input type="hidden" name="name" value="{{b.name}}"><button class="ghost sm" type="submit">Remove</button></form></td></tr>{% endfor %}</table>{% endif %}
</div>
<script>
async function copyKey(id, btn){
  const r = await fetch('/bot-api/keys/' + id + '/reveal', {method:'POST', headers:{'X-Requested-With':'fetch'}});
  const j = await r.json();
  if (!r.ok) { alert(j.error || 'Could not copy'); return; }
  await navigator.clipboard.writeText(j.key);
  const t = btn.textContent; btn.textContent = 'Copied'; setTimeout(() => btn.textContent = t, 1500);
}
document.getElementById('allch').addEventListener('change', e => document.querySelectorAll('.onech').forEach(c => c.disabled = e.target.checked));
</script></div></body></html>"""


def _is_local(addr: str | None) -> bool:
    try:
        return ipaddress.ip_address((addr or "").split("%")[0]).is_loopback
    except ValueError:
        return False


def register(app, *, load_channels, page_style, start_job, jobs) -> None:
    app.register_blueprint(bot_api.create_blueprint(start_job, jobs))

    @app.before_request
    def _only_the_api_from_outside():
        # The dashboard has no login: from another machine only /api/v1 (which
        # checks its key) may be reached, whatever host the server listens on.
        if not _is_local(request.remote_addr) and not request.path.startswith("/api/v1"):
            abort(403)

    def _local_only():
        if not _is_local(request.remote_addr):
            abort(403)

    @app.get("/bot-api")
    def bot_api_page():
        _local_only()
        channels = load_channels()
        return render_template_string(PAGE, style=page_style(), channels=channels, keys=bot_api.list_keys(),
                                      names={c.id: c.name for c in channels}, bots=bot_api.list_bots(),
                                      base=request.host_url.rstrip("/"))

    @app.post("/bot-api/keys")
    def bot_api_create():
        _local_only()
        try:
            row = bot_api.create_key(request.form.get("name", ""),
                                     ["read", "write"] if request.form.get("write") else ["read"],
                                     request.form.getlist("channels"), bool(request.form.get("all_channels")))
            # The key itself never goes into the flash (it lives in the session cookie).
            flash(f"Key '{row['name']}' created. Press Copy to copy it.", "ok")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for("bot_api_page"))

    @app.post("/bot-api/keys/<key_id>/reveal")
    def bot_api_reveal(key_id):
        _local_only()
        # A custom header forces a CORS preflight, so another website cannot read a key.
        if request.headers.get("X-Requested-With") != "fetch":
            return jsonify({"error": "bad request"}), 400
        try:
            key = bot_api.reveal_key(key_id)
        except (LookupError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 404
        response = jsonify({"key": key})
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/bot-api/keys/<key_id>/revoke")
    def bot_api_revoke(key_id):
        _local_only()
        bot_api.revoke_key(key_id)
        flash("Key revoked. Requests with it now get 401.", "ok")
        return redirect(url_for("bot_api_page"))

    @app.post("/bot-api/keys/<key_id>/delete")
    def bot_api_delete(key_id):
        _local_only()
        bot_api.delete_key(key_id)
        flash("Key deleted.", "ok")
        return redirect(url_for("bot_api_page"))

    @app.post("/bot-api/bots")
    def bot_api_add_bot():
        _local_only()
        try:
            bot_api.add_bot(request.form.get("name", ""), request.form.get("url", ""), request.form.get("key", ""))
            flash("Bot added. Press Test to check the connection.", "ok")
        except ValueError as exc:
            flash(str(exc), "error")
        return redirect(url_for("bot_api_page"))

    @app.post("/bot-api/bots/test")
    def bot_api_test_bot():
        _local_only()
        result = bot_api.test_bot(request.form.get("name", ""))
        flash("Connection works." if result.get("ok") else f"Test failed: {result.get('error') or result}",
              "ok" if result.get("ok") else "error")
        return redirect(url_for("bot_api_page"))

    @app.post("/bot-api/bots/remove")
    def bot_api_remove_bot():
        _local_only()
        bot_api.remove_bot(request.form.get("name", ""))
        flash("Bot removed.", "ok")
        return redirect(url_for("bot_api_page"))
