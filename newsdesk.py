"""News Desk - local news, balanced perspectives, and a Law Watch, refreshed hourly
with a daily morning email and a weekly review.

    py -3 newsdesk.py            run the app (dashboard + hourly refresh + emails)
    py -3 newsdesk.py --open     same, and open the dashboard in your browser
    py -3 newsdesk.py --refresh  fetch everything once and exit
    py -3 newsdesk.py --send daily|weekly   send a digest now and exit
"""
import argparse
import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

if sys.stdout is None:  # running under pythonw (no console)
    sys.stdout = open(os.devnull, "w")
    sys.stderr = open(os.devnull, "w")

import analysis  # noqa: E402
import digest  # noqa: E402
import fetcher  # noqa: E402
import settings  # noqa: E402
import storage  # noqa: E402

log = logging.getLogger("newsdesk")


def setup_logging():
    os.makedirs(os.path.join(BASE, "data"), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(os.path.join(BASE, "data", "newsdesk.log"),
                                             maxBytes=1000000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    root.addHandler(sh)


def load_json(name):
    with open(os.path.join(BASE, name), encoding="utf-8") as f:
        return json.load(f)


class App:
    def __init__(self):
        self.cfg = settings.load_config(BASE)
        self.feeds = load_json("feeds.json")
        self.store = storage.Store(os.path.join(BASE, "data", "newsdesk.db"))
        self.last_error = ""

    def reload(self):
        """Pick up edits to config.json / feeds.json without a restart."""
        try:
            self.cfg = settings.load_config(BASE)
        except Exception as e:
            log.error("Could not read config (keeping previous settings): %s", e)
        try:
            self.feeds = load_json("feeds.json")
        except Exception as e:
            log.error("Could not read feeds.json (keeping previous settings): %s", e)

    def refresh(self):
        return fetcher.refresh(self.store, self.cfg, self.feeds)

    def last_refresh(self):
        return float(self.store.get_meta("last_refresh", "0") or 0)

    def send(self, kind):
        subject, html_body, text_body = digest.build(kind, self.store, self.cfg)
        digest.send_email(self.cfg, subject, html_body, text_body)
        self.store.set_meta("last_%s_sent" % kind, datetime.now().strftime("%Y-%m-%d"))
        self.store.set_meta("last_%s_sent_at" % kind, time.time())
        log.info("Sent %s digest", kind)

    def check_digest(self, kind):
        dc = self.cfg.get(kind + "_digest", {})
        if not dc.get("enabled") or not digest.email_configured(self.cfg):
            return
        now = datetime.now()
        if kind == "weekly" and now.strftime("%A").lower() != str(dc.get("day", "Monday")).lower():
            return
        hh, mm = [int(x) for x in str(dc.get("time", "06:30")).split(":")]
        due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now < due or now > due + timedelta(hours=dc.get("send_late_hours", 6)):
            return
        if self.store.get_meta("last_%s_sent" % kind) == now.strftime("%Y-%m-%d"):
            return
        if time.time() - float(self.store.get_meta("last_%s_attempt" % kind, "0") or 0) < 1800:
            return  # failed recently; retry in 30 minutes
        self.store.set_meta("last_%s_attempt" % kind, time.time())
        if time.time() - self.last_refresh() > 1800:
            self.refresh()
        try:
            self.send(kind)
            self.last_error = ""
        except Exception as e:
            self.last_error = "%s email failed: %s" % (kind.title(), e)
            log.error(self.last_error)

    def scheduler(self):
        time.sleep(2)
        while True:
            try:
                self.reload()
                if time.time() - self.last_refresh() >= self.cfg.get("refresh_minutes", 60) * 60:
                    self.refresh()
                self.check_digest("weekly")
                self.check_digest("daily")
            except Exception:
                log.exception("Scheduler error")
            time.sleep(60)

    def status(self):
        lr = self.last_refresh()
        summ = self.store.get_meta("last_refresh_summary")
        e = self.cfg.get("email", {})
        return {
            "location": self.cfg.get("location", {}),
            "last_refresh": lr,
            "next_refresh": (lr + self.cfg.get("refresh_minutes", 60) * 60) if lr else None,
            "refreshing": fetcher.is_refreshing(),
            "last_summary": json.loads(summ) if summ else None,
            "email_configured": digest.email_configured(self.cfg),
            "email_to": [t for t in (e.get("to") or []) if t],
            "daily": self.cfg.get("daily_digest", {}),
            "weekly": self.cfg.get("weekly_digest", {}),
            "last_daily_sent": float(self.store.get_meta("last_daily_sent_at", "0") or 0),
            "last_weekly_sent": float(self.store.get_meta("last_weekly_sent_at", "0") or 0),
            "legiscan": bool((self.cfg.get("legiscan_api_key") or "").strip()),
            "last_error": self.last_error,
            "feeds": self.store.feed_statuses(),
            "tier_labels": {t: analysis.tier_label(t, self.cfg) for t in fetcher.NEWS_TIERS},
        }


STATIC_TYPES = {"manifest.json": "application/manifest+json", "icon-180.png": "image/png",
                "icon-512.png": "image/png"}


def make_handler(app):
    static_dir = os.path.join(BASE, "static")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body)
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(p.query)
            try:
                if p.path in ("/", "/index.html"):
                    with open(os.path.join(static_dir, "index.html"), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                name = p.path.lstrip("/")
                if name in STATIC_TYPES and os.path.isfile(os.path.join(static_dir, name)):
                    with open(os.path.join(static_dir, name), "rb") as f:
                        return self._send(200, f.read(), STATIC_TYPES[name])
                if p.path == "/api/news":
                    hours = int(q.get("hours", ["24"])[0])
                    return self._send(200, {t: analysis.news_view(app.store, t, hours, 40) for t in fetcher.NEWS_TIERS})
                if p.path == "/api/law":
                    hours = int(q.get("hours", ["168"])[0])
                    topic = q.get("topic", [""])[0] or None
                    return self._send(200, analysis.law_view(app.store, hours, topic))
                if p.path == "/api/status":
                    return self._send(200, app.status())
                if p.path in ("/preview/daily", "/preview/weekly"):
                    _, body, _ = digest.build(p.path.rsplit("/", 1)[1], app.store, app.cfg)
                    return self._send(200, body, "text/html; charset=utf-8")
                return self._send(404, {"error": "not found"})
            except Exception as e:
                log.exception("GET %s failed", self.path)
                return self._send(500, {"error": str(e)})

        def do_POST(self):
            # custom header blocks other websites from triggering actions on this local app
            if self.headers.get("X-NewsDesk") != "1":
                return self._send(403, {"error": "forbidden"})
            p = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(p.query)
            if p.path == "/api/refresh":
                if not fetcher.is_refreshing():
                    threading.Thread(target=app.refresh, daemon=True).start()
                return self._send(200, {"started": True})
            if p.path == "/api/send":
                kind = q.get("kind", ["daily"])[0]
                try:
                    app.send("weekly" if kind == "weekly" else "daily")
                    return self._send(200, {"ok": True})
                except Exception as e:
                    return self._send(200, {"ok": False, "error": str(e)})
            return self._send(404, {"error": "not found"})

    return Handler


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, True would let a second copy bind the same port
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser(description="News Desk")
    ap.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    ap.add_argument("--refresh", action="store_true", help="fetch once and exit")
    ap.add_argument("--send", choices=["daily", "weekly"], help="send a digest now and exit")
    args = ap.parse_args()

    setup_logging()
    app = App()
    port = int(app.cfg.get("server", {}).get("port", 8765))
    url = "http://127.0.0.1:%d/" % port

    if args.refresh:
        print(app.refresh())
        return
    if args.send:
        if time.time() - app.last_refresh() > 1800:
            app.refresh()
        app.send(args.send)
        print("Sent %s digest to %s" % (args.send, ", ".join(app.cfg["email"]["to"])))
        return

    try:
        httpd = Server(("127.0.0.1", port), make_handler(app))
    except OSError:
        log.info("News Desk is already running at %s", url)
        if args.open:
            webbrowser.open(url)
        return

    threading.Thread(target=app.scheduler, daemon=True).start()
    log.info("News Desk running at %s", url)
    if args.open:
        threading.Timer(1.0, webbrowser.open, [url]).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
