"""Groups articles about the same story across outlets and measures perspective balance."""
import re
import time

LEAN_ORDER = ["Left", "Lean Left", "Center", "Lean Right", "Right", "Local", "Official", "Trade", "Unrated"]
LEFT = {"Left", "Lean Left"}
RIGHT = {"Lean Right", "Right"}

LAW_ORDER = [("LA", "Louisiana"), ("US", "Federal"), ("TN", "Tennessee"), ("AL", "Alabama"), ("MS", "Mississippi")]
TOPICS = [("employment", "Employment law"), ("construction", "Construction law"), ("insurance", "Insurance")]

STOP = set("""a an the and or but of to in on for with at by from as is are was were be been being it its this that
these those after before over under into onto new says say said will would could can may might about amid than more
most up out not no his her their they he she we you our your who what when where why how has have had just now
first last year years day days week news video watch live update updates report reports via get gets got make makes
one two three amp per s t""".split())


def side(lean):
    if lean in LEFT:
        return "left"
    if lean in RIGHT:
        return "right"
    if lean == "Center":
        return "center"
    return "other"


def tokens(title):
    words = re.findall(r"[a-z0-9]+", title.lower().replace("'", ""))
    return set(w for w in words if len(w) > 2 and w not in STOP)


def _similar(a, b):
    inter = len(a & b)
    if inter < 2:
        return False
    jac = inter / float(len(a | b))
    ovl = inter / float(min(len(a), len(b)))
    return jac >= 0.34 or (inter >= 3 and ovl >= 0.6) or (inter >= 4 and ovl >= 0.5)


# Which outlet's headline represents a story: neutral/known sources first, unknown sites last.
REP_PRIORITY = {"Center": 0, "Official": 1, "Local": 2, "Trade": 3, "Lean Left": 4, "Lean Right": 4,
                "Left": 5, "Right": 5, "Unrated": 6}
OVERVIEW_PRIORITY = {"Center": 0, "Official": 0, "Local": 1, "Trade": 1, "Lean Left": 2, "Lean Right": 2,
                     "Left": 3, "Right": 3, "Unrated": 3}

JUNK_RE = re.compile(r"(the post .{0,200}? appeared first on .*$|continue reading.*$|read more.*$|\[(?:…|\.\.\.)\]\s*$"
                     r"|click here.*$|subscribe .*$)", re.I)
SENT_RE = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"”']))\s+(?=[A-Z“\"])")


ABBREV = set("""mr mrs ms dr st jr sr rep reps sen sens gov lt col gen sgt capt no vs inc corp co ltd dept
u.s u.k d.c a.m p.m jan feb mar apr jun jul aug sep sept oct nov dec la ala miss tenn calif fla tex ga ky""".split())


def sentences(text):
    """Split into sentences without breaking after abbreviations like 'Rep.' or 'Calif.'."""
    out = []
    for part in SENT_RE.split(text):
        if out:
            last = out[-1].rstrip("\"”'").rsplit(" ", 1)[-1].rstrip(".").lower().strip("(")
            if last in ABBREV or (len(last) == 1 and last.isalpha()):
                out[-1] += " " + part
                continue
        out.append(part)
    return out


def clean_overview(text, title):
    t = JUNK_RE.sub("", text or "").strip(" -–—|")
    if len(t) < 40:
        return ""
    if tokens(t) and tokens(t) <= tokens(title):  # just repeats the headline
        return ""
    if len(t) > 330:
        out = ""
        for s in sentences(t):
            if len(out) + len(s) > 330:
                break
            out = (out + " " + s).strip()
        t = out if len(out) >= 60 else t[:320].rsplit(" ", 1)[0] + "…"
    return t


def pick_overview(members, title):
    best = None
    for m in members:
        o = clean_overview(m.get("summary"), m["title"])
        if not o:
            continue
        key = (OVERVIEW_PRIORITY.get(m["lean"], 3), -min(len(o), 260))
        if best is None or key < best[0]:
            best = (key, o, m["outlet"] or m["feed"])
    return (best[1], best[2]) if best else ("", "")


def framings(members, headline):
    """Each outlet's own headline, when it adds something beyond the main one."""
    seen = [tokens(headline)]
    out = []
    for m in members:
        tk = tokens(m["title"])
        if not tk or any(len(tk ^ s) <= 1 for s in seen):
            continue
        seen.append(tk)
        out.append({"outlet": m["outlet"] or m["feed"], "lean": m["lean"], "title": m["title"], "url": m["url"]})
    return out[:6]


