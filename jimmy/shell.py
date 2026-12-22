"""Mobile-first pieces shared by the dashboard and the staff and vendor pages
(Marc, Dec 13: "make the app mobile-first and responsive").

  * icons for the menu (desktop sidebar and the phone's bottom tab bar)
  * empty states: what this spot is for and what to do next, instead of a bare "None"
  * the error page: what went wrong in plain words, a Try again button and a way home
  * skeleton loading: grey placeholders while the next page loads
  * tap targets: buttons, fields and links at least 44px tall on a phone
"""
from __future__ import annotations

from html import escape

# Simple line icons, 24x24, drawn with the text color.
_ICONS = {
    "home": "<path d='M3 10.5 12 3l9 7.5'/><path d='M5 9.5V21h14V9.5'/><path d='M10 21v-6h4v6'/>",
    "car": "<path d='M5 12l1.8-4.6A2 2 0 0 1 8.7 6h6.6a2 2 0 0 1 1.9 1.4L19 12'/><rect x='3' y='12' width='18' height='5.5' rx='1.8'/>"
           "<path d='M6 17.5V20M18 17.5V20'/><circle cx='7.5' cy='14.8' r='.6'/><circle cx='16.5' cy='14.8' r='.6'/>",
    "reports": "<path d='M3 21h18'/><rect x='5' y='11' width='3.2' height='7' rx='.6'/><rect x='10.4' y='5' width='3.2' height='13' rx='.6'/>"
               "<rect x='15.8' y='13' width='3.2' height='5' rx='.6'/>",
    "team": "<circle cx='9' cy='8' r='3.5'/><path d='M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5'/>"
            "<path d='M16 4.6a3.5 3.5 0 0 1 0 6.8'/><path d='M18 14.8c2 .7 3.2 2.5 3.5 5.2'/>",
    "settings": "<path d='M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1'/><circle cx='15' cy='6' r='2'/>"
                "<circle cx='9' cy='12' r='2'/><circle cx='17' cy='18' r='2'/>",
    "signout": "<path d='M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3'/><path d='M10 17l-5-5 5-5'/><path d='M5 12h11'/>",
    "office": "<rect x='3' y='7' width='18' height='13' rx='2'/><path d='M9 7V5a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 5v2'/><path d='M3 13h18'/>",
    "check": "<circle cx='12' cy='12' r='9'/><path d='M8 12.5l2.7 2.7L16.5 9.5'/>",
    "search": "<circle cx='10.5' cy='10.5' r='7'/><path d='M16 16l5 5'/>",
    "list": "<path d='M9 6h11M9 12h11M9 18h11'/><path d='M4 6h.01M4 12h.01M4 18h.01'/>",
    "alert": "<path d='M12 3 2 20h20z'/><path d='M12 10v4M12 17h.01'/>",
    "chevleft": "<path d='M14 6l-6 6 6 6'/><path d='M19 6v12'/>",
    "menu": "<path d='M4 7h16M4 12h16M4 17h16'/>",
    "pin": "<path d='M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z'/><circle cx='12' cy='9.5' r='2.5'/>",
    "help": "<circle cx='12' cy='12' r='9'/><path d='M9.6 9.3a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.2-2.4 3.6'/><path d='M12 17h.01'/>",
    "clock": "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/>",
}


def icon(name: str, size: int = 22) -> str:
    return (f"<svg class=ic width={size} height={size} viewBox='0 0 24 24' fill='none' stroke='currentColor' "
            f"stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
            f"{_ICONS.get(name, _ICONS['list'])}</svg>")


# ---- empty states ----------------------------------------------------------------------
EMPTY_CSS = """.empty-st{text-align:center;background:#fff;border:1px dashed #d5d9e0;border-radius:14px;padding:28px 18px;margin:10px 0;
color:#5b616b}.empty-st .ic{color:#9aa1ab;width:34px;height:34px}.empty-st b{display:block;color:#1f2328;font-size:16px;margin:8px 0 4px}
.empty-st p{margin:0 auto;max-width:420px;font-size:14px;line-height:1.45}
.empty-st a.ea{display:inline-flex;align-items:center;justify-content:center;min-height:44px;margin-top:12px;padding:0 18px;
border-radius:10px;background:#33373d;color:#fff !important;font-weight:600;text-decoration:none !important}
.empty-st.good .ic{color:#2e7d32}"""


