"""Builds the daily briefing and weekly review emails, and sends them over SMTP."""
import html
import os
import smtplib
import ssl
import time
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

import analysis

LEAN_COLORS = {
    "Left": "#1f4e9c", "Lean Left": "#5b8fd6", "Center": "#6b5ca5", "Lean Right": "#d9735f",
    "Right": "#b3261e", "Local": "#2f7d4f", "Official": "#4a5568", "Trade": "#9a6b12", "Unrated": "#8a8f98",
}
TIERS = ["local", "state", "national", "world"]

esc = html.escape


def email_configured(cfg):
    e = cfg.get("email", {})
    pw = os.environ.get("NEWSDESK_SMTP_PASSWORD") or e.get("smtp_password")
    to = [t for t in (e.get("to") or []) if t and "@" in t]
    return bool(e.get("smtp_host") and e.get("smtp_user") and pw and to)


def send_email(cfg, subject, html_body, text_body):
    e = cfg["email"]
    pw = os.environ.get("NEWSDESK_SMTP_PASSWORD") or e.get("smtp_password")
    to = [t for t in (e.get("to") or []) if t and "@" in t]
    if not email_configured(cfg):
        raise RuntimeError("Email isn't set up yet: fill in smtp_user, smtp_password and 'to' in config.json")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((e.get("from_name") or "News Desk", e["smtp_user"]))
    msg["To"] = ", ".join(to)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    port = int(e.get("smtp_port", 587))
    ctx = ssl.create_default_context()
    if port == 465:
        s = smtplib.SMTP_SSL(e["smtp_host"], port, timeout=30, context=ctx)
    else:
        s = smtplib.SMTP(e["smtp_host"], port, timeout=30)
        s.ehlo()
        s.starttls(context=ctx)
        s.ehlo()
    try:
        s.login(e["smtp_user"], pw)
        s.sendmail(e["smtp_user"], to, msg.as_string())
    finally:
        try:
            s.quit()
        except Exception:
            pass


# ------------------------------------------------------------------ rendering
def _when(ts):
    d = datetime.fromtimestamp(ts)
    return d.strftime("%a %b %d, %I:%M %p").replace(" 0", " ")


def _url(u):
    return esc(u) if (u or "").lower().startswith(("http://", "https://")) else "#"


def _chip(o):
    # compact on purpose: Gmail clips emails larger than ~102 KB
    return ('<a href="%s" style="color:#555;text-decoration:none;white-space:nowrap"><span style="color:%s">&#9679;</span>&#8202;%s</a>'
            % (_url(o["url"]), LEAN_COLORS.get(o["lean"], "#8a8f98"), esc(o["outlet"])))


def _sides(s):
    sd = s.get("sides") or {}
    parts = [("L", sd.get("left"), LEAN_COLORS["Lean Left"]), ("C", sd.get("center"), LEAN_COLORS["Center"]),
             ("R", sd.get("right"), LEAN_COLORS["Lean Right"])]
    txt = " ".join('<b style="color:%s">%s%d</b>' % (c, k, n) for k, n, c in parts if n)
    return " &middot; " + txt if txt else ""


def _story_html(s, max_chips=6):
    out = ['<tr><td style="padding:11px 0;border-bottom:1px solid #ece8df">']
    n = len(s["outlets"])
    out.append('<div style="font-size:11px;color:#999">%s &middot; %d source%s%s</div>'
               % (_when(s["published"]), n, "" if n == 1 else "s", _sides(s)))
    out.append('<a href="%s" style="font:bold 16px/1.3 Georgia,serif;color:#14213d;text-decoration:none">%s</a>'
               % (_url(s["url"]), esc(s["headline"])))
    if s.get("status"):
        out.append('<div style="font-size:12px;color:#8a5a00;margin-top:3px"><b>Status:</b> %s</div>' % esc(s["status"]))
    if s.get("summary"):
        out.append('<div style="font-size:13px;color:#4a4a4a;line-height:1.45;margin:5px 0 4px;padding-left:9px;'
                   'border-left:3px solid #e2dccd">%s</div>' % esc(s["summary"]))
    elif s.get("framings"):
        f = s["framings"][0]
        out.append('<div style="font-size:12px;color:#777;margin:4px 0;font-style:italic">Also headlined: &ldquo;%s&rdquo; (%s)</div>'
                   % (esc(f["title"]), esc(f["outlet"])))
    out.append('<div style="font-size:11px;line-height:1.7">%s%s</div>' % (
        " &nbsp; ".join(_chip(o) for o in s["outlets"][:max_chips]),
        ' &nbsp;<span style="color:#999">+%d more</span>' % (n - max_chips) if n > max_chips else ""))
    if s.get("blindspot"):
        out.append('<div style="font-size:11px;color:#a0522d;margin-top:3px">&#9888; %s</div>' % esc(s["blindspot"]))
    out.append("</td></tr>")
    return "".join(out)


