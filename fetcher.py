"""Fetches news and law updates: RSS/Atom feeds, Google News searches,
the Federal Register API, and (optionally) the LegiScan bill-tracking API."""
import hashlib
import html
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

log = logging.getLogger("newsdesk.fetch")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

NEWS_TIERS = ["local", "state", "national", "world"]
LAW_JURISDICTIONS = ["LA", "US", "TN", "AL", "MS"]
LAW_TOPICS = ["employment", "construction", "insurance"]

_refresh_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
_google_lock = threading.Lock()
_google_last = [0.0]
GOOGLE_SPACING = 1.5  # seconds between Google News requests, to avoid rate limits


def _open(url, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, application/json, */*",
        "Accept-Language": "en-US,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_get(url, timeout=25):
    if "news.google.com" not in url:
        return _open(url, timeout)
    for attempt in range(3):
        with _google_lock:  # one Google request at a time, spaced out
            wait = _google_last[0] + GOOGLE_SPACING - time.time()
            if wait > 0:
                time.sleep(wait)
            _google_last[0] = time.time()
        try:
            return _open(url, timeout)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            time.sleep(10 * (attempt + 1))


def gnews_url(query):
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})


def item_id(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]


TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean(s, limit=400):
    s = html.unescape(TAG_RE.sub(" ", s or ""))
    s = html.unescape(TAG_RE.sub(" ", s))  # some feeds double-encode
    s = WS_RE.sub(" ", s).strip()
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


ISO_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?")


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
    except Exception:
        pass
    m = ISO_RE.match(s)
    if not m:
        return None
    y, mo, d, h, mi, se, tz = m.groups()
    if h is None:  # date only -> treat as midday UTC (early morning US Central)
        h = 12
    dt = datetime(int(y), int(mo), int(d), int(h), int(mi or 0), int(se or 0), tzinfo=timezone.utc)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        tz = tz[1:].replace(":", "")
        dt = dt - sign * timedelta(hours=int(tz[:2]), minutes=int(tz[2:4] or 0))
    return dt.timestamp()


BAD_ENTITY = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")


def parse_xml(data):
    data = data.lstrip()
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        txt = data.decode("utf-8", "replace")
        txt = re.sub(r"^\s*<\?xml[^>]*\?>", "", txt)
        txt = BAD_ENTITY.sub("&amp;", txt)
        return ET.fromstring(txt)


def _lname(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def parse_feed(data):
    """Parse RSS 2.0 / RSS 1.0 (RDF) / Atom into a list of dicts."""
    root = parse_xml(data)
    out = []
    for e in root.iter():
        if _lname(e.tag) not in ("item", "entry"):
            continue
        d = {"title": "", "link": "", "summary": "", "published": None, "source": ""}
        guid = ""
        for c in list(e):
            n = _lname(c.tag)
            txt = "".join(c.itertext()).strip()
            if n == "title" and not d["title"]:
                d["title"] = clean(txt, 300)
            elif n == "link":
                href = c.get("href")
                if href:
                    if c.get("rel", "alternate") == "alternate" and not d["link"]:
                        d["link"] = href.strip()
                elif txt and not d["link"]:
                    d["link"] = txt
            elif n in ("description", "summary", "encoded", "content") and not d["summary"]:
                d["summary"] = clean(txt, 400)
            elif n in ("pubdate", "published", "updated", "date", "issued") and not d["published"]:
                d["published"] = parse_date(txt)
            elif n == "source" and not d["source"]:
                d["source"] = txt
            elif n == "guid":
                guid = txt
        if not d["link"] and guid.startswith("http"):
            d["link"] = guid
        if d["title"] and d["link"]:
            out.append(d)
    return out


def lookup_lean(outlet, leans):
    if not outlet:
        return "Unrated"
    key = outlet.lower().strip()
    cands = [key, key[4:] if key.startswith("the ") else "the " + key]
    for c in cands:
        if c in leans:
            return leans[c]
    return "Unrated"


def _contains_any(text, words):
    return any(w in text for w in words)


def law_relevant(text, topic, rules, jurisdiction=None):
    """Precision filter for law items: right topic, right place, about a legal/regulatory change."""
    t = " " + text.lower() + " "
    if _contains_any(t, rules["exclude_keywords"]):
        return False
    if topic and not _contains_any(t, rules["topic_keywords"].get(topic, [])):
        return False
    if topic in rules["require_change"] and not _contains_any(t, rules["change_keywords"]):
        return False
    if jurisdiction and not _contains_any(t, rules["jurisdiction_keywords"].get(jurisdiction, [])):
        return False
    return True


# ---------------------------------------------------------------- job runners
def run_rss(job, ctx):
    f = job["feed"]
    url = f.get("url") or gnews_url(f["gnews"])
    is_google = "gnews" in f or "news.google.com" in url
    entries = parse_feed(http_get(url))
    now = time.time()
    max_age = ctx["max_age_news"] if job["section"] == "news" else ctx["max_age_law"]
    items = []
    need = [w.lower() for w in f.get("require_keywords", [])]
    for en in entries[:ctx["max_per_feed"]]:
        title = en["title"]
        if need and not _contains_any(" " + (title + " " + en["summary"]).lower() + " ", need):
            continue  # e.g. a regional TV station: keep only statewide stories
        if is_google:
            outlet = en["source"]
            if outlet and title.endswith(" - " + outlet):
                title = title[:-(len(outlet) + 3)]
            elif not outlet and " - " in title:
                title, outlet = title.rsplit(" - ", 1)
            if outlet and _contains_any(outlet.lower(), ctx["blocked"]):
                continue  # content farms / SEO sites that Google News sometimes surfaces
            lean = lookup_lean(outlet, ctx["leans"])
            summary = ""
        else:
            outlet = f.get("outlet") or f["name"]
            lean = f.get("lean") or lookup_lean(outlet, ctx["leans"])
            summary = en["summary"]
        pub = en["published"] or now
        if pub > now + 3600:
            pub = now
        if pub < now - max_age:
            continue

        if job.get("classify"):
            # trade-press feed: keep only legal/regulatory stories and tag jurisdiction
            rules = ctx["rules"]
            text = " " + (title + " " + summary).lower() + " "
            if not _contains_any(text, rules["change_keywords"]) or _contains_any(text, rules["exclude_keywords"]):
                continue
            topic = f.get("topic")
            head = " " + title.lower() + " "
            if not _contains_any(head, rules["topic_keywords"].get(topic, [])):
                continue
            jurs = [j for j in LAW_JURISDICTIONS if _contains_any(head, rules["jurisdiction_keywords"].get(j, []))]
            for j in jurs:
                items.append(_mk(job, j, topic, title, summary, en["link"], outlet, lean, f["name"], pub, now))
        elif job["section"] == "law":
            # Google News law searches are fuzzy: the headline itself must name the place and topic
            if not law_relevant(title, job.get("topic"), ctx["rules"], job["tier"]):
                continue
            items.append(_mk(job, job["tier"], job.get("topic", ""), title, summary, en["link"],
                             outlet, lean, f["name"], pub, now))
        else:
            items.append(_mk(job, job["tier"], job.get("topic", ""), title, summary, en["link"],
                             outlet, lean, f["name"], pub, now))
    return items


def _mk(job, tier, topic, title, summary, url, outlet, lean, feed, pub, now, kind="article", status=""):
    return {
        "id": item_id(job["section"], tier, topic, url),
        "section": job["section"], "tier": tier, "topic": topic or "", "kind": kind,
        "title": title, "summary": summary, "url": url, "outlet": outlet or "",
        "lean": lean or "Unrated", "feed": feed, "published": pub, "fetched": now,
        "status": status, "extra": "",
    }


FR_BASE = "https://www.federalregister.gov/api/v1/documents.json"
FR_TYPES = {"Rule": "Final rule", "Proposed Rule": "Proposed rule", "Notice": "Notice",
            "Presidential Document": "Presidential action"}


def run_federal_register(job, ctx):
    spec = job["feed"]
    since = (datetime.now() - timedelta(days=ctx["fr_days"])).strftime("%Y-%m-%d")
    params = [("per_page", "100" if spec.get("title_filter") else "40"), ("order", "newest"), ("conditions[publication_date][gte]", since)]
    if spec.get("term"):
        params.append(("conditions[term]", spec["term"]))
    for a in spec.get("agencies", []):
        params.append(("conditions[agencies][]", a))
    for t in spec.get("types", ["RULE", "PRORULE"]):
        params.append(("conditions[type][]", t))
    for fld in ["title", "abstract", "html_url", "publication_date", "type", "agencies",
                "document_number", "effective_on", "comments_close_on"]:
        params.append(("fields[]", fld))
    data = json.loads(http_get(FR_BASE + "?" + urllib.parse.urlencode(params)).decode("utf-8"))
    now = time.time()
    items = []
    for r in data.get("results") or []:
        if spec.get("title_filter") and not law_relevant(r.get("title") or "", spec["topic"],
                                                          dict(ctx["rules"], require_change=set())):
            continue
        status = FR_TYPES.get(r.get("type"), r.get("type") or "")
        if r.get("effective_on"):
            status += " · effective " + r["effective_on"]
        if r.get("comments_close_on"):
            status += " · comments due " + r["comments_close_on"]
        agencies = ", ".join((a.get("name") or a.get("raw_name") or "") for a in (r.get("agencies") or []))
        it = _mk(job, "US", spec["topic"], clean(r.get("title"), 300), clean(r.get("abstract"), 400),
                 r.get("html_url"), agencies or "Federal Register", "Official", spec["name"],
                 parse_date(r.get("publication_date")) or now, now, kind="regulation", status=status)
        it["id"] = item_id("law", "US", spec["topic"], r.get("document_number"))
        items.append(it)
    return items


def run_legiscan(job, ctx):
    spec = job["feed"]
    url = "https://api.legiscan.com/?" + urllib.parse.urlencode({
        "key": ctx["legiscan_key"], "op": "getSearch", "state": spec["state"], "query": spec["query"]})
    data = json.loads(http_get(url).decode("utf-8"))
    if data.get("status") != "OK":
        raise RuntimeError("LegiScan: %s" % (data.get("alert") or data.get("status")))
    now = time.time()
    tier = spec["state"]
    items = []
    for k, v in (data.get("searchresult") or {}).items():
        if k == "summary" or not isinstance(v, dict):
            continue
        ts = parse_date(v.get("last_action_date"))
        if not ts or ts < now - ctx["max_age_law"]:
            continue
        title = "%s: %s" % (v.get("bill_number", ""), clean(v.get("title"), 280))
        it = _mk(job, tier, spec["topic"], title, "", v.get("url") or v.get("text_url") or "",
                 "LegiScan", "Official", spec["name"], ts, now, kind="bill",
                 status="Last action %s: %s" % (v.get("last_action_date"), clean(v.get("last_action"), 200)))
        it["id"] = item_id("law", tier, spec["topic"], v.get("bill_id"), v.get("last_action_date"), v.get("last_action"))
        items.append(it)
    return items


RUNNERS = {"rss": run_rss, "fr": run_federal_register, "legiscan": run_legiscan}


# ---------------------------------------------------------------- orchestration
def build_jobs(cfg, feeds, store):
    jobs = []
    for tier in NEWS_TIERS:
        for f in feeds["news"].get(tier, []):
            if f.get("enabled", True):
                jobs.append({"type": "rss", "section": "news", "tier": tier, "topic": "", "feed": f})
    law = feeds["law"]
    for j in LAW_JURISDICTIONS:
        for topic, q in (law.get("google_news_queries", {}).get(j) or {}).items():
            jobs.append({"type": "rss", "section": "law", "tier": j, "topic": topic,
                         "feed": {"name": "Google News · %s · %s" % (j, topic), "gnews": q}})
    for f in law.get("trade_feeds", []):
        if f.get("enabled", True):
            jobs.append({"type": "rss", "section": "law", "tier": "", "topic": f.get("topic", ""),
                         "feed": f, "classify": True})
    for f in law.get("federal_register", []):
        jobs.append({"type": "fr", "section": "law", "tier": "US", "topic": f["topic"], "feed": f})

    key = (cfg.get("legiscan_api_key") or "").strip()
    if key:
        last = float(store.get_meta("last_legiscan", "0") or 0)
        if time.time() - last >= cfg.get("legiscan_refresh_hours", 6) * 3600:
            for state in LAW_JURISDICTIONS:
                for topic, q in law.get("legiscan_queries", {}).items():
                    jobs.append({"type": "legiscan", "section": "law", "tier": state, "topic": topic,
                                 "feed": {"name": "LegiScan · %s · %s" % (state, topic),
                                          "state": state, "query": q, "topic": topic}})
    return jobs


def refresh(store, cfg, feeds):
    """Fetch everything once. Returns a summary dict, or None if a refresh is already running."""
    if not _refresh_lock.acquire(blocking=False):
        return None
    try:
        started = time.time()
        law = feeds["law"]
        ctx = {
            "leans": {k.lower(): v for k, v in feeds.get("outlet_leans", {}).items()},
            "blocked": [b.lower() for b in feeds.get("blocked_outlets", [])],
            "rules": {
                "change_keywords": [w.lower() for w in law["classifier"]["change_keywords"]],
                "exclude_keywords": [w.lower() for w in law["classifier"].get("exclude_keywords", [])],
                "require_change": set(law["classifier"].get("require_change_for_topics", [])),
                "topic_keywords": {t: [w.lower() for w in ws]
                                   for t, ws in law["classifier"]["topic_keywords"].items()},
                "jurisdiction_keywords": {j: [w.lower() for w in ws]
                                          for j, ws in law["classifier"]["jurisdiction_keywords"].items()},
            },
            "max_per_feed": cfg.get("max_items_per_feed", 40),
            "max_age_news": 8 * 86400,  # the dashboard offers a 7-day view
            "max_age_law": cfg.get("law_lookback_days", 45) * 86400,
            "fr_days": cfg.get("law_lookback_days", 45),
            "legiscan_key": (cfg.get("legiscan_api_key") or "").strip(),
        }
        jobs = build_jobs(cfg, feeds, store)

        def work(job):
            try:
                return job, RUNNERS[job["type"]](job, ctx), None
            except Exception as e:  # one broken feed must never stop the rest
                return job, [], "%s: %s" % (type(e).__name__, str(e)[:200])

        total_new = 0
        errors = 0
        used_legiscan = False
        with ThreadPoolExecutor(max_workers=8) as pool:
            for job, items, err in pool.map(work, jobs):
                new = store.add_items(items) if items else 0
                total_new += new
                if err:
                    errors += 1
                    log.warning("Feed failed: %s -> %s", job["feed"]["name"], err)
                if job["type"] == "legiscan":
                    used_legiscan = True
                store.set_feed_status(job["feed"]["name"], job["section"], job["tier"] or "auto",
                                      err is None, len(items), new, err)
        if used_legiscan:
            store.set_meta("last_legiscan", time.time())
        rd = cfg.get("retention_days", {})
        store.prune(rd.get("news", 30), rd.get("law", 365))
        store.remove_outlets(ctx["blocked"])
        store.set_meta("last_refresh", time.time())
        summary = {"feeds": len(jobs), "errors": errors, "new_items": total_new,
                   "seconds": round(time.time() - started, 1)}
        store.set_meta("last_refresh_summary", json.dumps(summary))
        log.info("Refresh done: %s", summary)
        return summary
    finally:
        _refresh_lock.release()


def is_refreshing():
    if _refresh_lock.acquire(blocking=False):
        _refresh_lock.release()
        return False
    return True