def cluster_items(items):
    """Greedy clustering of items whose headlines describe the same story."""
    clusters = []
    for it in sorted(items, key=lambda x: x["published"], reverse=True):
        tk = tokens(it["title"])
        if not tk:
            continue
        target = None
        for c in clusters:
            if any(_similar(tk, m) for m in c["_tok"][:6]):
                target = c
                break
        if target is None:
            target = {"_tok": [], "members": []}
            clusters.append(target)
        target["_tok"].append(tk)
        target["members"].append(it)

    out = []
    for c in clusters:
        ms = c["members"]
        seen = {}
        for m in sorted(ms, key=lambda x: x["published"]):
            key = (m["outlet"] or m["feed"]).lower()
            if key not in seen:
                seen[key] = m
        uniq = list(seen.values())
        rep = sorted(uniq, key=lambda m: (REP_PRIORITY.get(m["lean"], 6), m["published"]))[0]
        summary, summary_from = pick_overview(uniq, rep["title"])
        sides = {"left": 0, "center": 0, "right": 0, "other": 0}
        for m in uniq:
            sides[side(m["lean"])] += 1
        blind = ""
        rated = sides["left"] + sides["center"] + sides["right"]
        if rated >= 3 and sides["center"] == 0 and sides["other"] < rated:
            if sides["left"] and not sides["right"]:
                blind = "Covered only by left-leaning outlets so far"
            elif sides["right"] and not sides["left"]:
                blind = "Covered only by right-leaning outlets so far"
        out.append({
            "headline": rep["title"],
            "url": rep["url"],
            "summary": summary,
            "summary_from": summary_from,
            "framings": framings(uniq, rep["title"]),
            "published": max(m["published"] for m in ms),
            "first_seen": min(m["published"] for m in ms),
            "topic": rep.get("topic", ""),
            "kind": rep.get("kind", "article"),
            "status": rep.get("status", ""),
            "outlets": [{"outlet": m["outlet"] or m["feed"], "lean": m["lean"], "url": m["url"]}
                        for m in sorted(uniq, key=lambda m: LEAN_ORDER.index(m["lean"])
                                                                if m["lean"] in LEAN_ORDER else 99)],
            "sides": sides,
            "blindspot": blind,
        })
    return out


def rank_clusters(clusters, window_hours):
    now = time.time()
    for c in clusters:
        n = len(c["outlets"])
        perspectives = sum(1 for k in ("left", "center", "right") if c["sides"][k])
        age_h = max(0.0, (now - c["published"]) / 3600.0)
        recency = max(0.0, 1.0 - age_h / max(window_hours, 1))
        c["score"] = round(n + 1.5 * perspectives + 2.0 * recency, 2)
    return sorted(clusters, key=lambda c: (c["score"], c["published"]), reverse=True)


def balance(items):
    counts = {k: 0 for k in LEAN_ORDER}
    outlets = {}
    for it in items:
        lean = it["lean"] if it["lean"] in counts else "Unrated"
        counts[lean] += 1
        outlets.setdefault(lean, set()).add(it["outlet"] or it["feed"])
    return {"counts": counts, "outlets": {k: sorted(v) for k, v in outlets.items()}}


def news_view(store, tier, hours, limit=30):
    since = time.time() - hours * 3600
    items = store.query("news", since, tier=tier)
    clusters = rank_clusters(cluster_items(items), hours)
    return {"tier": tier, "article_count": len(items), "story_count": len(clusters),
            "stories": clusters[:limit], "balance": balance(items)}


KIND_RANK = {"bill": 0, "regulation": 1, "article": 2}


def law_view(store, hours, topic=None, per_group=40):
    since = time.time() - hours * 3600
    result = []
    for code, label in LAW_ORDER:
        items = store.query("law", since, tier=code, topic=topic or None)
        groups = []
        for tcode, tlabel in TOPICS:
            if topic and tcode != topic:
                continue
            ti = [i for i in items if i["topic"] == tcode]
            cl = cluster_items(ti)
            cl.sort(key=lambda c: c["published"], reverse=True)
            groups.append({"topic": tcode, "label": tlabel, "count": len(cl), "entries": cl[:per_group]})
        result.append({"code": code, "label": label, "count": sum(g["count"] for g in groups), "topics": groups})
    return result


TIER_LABELS = {"local": "Local", "state": "State", "national": "United States", "world": "World"}


def tier_label(tier, cfg):
    loc = cfg.get("location", {})
    if tier == "local":
        return "Local — %s" % loc.get("city", "")
    if tier == "state":
        return loc.get("state", "State")
    return TIER_LABELS.get(tier, tier)