def empty(icon_name: str, title: str, text: str = "", action: tuple[str, str] | None = None, good: bool = False) -> str:
    """A helpful empty state: an icon, what is (not) here, why, and one next step.
    good=True for "all clear" news (green check)."""
    btn = f"<a class=ea href='{escape(action[1], quote=True)}'>{escape(action[0])}</a>" if action else ""
    return (f"<style>{EMPTY_CSS}</style><div class='empty-st{' good' if good else ''}' role=status>{icon(icon_name, 34)}"
            f"<b>{escape(title, quote=False)}</b>{f'<p>{escape(text, quote=False)}</p>' if text else ''}{btn}</div>")


# ---- error page ------------------------------------------------------------------------
def error_page(title: str, reason: str, detail_html: str = "", home: str = "/dashboard", status: int = 500) -> str:
    """Plain-words error page that works on a phone: what happened, Try again, and a way home."""
    from .icons import add_tags  # 500 pages skip the icon middleware, so add the logo tags here
    return add_tags(f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jimmy: {escape(title)}</title><style>"
            "body{font-family:Inter,-apple-system,system-ui,sans-serif;margin:0;background:#f3f4f6;color:#1f2328}"
            "header{background:#33373d;color:#fff;padding:14px 16px;font-weight:700;font-size:18px}"
            "main{max-width:560px;margin:28px auto;padding:0 16px}"
            ".box{background:#fff;border:1px solid #e6e8ec;border-radius:14px;padding:22px 20px;text-align:center}"
            ".box .ic{color:#c62828;width:40px;height:40px}h1{font-size:20px;margin:10px 0 6px}"
            "p{font-size:15px;line-height:1.5;color:#3f444b;margin:6px 0}.d{text-align:left;background:#fff8e1;border-radius:10px;"
            "padding:10px 12px;font-size:14px;margin-top:12px;overflow-wrap:break-word}"
            ".acts{display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:18px}"
            ".acts a,.acts button{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 18px;"
            "border-radius:10px;font-size:16px;font-weight:600;text-decoration:none;cursor:pointer;font-family:inherit}"
            ".acts button{background:#c62828;color:#fff;border:0}.acts a{background:#fff;color:#33373d;border:1px solid #c9cdd3}"
            "small{display:block;color:#6b7280;margin-top:14px}</style></head><body><header>Jimmy</header><main><div class=box>"
            f"{icon('alert', 40)}<h1>{escape(title)}</h1><p>{escape(reason)}</p>{detail_html}"
            f"<div class=acts><button onclick='location.reload()'>Try again</button>"
            f"<a href='{escape(home, quote=True)}'>Go to my home page</a></div>"
            f"<small>Error {status}. Nothing you entered was changed unless you saw a Saved message.</small>"
            f"</div></main></body></html>")


# ---- skeleton loading + tap targets ---------------------------------------------------
# While the next page loads (a link or a search), main is covered with grey placeholders
# shaped like a page: a title, a row of tiles and a few cards. Buttons that send a form
# show "Working..." so nobody taps twice. Coming back with the Back button clears it.
SKELETON_CSS = """
.skel{display:none}
body.loading .skel{display:block;position:fixed;left:var(--side,0px);right:0;top:var(--skel-top,64px);bottom:0;z-index:1500;
 background:#f3f4f6;padding:14px;overflow:hidden}
.skel .w{max-width:1100px;margin:0 auto}
.skel i{display:block;border-radius:12px;background:linear-gradient(90deg,#e6e8ec 0%,#f1f2f4 40%,#e6e8ec 80%);
 background-size:200% 100%;animation:skel 1.2s ease-in-out infinite}
.skel .h{height:26px;width:45%;margin:6px 0 16px}
.skel .r{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:16px}.skel .r i{height:84px}
.skel .c{height:96px;margin-bottom:10px}.skel .c.s{width:70%}
@keyframes skel{0%{background-position:100% 0}100%{background-position:-100% 0}}
@media (max-width:760px){.skel .r{grid-template-columns:1fr 1fr}.skel .h{width:65%}}
@media (prefers-reduced-motion:reduce){.skel i{animation:none}}
button.busy{opacity:.7;pointer-events:none}
"""
SKELETON = ("<div class=skel aria-hidden=true><div class=w><i class=h></i><div class=r><i></i><i></i><i></i><i></i></div>"
            "<i class=c></i><i class=c></i><i class='c s'></i><i class=c></i></div></div>")
