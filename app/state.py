"""Niwa's state: the link-rot table, the scan acknowledgements and the notes promoted to blog drafts (SQLite, NIWA_DB),
and the garden's events.

Garden events (publish, unpublish, garden = growth/confidence/pin changes, suggest, unsuggest) are Niwa's own. New ones are appended to `.garden/events/YYYY-MM.jsonl` in the vault repo (committed with
the garden's batch, union-merged, so they survive a lost /data). Older events from a shared board are read from
`.board/events/*.jsonl` (the same event shapes). The link table is rebuildable: a fresh one re-checks every link. The
promoted table isn't: it is the one record of which note became which blog draft (never kept in the vault or the
blog), so a lost one only drops the "Draft in the blog" and "Became a blog post" lines.
"""
import datetime
import glob
import json
import os
import sqlite3
import threading

GARDEN_TYPES = ("publish", "unpublish", "garden", "suggest", "unsuggest")
EVENT_TEXT = ("card", "path", "actor", "agent", "body")
EVENTS_DIR = ".garden/events"
SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    url TEXT PRIMARY KEY, first_seen TEXT, last_checked TEXT, status TEXT, http INTEGER, fails INTEGER,
    archive_url TEXT, archived_at TEXT, backend TEXT, died_at TEXT, notes TEXT,
    private_url TEXT, private_at TEXT, private_backend TEXT, private_checked TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS acks (rel TEXT, digest TEXT, at TEXT, actor TEXT, PRIMARY KEY (rel, digest));
