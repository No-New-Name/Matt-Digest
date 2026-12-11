"""SQLite storage for News Desk (works with the SQLite bundled in Python 3.7+)."""
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
    id TEXT PRIMARY KEY,
    section TEXT,      -- 'news' or 'law'
    tier TEXT,         -- news: local|state|national|world ; law: LA|US|TN|AL|MS
    topic TEXT,        -- law: employment|construction|insurance ; news: ''
    kind TEXT,         -- article|regulation|bill
    title TEXT,
    summary TEXT,
    url TEXT,
    outlet TEXT,
    lean TEXT,
    feed TEXT,
    published REAL,
    fetched REAL,
    status TEXT,
    extra TEXT
);
CREATE INDEX IF NOT EXISTS ix_items_sec ON items(section, tier, published);
CREATE TABLE IF NOT EXISTS feed_status(
    name TEXT PRIMARY KEY,
    section TEXT,
    tier TEXT,
    ok INTEGER,
    count INTEGER,
    new_count INTEGER,
    error TEXT,
    checked REAL
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""

COLS = ["id", "section", "tier", "topic", "kind", "title", "summary", "url", "outlet",
        "lean", "feed", "published", "fetched", "status", "extra"]


class Store:
    def __init__(self, path):
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def add_items(self, items):
        """Insert items, ignoring ones already stored. Returns number of new rows."""
        if not items:
            return 0
        rows = [tuple(it.get(c, "") for c in COLS) for it in items]
        with self.lock:
            before = self.conn.total_changes
            self.conn.executemany(
                "INSERT OR IGNORE INTO items(%s) VALUES (%s)" % (",".join(COLS), ",".join("?" * len(COLS))),
                rows)
            self.conn.commit()
            return self.conn.total_changes - before

    def query(self, section, since, tier=None, topic=None, limit=3000):
        sql = "SELECT * FROM items WHERE section=? AND published>=?"
        args = [section, since]
        if tier:
            sql += " AND tier=?"
            args.append(tier)
        if topic:
            sql += " AND topic=?"
            args.append(topic)
        sql += " ORDER BY published DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def set_feed_status(self, name, section, tier, ok, count, new_count, error):
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO feed_status(name,section,tier,ok,count,new_count,error,checked) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (name, section, tier or "", 1 if ok else 0, count, new_count, error or "", time.time()))
            self.conn.commit()

    def feed_statuses(self):
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM feed_status ORDER BY section, tier, name").fetchall()]

    def get_meta(self, k, default=None):
        with self.lock:
            r = self.conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_meta(self, k, v):
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO meta(k,v) VALUES (?,?)", (k, str(v)))
            self.conn.commit()

    def prune(self, news_days, law_days):
        now = time.time()
        with self.lock:
            self.conn.execute("DELETE FROM items WHERE section='news' AND published<?", (now - news_days * 86400,))
            self.conn.execute("DELETE FROM items WHERE section='law' AND published<?", (now - law_days * 86400,))
            self.conn.commit()

    def remove_outlets(self, patterns):
        """Drop stored items from outlets added to the block list later."""
        with self.lock:
            for p in patterns:
                self.conn.execute("DELETE FROM items WHERE lower(outlet) LIKE ?", ("%" + p.lower() + "%",))
            self.conn.commit()

    def counts(self):
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT section, tier, COUNT(*) AS n FROM items GROUP BY section, tier").fetchall()]