def _balance_html(bal):
    counts = bal["counts"]
    total = sum(counts.values()) or 1
    segs = []
    for lean in analysis.LEAN_ORDER:
        n = counts.get(lean, 0)
        if n:
            segs.append('<td style="background:%s;height:6px;width:%d%%"></td>'
                        % (LEAN_COLORS[lean], max(1, round(100.0 * n / total))))
    legend = " &nbsp; ".join('<span style="color:%s">&#9632;</span> %s %d' % (LEAN_COLORS[l], l, counts[l])
                             for l in analysis.LEAN_ORDER if counts.get(l))
    return ('<table width="100%%" cellspacing="0" cellpadding="0" style="margin:4px 0 2px"><tr>%s</tr></table>'
            '<div style="font-size:10px;color:#888">Articles by source perspective: %s</div>' % ("".join(segs), legend))


def _more(count, what, site):
    label = "+ %d more %s" % (count, what)
    if site.startswith("http"):
        return ('<div style="font-size:12px;margin:6px 0 0"><a href="%s" style="color:#6b5ca5;text-decoration:none">'
                '%s on the dashboard &rarr;</a></div>' % (esc(site), label))
    return '<div style="font-size:12px;color:#999;margin:6px 0 0">%s in the app</div>' % label


def _section_header(num, title, sub=""):
    return ('<h2 style="font-family:Georgia,serif;font-size:20px;color:#14213d;margin:26px 0 2px;'
            'border-bottom:2px solid #14213d;padding-bottom:4px">%s. %s</h2>%s'
            % (num, esc(title), '<div style="font-size:12px;color:#777">%s</div>' % sub if sub else ""))


GMAIL_CLIP_BYTES = 95 * 1024  # Gmail hides everything past ~102 KB behind "[Message clipped]"


def build(kind, store, cfg):
    """Return (subject, html, text) for kind 'daily' or 'weekly', trimmed to fit Gmail's size limit."""
    dc = cfg.get(kind + "_digest", {})
    n = dc.get("stories_per_section", 10 if kind == "weekly" else 6)
    law_n = 10 if kind == "weekly" else 8
    while True:
        subject, body, text = _build(kind, store, cfg, n, law_n)
        if len(body.encode("utf-8")) <= GMAIL_CLIP_BYTES or (n <= 3 and law_n <= 2):
            return subject, body, text
        if law_n > 3:
            law_n -= 1
        else:
            n -= 1
            law_n = max(2, law_n - 1)