CREATE TABLE IF NOT EXISTS promoted (slug TEXT PRIMARY KEY, draft TEXT, sha TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS unpublishing (rel TEXT PRIMARY KEY, base TEXT, at TEXT, why TEXT);
"""


def readable(ev):
    """Whether a line of an events file is a garden event the pages can show. Anyone who can write to the vault can write
    one, so a line of another shape is skipped, never an error on every page that lists events."""
    if not isinstance(ev, dict) or ev.get("type") not in GARDEN_TYPES or not isinstance(ev.get("ts"), str):
        return False
    try:
        datetime.datetime.fromisoformat(ev["ts"])
    except ValueError:
        return False
    changes = ev.get("changes")
    return all(isinstance(ev.get(k), (str, type(None))) for k in EVENT_TEXT) and (changes is None or isinstance(
        changes, dict) and all(isinstance(v, list) and len(v) == 2 and all(
            isinstance(x, (str, int, float, type(None))) for x in v) for v in changes.values()))


class State:
    def __init__(self, db_path, repo):
        self.repo = repo
        self.lock = threading.Lock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._events, self._events_key = [], None
        self.links_version = 0      # bumped by every link_set, so readers can cache the table

    # -- links (used by links.py) -------------------------------------------------------------------------------

    def link(self, url):
        rows = self.links("url = ?", (url,), 1)
        return rows[0] if rows else None

    def links(self, where="", args=(), limit=100000):
        with self.lock:
            cur = self.db.execute("SELECT * FROM links %s ORDER BY first_seen LIMIT ?" % (("WHERE " + where) if where else ""),
                                  (*args, limit))
            keys = [d[0] for d in cur.description]
            rows = cur.fetchall()
        return [dict(zip(keys, r)) for r in rows]

    def link_set(self, url, **fields):
        with self.lock, self.db:
            self.links_version += 1
            cur = self.db.execute("SELECT url FROM links WHERE url = ?", (url,)).fetchone()
            if cur:
                if fields:
                    self.db.execute("UPDATE links SET %s WHERE url = ?" % ", ".join("%s = ?" % k for k in fields),
                                    (*fields.values(), url))
            else:
                cols = ["url"] + list(fields)
                self.db.execute("INSERT INTO links (%s) VALUES (%s)" % (", ".join(cols), ", ".join("?" * len(cols))),
                                (url, *fields.values()))

    # -- acknowledgements: the scan findings the owner published anyway (garden.py's hold) ----------------------

    def ack(self, rel, digest, actor):
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO acks (rel, digest, at, actor) VALUES (?, ?, ?, ?)",
                            (rel, digest, now, actor))

    def acks(self):
        """{rel: {digest, …}}"""
        with self.lock:
            rows = self.db.execute("SELECT rel, digest FROM acks").fetchall()
        out = {}
        for rel, d in rows:
            out.setdefault(rel, set()).add(d)
        return out

    # -- Unpublish, until the vault's remote has it (writer.settle) -----------------------------------------------

    def unpublishing(self):
        """{rel: {"base", "at", "why"}}: the notes the owner unpublished whose edit isn't known to be upstream yet. base:
        upstream's commit at the press. why: what keeps Niwa from making the edit again, while the note is public."""
        with self.lock:
            rows = self.db.execute("SELECT rel, base, at, why FROM unpublishing ORDER BY rel").fetchall()
        return {r[0]: dict(zip(("base", "at", "why"), r[1:])) for r in rows}

    def set_unpublishing(self, rel, base, at="", why=""):
        at = at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO unpublishing (rel, base, at, why) VALUES (?, ?, ?, ?)",
                            (rel, base, at, why))

    def drop_unpublishing(self, rel):
        with self.lock, self.db:
            self.db.execute("DELETE FROM unpublishing WHERE rel = ?", (rel,))

    # -- Promote to post: which note became which blog draft (niwa.py's /blog/promote) ----------------------------

    def set_promoted(self, slug, draft, sha):
        """Remember that the note `slug` became the blog draft `draft`, added in commit `sha` (the latest promote of a
        note replaces an earlier one)."""
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO promoted (slug, draft, sha, at) VALUES (?, ?, ?, ?)",
                            (slug, draft, sha, now))

    def promoted(self, slug):
        """{"draft", "sha", "at"} for a promoted note, or None."""
        with self.lock:
            row = self.db.execute("SELECT draft, sha, at FROM promoted WHERE slug = ?", (slug,)).fetchone()
        return dict(zip(("draft", "sha", "at"), row)) if row else None

    # -- garden events --------------------------------------------------------------------------------------------

    def _files(self):
        return sorted(glob.glob(os.path.join(self.repo, ".board", "events", "*.jsonl"))) + \
            sorted(glob.glob(os.path.join(self.repo, EVENTS_DIR, "*.jsonl")))

    def load_events(self):
        """Every garden event (history from .board/events + Niwa's .garden/events), oldest first; cached until the
        files change."""
        files = self._files()
        key = tuple((f, os.path.getmtime(f), os.path.getsize(f)) for f in files)
        if key == self._events_key:
            return self._events
        out, seen = [], set()
        for f in files:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line in seen:
                        continue
                    seen.add(line)
                    try:
                        ev = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if readable(ev):
                        out.append(ev)
        out.sort(key=lambda ev: ev.get("ts", ""))
        self._events, self._events_key = out, key
        return out

    def events(self, card=None, limit=50, since=None, until=None, etype=None):
        """Konbini's store.events signature: newest first."""
        out = []
        for ev in reversed(self.load_events()):
            ts = ev.get("ts", "")
            if (card and ev.get("card") != card) or (etype and ev.get("type") != etype) or \
                    (since and ts < since) or (until and ts >= until):
                continue
            out.append(ev)
            if len(out) >= limit:
                break
        return out

    def add_event(self, etype, actor, agent, **data):
        now = datetime.datetime.now(datetime.timezone.utc)
        ev = {"ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "card": data.get("path", ""), "type": etype,
              "actor": actor, "agent": agent}
        ev.update({k: v for k, v in data.items() if v not in (None, "", [], {})})
        d = os.path.join(self.repo, EVENTS_DIR)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, now.strftime("%Y-%m") + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev
