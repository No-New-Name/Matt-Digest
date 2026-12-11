"""Cloud mode: fetch everything, send any email that's due, and write a static website to ./site.
GitHub Actions runs this on a schedule and publishes ./site with GitHub Pages."""
import json
import os
import shutil
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import analysis  # noqa: E402
import digest  # noqa: E402
import fetcher  # noqa: E402
from newsdesk import App, setup_logging  # noqa: E402

NEWS_HOURS = [24, 72, 168]
LAW_HOURS = [24, 168, 720, 1080]


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))


def main():
    setup_logging()
    app = App()
    app.refresh()
    for kind in ("weekly", "daily"):
        app.check_digest(kind)

    out = os.path.join(BASE, "site")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(os.path.join(out, "data"))

    static = os.path.join(BASE, "static")
    with open(os.path.join(static, "index.html"), encoding="utf-8") as f:
        page = f.read()
    page = page.replace("<script>", "<script>window.STATIC_SITE=true;</script>\n<script>", 1)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    for name in ("manifest.json", "icon-180.png", "icon-512.png"):
        if os.path.exists(os.path.join(static, name)):
            shutil.copy(os.path.join(static, name), os.path.join(out, name))

    for h in NEWS_HOURS:
        write_json(os.path.join(out, "data", "news-%d.json" % h),
                   {t: analysis.news_view(app.store, t, h, 40) for t in fetcher.NEWS_TIERS})
    for h in LAW_HOURS:
        write_json(os.path.join(out, "data", "law-%d.json" % h), analysis.law_view(app.store, h, None))

    status = app.status()
    status["email_to"] = []          # the site is public: never publish email addresses
    status["static"] = True
    status["generated"] = time.time()
    write_json(os.path.join(out, "data", "status.json"), status)

    for kind in ("daily", "weekly"):
        _, body, _ = digest.build(kind, app.store, app.cfg)
        with open(os.path.join(out, kind + ".html"), "w", encoding="utf-8") as f:
            f.write(body)
    with open(os.path.join(out, ".nojekyll"), "w") as f:
        f.write("")
    print("Site written to", out)


if __name__ == "__main__":
    main()