SKELETON_JS = """<script>(function(){if(window.__jsk)return;window.__jsk=1;
function on(){var h=document.querySelector('header');
document.body.style.setProperty('--skel-top',(h?Math.max(h.getBoundingClientRect().bottom,0):0)+'px');
document.body.classList.add('loading')}
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href]');
if(!a||e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
var u=a.getAttribute('href');if(!u||u.charAt(0)==='#'||a.target||a.hasAttribute('download')||/^(mailto|tel|sms|javascript):/i.test(u))return;
var url=new URL(a.href,location.href);if(url.origin!==location.origin)return;
if(url.pathname===location.pathname&&url.search===location.search&&url.hash)return;
if(/\\.(pdf|csv|xlsx|jpg|jpeg|png)$|\\/(photo|est|file)\\//i.test(url.pathname))return;on()});
document.addEventListener('submit',function(e){var f=e.target;if(e.defaultPrevented||f.target)return;
if((f.method||'get').toLowerCase()==='get'){on();return}
var b=e.submitter||f.querySelector('button:not([type=button])');if(b&&!b.classList.contains('busy')){
setTimeout(function(){b.classList.add('busy');b.dataset.t=b.textContent;if(b.textContent.trim().length<24)b.textContent='Working...'},0)}});
window.addEventListener('pageshow',function(){document.body.classList.remove('loading');
document.querySelectorAll('button.busy').forEach(function(b){b.classList.remove('busy');if(b.dataset.t)b.textContent=b.dataset.t})});
})();</script>"""

# Phones: everything you tap is at least 44px tall (Apple's guideline), fields don't zoom.
TAP_CSS = """
@media screen and (max-width:760px){
 main button,main .btn,main a.btn,main select,main summary,
 main input:not([type=checkbox]):not([type=radio]):not([type=hidden]):not([type=file]){min-height:44px}
 main button,main .btn,main a.btn{padding-top:10px;padding-bottom:10px}
 main input[type=checkbox],main input[type=radio]{width:22px;height:22px;vertical-align:middle}
 main label{min-height:32px}
 .mic{width:44px !important;height:44px !important;min-width:44px !important;line-height:42px !important}
}
"""


# ---- "Back to my list" bar (Marc's inspector, Dec 21) ---------------------------------
# Every staff page opened from someone's own Jimmy list (car page, inspection form, search,
# auction list, Fix locations, Help, ...) gets a bar pinned to the top of the screen that goes
# back to their list. If they came straight from the list, it goes Back (same spot on the list);
# otherwise it opens the list. Pages the car page or app.py add it to: see add_back_bar().
BACK_CLASS = "jbackbar"
BACK_CSS = (".jbackbar{position:sticky;top:0;z-index:2000;background:#fff;border-bottom:1px solid #d5d9e0;"
            "box-shadow:0 1px 4px rgba(0,0,0,.06)}.jbackbar a{display:flex;align-items:center;gap:6px;"
            "max-width:760px;margin:0 auto;padding:12px 16px;min-height:24px;font-size:16px;font-weight:600;"
            "color:#14365d !important;text-decoration:none !important}.jbackbar a:active{background:#eef1f5}"
            "@media screen{.jbackbar{display:flex;justify-content:space-between}.jbackbar a{margin:0}}"
            "@media print{.jbackbar{display:none}}")


def back_bar(href: str, label: str = "Back to my list", run: bool = False) -> str:
    """The pinned bar. href is the person's list (/t/<code>). run: the Run list link too (team only, Dec 22)."""
    from html import escape as _esc
    h = _esc(href, quote=True)
    js = ("var r=document.referrer;try{var u=new URL(r);if(u.origin===location.origin&amp;&amp;"
          f"u.pathname===&quot;{h}&quot;&amp;&amp;history.length&gt;1){{history.back();return false}}}}catch(e){{}}")
    return (f"<style>{BACK_CSS}</style><nav class={BACK_CLASS} aria-label='Back to list'>"
            f"<a href='{h}' onclick='{js}'>&lsaquo; {_esc(label)}</a>"
            + (f"<a class=run href='{h}/auction'>Run list</a>" if run else "") + "</nav>")


def add_back_bar(html: str, href: str, label: str = "Back to my list", run: bool = False) -> str:
    """Put the bar right after <body ...>. Pages that already have it are left alone."""
    if BACK_CLASS in html:
        return html
    low = html[:20000].lower()
    i = low.find("<body")
    if i == -1:
        return html
    j = low.find(">", i)
    if j == -1:
        return html
    return html[:j + 1] + back_bar(href, label, run) + html[j + 1:]


def staff_extras() -> str:
    """For the staff and vendor to-do pages and car pages: skeleton, tap targets, empty states."""
    return f"<style>{SKELETON_CSS}{TAP_CSS}{EMPTY_CSS}</style>{SKELETON}{SKELETON_JS}"


# ---- error pages for people (not for Twilio, email or API calls) ------------------------
def home_for(req) -> str:  # noqa: ANN001
    """Where "Go to my home page" points: the person's own list for a private link, else the dashboard."""
    import re
    m = re.match(r"^/t/([A-Za-z0-9_-]+)/", req.url.path)
    return f"/t/{m.group(1)}" if m else "/dashboard"


def _is_page(req) -> bool:  # noqa: ANN001
    return req.method == "GET" and req.url.path.startswith(("/dashboard", "/t/", "/car/"))


def install_error_pages(app, log, on_error=None) -> None:  # noqa: ANN001
    """Pages people open get a plain-words error page with Try again and a way home;
    everything else keeps FastAPI's usual JSON. Unexpected errors are logged (log(kind, **data))
    and passed to on_error(path, error) (app.py: a text/email alert to Marc, at most every 15 minutes)."""
    from fastapi.exception_handlers import http_exception_handler
    from fastapi.responses import HTMLResponse, Response
    from starlette.exceptions import HTTPException

    @app.exception_handler(HTTPException)
    async def http_problem(req, e):  # noqa: ANN001, ANN202
        if not _is_page(req) or e.status_code in (401, 405) or e.status_code < 400:
            return await http_exception_handler(req, e)
        if e.status_code == 404:
            title, why = "This page isn't here", ("The link may be old, or this page isn't part of your role. "
                                                   "Car pages close once a car is sold and gone.")
        elif e.status_code == 403:
            title, why = "This link doesn't open for you", "It may have expired or belong to someone else."
        else:
            title, why = "Something went wrong", "Jimmy couldn't open this page."
        return HTMLResponse(error_page(title, why, home=home_for(req), status=e.status_code),
                            status_code=e.status_code, headers=getattr(e, "headers", None))

    @app.exception_handler(Exception)
    async def server_problem(req, e):  # noqa: ANN001, ANN202
        log("page_error", where=req.url.path[:200], error=f"{type(e).__name__}: {e}"[:800])
        if on_error is not None:
            try:
                on_error(req.url.path[:200], f"{type(e).__name__}: {e}"[:300])
            except Exception:  # noqa: BLE001  (an alert problem never hides the error page)
                pass
        if not _is_page(req):
            return Response("Internal Server Error", status_code=500)
        return HTMLResponse(error_page("Something went wrong", "Jimmy hit a problem opening this page. It's in "
                                       "the History log, so it can be fixed. Try again in a moment.",
                                       home=home_for(req)), status_code=500)
