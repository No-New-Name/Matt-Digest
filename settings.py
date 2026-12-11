"""Loads settings: config.json, then config.local.json (private, never uploaded), then environment
variables (used for GitHub Actions secrets)."""
import json
import os


def _merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _merge(a[k], v)
        else:
            a[k] = v
    return a


def load_config(base):
    with open(os.path.join(base, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    local = os.path.join(base, "config.local.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    env = os.environ
    e = cfg.setdefault("email", {})
    if env.get("NEWSDESK_SMTP_USER"):
        e["smtp_user"] = env["NEWSDESK_SMTP_USER"].strip()
    if env.get("NEWSDESK_SMTP_PASSWORD"):
        e["smtp_password"] = env["NEWSDESK_SMTP_PASSWORD"].strip()
    if env.get("NEWSDESK_EMAIL_TO"):
        e["to"] = [x.strip() for x in env["NEWSDESK_EMAIL_TO"].split(",") if x.strip()]
    if env.get("LEGISCAN_API_KEY"):
        cfg["legiscan_api_key"] = env["LEGISCAN_API_KEY"].strip()
    # On GitHub, the site address follows from the repository name (owner/repo -> owner.github.io/repo)
    repo = env.get("GITHUB_REPOSITORY", "")
    if not cfg.get("site_url") and "/" in repo:
        owner, name = repo.split("/", 1)
        cfg["site_url"] = ("https://%s.github.io/" % owner.lower()) + ("" if name.lower() == owner.lower() + ".github.io" else name + "/")
    return cfg