def _build(kind, store, cfg, n, law_n):
    now = datetime.now()
    if kind == "weekly":
        dc = cfg.get("weekly_digest", {})
        hours, law_hours = 168, 168
        start = now - timedelta(days=7)
        title = "Week in Review"
        subject = "Week in Review: %s %d – %s %d" % (start.strftime("%b"), start.day, now.strftime("%b"), now.day)
        intro = "The biggest stories and legal changes from the past seven days."
    else:
        dc = cfg.get("daily_digest", {})
        hours = dc.get("lookback_hours", 24)
        law_hours = hours
        title = "Morning Briefing"
        subject = "Morning Briefing — %s" % now.strftime("%A, %B %d").replace(" 0", " ")
        intro = "What happened in the last %d hours, from your neighborhood to the world." % hours

    H = []
    T = ["%s — %s" % (title, now.strftime("%A, %B %d, %Y")), intro, ""]
    H.append('<div style="background:#f6f3ec;padding:18px 0"><div style="max-width:680px;margin:0 auto;background:#fff;'
             'padding:24px 28px;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#222">')
    H.append('<div style="font-size:11px;letter-spacing:2px;color:#999;text-transform:uppercase">News Desk &middot; %s</div>'
             % esc(cfg["location"]["city"]))
    H.append('<h1 style="font-family:Georgia,serif;font-size:28px;margin:4px 0 2px;color:#14213d">%s</h1>' % title)
    H.append('<div style="font-size:13px;color:#666">%s &mdash; %s</div>' % (now.strftime("%A, %B %d, %Y"), esc(intro)))
    site = cfg.get("site_url") or ""
    if site.startswith("http"):
        H.append('<div style="margin-top:12px"><a href="%s" style="display:inline-block;background:#14213d;color:#fff;'
                 'text-decoration:none;font-size:13px;font-weight:600;padding:8px 14px;border-radius:6px">'
                 'Open News Desk &rarr;</a></div>' % esc(site))
    H.append('<div style="font-size:11px;color:#888;margin-top:10px;padding:8px 10px;background:#faf8f3;border-left:3px solid #6b5ca5">'
             'Stories are grouped across outlets. The colored dot by each source shows its approximate perspective '
             '(<span style="color:%s">&#9679;</span> left &nbsp;<span style="color:%s">&#9679;</span> center &nbsp;'
             '<span style="color:%s">&#9679;</span> right &nbsp;<span style="color:%s">&#9679;</span> local), and '
             'L/C/R counts how many rated outlets on each side covered it.</div>'
             % (LEAN_COLORS["Lean Left"], LEAN_COLORS["Center"], LEAN_COLORS["Lean Right"], LEAN_COLORS["Local"]))

    num = 1
    for tier in TIERS:
        v = analysis.news_view(store, tier, hours, n)
        label = analysis.tier_label(tier, cfg)
        H.append(_section_header(num, label, "%d articles from %d outlets grouped into %d stories" % (
            v["article_count"], sum(len(x) for x in v["balance"]["outlets"].values()), v["story_count"])))
        H.append(_balance_html(v["balance"]))
        T.append("== %d. %s ==" % (num, label.upper()))
        if v["stories"]:
            H.append('<table width="100%" cellspacing="0" cellpadding="0">')
            for s in v["stories"]:
                H.append(_story_html(s))
                T.append("* %s\n  %s\n  Sources: %s" % (s["headline"], s["url"], ", ".join(
                    "%s (%s)" % (o["outlet"], o["lean"]) for o in s["outlets"][:8])))
            H.append("</table>")
            if v["story_count"] > len(v["stories"]):
                H.append(_more(v["story_count"] - len(v["stories"]), "stories", site))
        else:
            H.append('<p style="color:#888;font-size:13px">No new stories in this window.</p>')
            T.append("(no new stories)")
        T.append("")
        num += 1

    # ---- Law Watch
    law = analysis.law_view(store, law_hours, per_group=100)
    H.append('<h2 style="font-family:Georgia,serif;font-size:22px;color:#7a4b00;margin:34px 0 2px;'
             'border-bottom:2px solid #7a4b00;padding-bottom:4px">Law Watch</h2>'
             '<div style="font-size:12px;color:#777">Employment, construction &amp; insurance &mdash; new or proposed '
             'laws, rules and rulings. Federal rules come straight from the Federal Register.</div>')
    T.append("== LAW WATCH ==")
    for j in law:
        H.append('<h3 style="font-family:Georgia,serif;font-size:17px;color:#14213d;margin:18px 0 4px">%s '
                 '<span style="font-size:12px;color:#999;font-weight:normal">(%d)</span></h3>' % (esc(j["label"]), j["count"]))
        T.append("-- %s --" % j["label"])
        if not j["count"]:
            H.append('<p style="color:#888;font-size:13px;margin:2px 0">Nothing new in this window.</p>')
            T.append("(nothing new)")
            continue
        for g in j["topics"]:
            if not g["entries"]:
                continue
            H.append('<div style="font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#7a4b00;'
                     'margin:10px 0 0">%s</div><table width="100%%" cellspacing="0" cellpadding="0">' % esc(g["label"]))
            for s in g["entries"][:law_n]:
                H.append(_story_html(s, max_chips=3))
                T.append("[%s] %s\n  %s%s" % (g["label"], s["headline"], s["url"],
                                              ("\n  Status: " + s["status"]) if s.get("status") else ""))
            H.append("</table>")
            if len(g["entries"]) > law_n:
                H.append(_more(len(g["entries"]) - law_n, "items", site))
        T.append("")

    H.append('<p style="font-size:11px;color:#aaa;margin-top:30px">Generated %s by your News Desk app. '
             'Perspective labels are approximations; open the app to adjust sources.</p></div></div>'
             % now.strftime("%b %d, %Y %I:%M %p"))
    return subject, "".join(H), "\n".join(T)
