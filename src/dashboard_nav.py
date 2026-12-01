"""The dashboard's left sidebar menu, shared by the main page and the feature pages."""
from __future__ import annotations

from html import escape

# (key, label, icon). Main-page sections switch in place; pages are links.
SECTIONS = [("overview", "Overview", "🏠"), ("connections", "Connections", "🔗"), ("create", "Create Videos", "🎬"),
            ("analytics", "Analytics &amp; Queue", "📊"), ("library", "Video Library", "🗂"), ("system", "System", "⚙️")]
GROWTH = [("seo", "SEO Expert", "🔎"), ("studio", "Thumbnail Studio", "🖼"), ("competitors", "Competitors", "🥊")]
CONTROL = [("guardian", "Guardian", "🛡"), ("qa", "Video QA", "✅"), ("bot-api", "Bot API", "🔑")]

CSS = """
  .section-nav a.nav-a{white-space:nowrap;color:var(--muted);border:1px solid transparent;padding:9px 14px;border-radius:10px;text-decoration:none;font:inherit}
  .section-nav a.nav-a.active{color:#fff;border-color:#5268a5;background:linear-gradient(135deg,#283455,#202945)}
  .section-nav .nav-sep{width:1px;background:var(--line);margin:4px 2px;flex:0 0 auto}
  .section-nav.standalone{position:sticky;top:0;display:flex;gap:8px;overflow-x:auto;margin:0 0 18px;padding:10px;
    border:1px solid var(--line);border-radius:14px;background:rgba(12,15,27,.97);z-index:8}
  /* Phones: nothing wider than the screen (tables scroll sideways, rows wrap). */
  @media(max-width:900px){
    .wrap{max-width:100vw;box-sizing:border-box;overflow-wrap:anywhere}
    .wrap .row{flex-wrap:wrap}
    .wrap table{display:block;max-width:100%;overflow-x:auto}
    .cv{flex-direction:column}.cv img{width:100%!important;max-width:420px}
    .wrap input[type=text],.wrap input[type=password]{min-width:0!important;max-width:100%}
    .wrap .card{max-width:100%;box-sizing:border-box}
  }
  /* Wide screens: the menu is a fixed left sidebar and the content uses the full width. */
  @media(min-width:901px){
    .wrap{max-width:none;padding:22px 32px 80px 276px}
    .section-nav,.section-nav.standalone{position:fixed;left:0;top:85px;bottom:0;width:244px;flex-direction:column;gap:4px;
      overflow-y:auto;overflow-x:hidden;margin:0;padding:18px 12px;border-width:0 1px 0 0;border-radius:0;
      background:rgba(12,15,27,.97);z-index:8}
    .section-nav.standalone{top:0}
    .section-nav::before{content:"MENU";font-size:11px;letter-spacing:.12em;color:var(--muted);padding:0 14px 8px}
    .section-nav button,.section-nav a.nav-a{width:100%;text-align:left;padding:11px 14px;border-radius:10px;font-size:14.5px;box-sizing:border-box}
    .section-nav button:hover,.section-nav a.nav-a:hover{background:#1a2036;color:#e8ebff}
    .section-nav .nav-sep{width:auto;height:1px;margin:8px 6px}
  }
"""


def _link(key: str, label: str, icon: str, channel_id: str, active: str) -> str:
    href = f"/{key}?channel={escape(channel_id)}" if key != "bot-api" else "/bot-api"
    return f'<a class="nav-a {"active" if key == active else ""}" href="{href}">{icon} {label}</a>'


def page_links(channel_id: str, active: str = "") -> str:
    """The feature-page part of the menu (used on the main page after its own buttons)."""
    return ('<div class="nav-sep"></div>' + "".join(_link(*item, channel_id, active) for item in GROWTH)
            + '<div class="nav-sep"></div>' + "".join(_link(*item, channel_id, active) for item in CONTROL))


def sidebar(channel_id: str, active: str) -> str:
    """The whole menu for a feature page: main-page sections open that section there."""
    main = "".join(f'<a class="nav-a" href="/?channel={escape(channel_id)}#{key}">{icon} {label}</a>'
                   for key, label, icon in SECTIONS)
    return f'<nav class="section-nav standalone" aria-label="Dashboard sections">{main}{page_links(channel_id, active)}</nav>'
