"""The blog: a second source Niwa reads (Machiya's docs/contracts/blog.md).

The blog is a Jekyll repository that is also an Obsidian vault. Niwa keeps a bare clone of it (NIWA_BLOG_REPO_DIR) and
fetches two branches as often as it polls the vault: `main` (what the author writes, drafts included) and `publish` (what
the public host serves). Every post's state comes from the files in those two trees:

  draft          _drafts/<name>.md, `published` false or absent
  ready          _drafts/<name>.md, `published: true` (the blog's prepare step makes it a held post next)
  held           _posts/YYYY-MM-DD-<slug>.md at `published: false`, not on publish (waiting for its publish approval)
  unpublishing   the same, but still on publish (the next publish removes it)
  live           _posts/YYYY-MM-DD-<slug>.md (or .html) with no `published: false`

Read-only by construction: the clone is bare (no working tree to commit from), its push URL is a dead end, and every git
call goes through BlogRepo.git, which runs only the read verbs in READ_ONLY_GIT. Nothing here edits the blog, commits
to it or pushes it. The deploy key (NIWA_BLOG_SSH_KEY_FILE) is the clone's own core.sshCommand; the vault's
GIT_SSH_COMMAND is dropped from these calls, since git would let it win.

Niwa's two writes, the owner's Publish on a draft and Promote to post on a garden note, are blogpublish.py's, with
their own key (NIWA_BLOG_WRITE_KEY_FILE) and their own verbs; they read through this clone and write nothing into it.
"""
import datetime
import os
import re
import shlex
import subprocess
import threading
import time

import yaml

POSTS, DRAFTS, ATTACHMENTS = "_posts/", "_drafts/", "_attachments/"
MAIN, PUBLISH = "main", "publish"
REFS = {MAIN: "refs/remotes/origin/main", PUBLISH: "refs/remotes/origin/publish"}
# The only git verbs Niwa runs on the blog clone. init and config touch the local clone; fetch and ls-remote read the
# remote; the rest read objects (log follows a promoted draft to its post). No add, commit, push, merge, rebase,
# checkout, reset or update-ref.
READ_ONLY_GIT = ("init", "config", "ls-remote", "fetch", "rev-parse", "ls-tree", "cat-file", "log")
NO_PUSH = "no-push://niwa-never-pushes-the-blog"     # remote.origin.pushurl: a stray push fails before it connects
POST_NAME = re.compile(r"(\d{4})-(\d{2})-(\d{2})-(.+)\.(md|markdown|html)\Z")
SHA_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
CONFLICT_COPY = re.compile(r"\((?:phone )?conflict\b", re.I)    # sync-conflict copies are never published
FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
LIVE_ROWS = 20          # the Blog tab lists this many recent live posts
STATES = ("held", "unpublishing", "ready", "draft", "live")


class BlogError(Exception):
    pass


# ssh's lines that say what went wrong, most telling first: git's last line ("...and the repository exists.") reads like
# a key problem whatever the cause.
TELLING = ("Host key verification failed", "Permission denied", "Could not resolve", "Connection refused", "not found")


def telling_line(stderr, fallback):
    """The line of git's stderr that says what went wrong: the first that matches TELLING (in its order), else the
    first non-empty one that isn't ssh's note about a newly added host key; at most 200 characters."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    for needle in TELLING:
        for line in lines:
            if needle.lower() in line.lower():
                return line[:200]
    lines = [line for line in lines if not line.startswith("Warning: Permanently added")] or lines
    return (lines[0] if lines else fallback)[:200]


def host_key_options(command):
    """UserKnownHostsFile and StrictHostKeyChecking from an ssh command line (GIT_SSH_COMMAND), as ["-o", "K=V", ...]:
    nothing else of it, and never StrictHostKeyChecking=no or off, so the blog clone checks host keys the way the vault
    clone does. [] when it has neither or doesn't parse."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        return []
    found = {}
    for i, word in enumerate(words):
        if word == "-o" and i + 1 < len(words):
            opt = words[i + 1]
        elif word.startswith("-o") and len(word) > 2:
            opt = word[2:]
        else:
            continue
        key, _, value = opt.replace("=", " ", 1).partition(" ")
        key, value = key.strip().lower(), value.strip()
        if key == "userknownhostsfile" and value:
            found.setdefault("UserKnownHostsFile", value)
        elif key == "stricthostkeychecking" and value.lower() in ("yes", "accept-new", "ask"):
            found.setdefault("StrictHostKeyChecking", value.lower())
    return [w for k in ("UserKnownHostsFile", "StrictHostKeyChecking") if k in found for w in ("-o", "%s=%s" % (k, found[k]))]


def credentials_in(url):
    """True when a clone URL carries a password or token (scheme://user:secret@host): Niwa refuses those, so no secret
    reaches an argv, a log line or the clone's config."""
    return bool(re.match(r"[A-Za-z][\w+.-]*://[^/@]*:[^/@]*@", url or ""))


def preview_prefix(value):
    """NIWA_BLOG_PREVIEW_URL: an http(s) address, maybe with a path, no query, fragment or credentials; no trailing /.
    "" when unset. Anything else raises BlogError with the reason and never the value, since a mistyped address may
    carry a password; Niwa then runs with previews off (niwa.py says why it doesn't refuse to start)."""
    from urllib.parse import urlsplit
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    try:
        u = urlsplit(value)
        host = u.hostname
    except ValueError:
        raise BlogError("it isn't a valid address") from None
    if u.scheme not in ("http", "https"):
        raise BlogError("it must start with http:// or https://")
    if "@" in u.netloc:
        raise BlogError("it must not carry a user name or password")
    if not host:
        raise BlogError("it has no host name")
    if u.query or u.fragment:
        raise BlogError("it must not have a query (?) or a fragment (#)")
    return value


def slugify(text):
    """The blog's slug rule (what its prepare step uses): lowercase, punctuation dropped, spaces and dashes to one dash."""
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    return re.sub(r"[-\s]+", "-", slug)


def front_matter(text):
    """(fields, ok): the YAML front matter as a dict; ok is False when it is there but doesn't parse."""
    m = FRONT.match(text.lstrip("\ufeff"))
    if not m:
        return {}, True
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return {}, False
    return (data, True) if isinstance(data, dict) else ({}, False)


def flag(fm, text, value):
    """Whether `published` says `value` (true or false), as Jekyll and the blog's tools read it; for front matter that
    doesn't parse, the raw line decides (as the blog's publish step does)."""
    if "published" in fm:
        v = fm["published"]
        return v is value or str(v).strip().lower() == str(value).lower()
    m = FRONT.match(text.lstrip("\ufeff"))
    return bool(m and re.search(r"(?mi)^published:[ \t]*[\"']?%s\b" % str(value).lower(), m.group(1)))


def tags_of(fm):
    """A post's tags: one space-separated line, or a YAML list in a draft (Obsidian's Properties panel writes one)."""
    tags = fm.get("tags") or ""
    tags = tags if isinstance(tags, list) else str(tags).replace(",", " ").split()
    return [str(t).strip().lower().lstrip("#") for t in tags if str(t).strip()]


def text_of(value):
    return "" if value is None else str(value).strip()


def permalink(value):
    """A post address from front matter (`permalink:` or a `redirect_from` entry): a path with a leading /, or "" when
    it is empty or not a path (a full URL, a list, a number)."""
    if not isinstance(value, str) or not value.strip():
        return ""
    value = value.strip()
    if "://" in value or value.startswith("//") or any(c.isspace() for c in value):
        return ""
    return value if value.startswith("/") else "/" + value


def match_key(path):
    """A post address as the cross-links compare them: with a trailing /, so /blog/2008/notes and /blog/2008/notes/
    are the same post. "" stays ""."""
    if not path:
        return ""
    return path if path.endswith("/") else path + "/"


class Post:
    """One post or draft as the Blog tab shows it."""

    def __init__(self, path, text, state, title, date, slug, fm, parsed, blob=""):
        self.path, self.text, self.state, self.blob = path, text, state, blob     # blob: its sha on main
        self.title, self.date, self.slug = title, date, slug
        self.fm, self.parsed = fm, parsed
        self.category = text_of(fm.get("category"))
        self.description = text_of(fm.get("description"))
        self.tags = tags_of(fm)

    @property
    def url(self):
        """The post's address on the blog: its `permalink:` when it has one (a few old posts), as written but with a
        leading /, else /blog/YYYY/<slug>/."""
        own = permalink(self.fm.get("permalink"))
        return own or "/blog/%s/%s/" % (self.date[:4], self.slug)

    @property
    def addresses(self):
        """Every address a link to this post may use, as match_key() gives them: its URL, then each `redirect_from`
        entry (an old URL of the same post)."""
        old = self.fm.get("redirect_from")
        old = old if isinstance(old, list) else [old]
        out = [match_key(self.url)]
        for value in old:
            key = match_key(permalink(value))
            if key and key not in out:
                out.append(key)
        return out

    def __repr__(self):
        return "<Post %s %s>" % (self.state, self.path)


def classify(path, text, on_publish, today=None, blob=""):
    """A Post for a file in main's tree, or None when it isn't a post or draft Niwa lists."""
    name = path.rsplit("/", 1)[-1]
    if CONFLICT_COPY.search(name):
        return None
    fm, parsed = front_matter(text)
    if path.startswith(DRAFTS):
        if not name.endswith(".md"):
            return None
        stem = name[:-3]
        title = text_of(fm.get("title")) or stem
        date = text_of(fm.get("date"))[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            date = (today or datetime.date.today()).isoformat()        # prepare uses its run date
        slug = slugify(text_of(fm.get("slug")) or title)
        state = "ready" if flag(fm, text, True) else "draft"
        return Post(path, text, state, title, date, slug, fm, parsed, blob)
    if path.startswith(POSTS):
        m = POST_NAME.match(name)
        if not m:
            return None
        date, slug = "%s-%s-%s" % m.group(1, 2, 3), m.group(4)
        title = text_of(fm.get("title")) or slug
        if flag(fm, text, False):
            state = "unpublishing" if on_publish else "held"
        else:
            state = "live"
        return Post(path, text, state, title, date, slug, fm, parsed, blob)
    return None


class BlogRepo:
    """The blog's bare clone: fetched, read, never written."""

    def __init__(self, url, path, key_file="", known_hosts=""):
        if credentials_in(url):
            raise SystemExit("niwa: NIWA_BLOG_REPO_URL must not carry a password or token; use an ssh URL with "
                             "NIWA_BLOG_SSH_KEY_FILE")
        self.url, self.path, self.key_file = url, path, (key_file or "").strip()
        self.known_hosts = (known_hosts or "").strip()      # NIWA_BLOG_SSH_KNOWN_HOSTS
        self.heads = {MAIN: "", PUBLISH: ""}     # what the last fetch found
        self.last_fetch = 0.0
        self.error = ""
        self.lock = threading.Lock()
        self._blobs = {}          # blob sha -> text (immutable)
        self._posts, self._posts_key = [], None
        self._follows = {}        # (main, since, draft) -> follow()'s answer, which only a new main changes

    # -- git, read verbs only ---------------------------------------------------------------------------------------

    def env(self):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        if self.key_file:
            env.pop("GIT_SSH_COMMAND", None)      # it would win over the clone's own core.sshCommand
        return env

    def git(self, *args, input=None, check=True):
        if not args or args[0] not in READ_ONLY_GIT:
            raise BlogError("niwa never runs git %s on the blog" % (args[0] if args else ""))
        argv = ["git", "init", "--bare", "-q", self.path] if args[0] == "init" else ["git", "-C", self.path, *args]
        r = subprocess.run(argv, capture_output=True, input=input, env=self.env(), timeout=600)
        if check and r.returncode:
            raise BlogError(telling_line((r.stderr or b"").decode("utf-8", "replace"), "git %s failed" % args[0]))
        return r.stdout

    def ssh_command(self):
        """The clone's core.sshCommand: its own key, and the host keys from NIWA_BLOG_SSH_KNOWN_HOSTS, else from the
        vault's GIT_SSH_COMMAND (env() drops that, and a host whose known-hosts file is named only there would fail
        "Host key verification failed"), else ssh's defaults."""
        hosts = ["-o", "UserKnownHostsFile=" + self.known_hosts] if self.known_hosts else \
            host_key_options(os.environ.get("GIT_SSH_COMMAND"))
        return " ".join(["ssh -i", shlex.quote(self.key_file), "-o IdentitiesOnly=yes -o BatchMode=yes"]
                        + [shlex.quote(w) for w in hosts])

    def prepare(self):
        """The bare clone and its remote: made once, its settings put back every time (so an edit can't turn it into a
        writer). Local config only: nothing here reaches the blog."""
        if not os.path.exists(os.path.join(self.path, "HEAD")):
            os.makedirs(self.path, exist_ok=True)
            self.git("init")
        want = [("remote.origin.url", self.url), ("remote.origin.pushurl", NO_PUSH)]
        if self.key_file:
            want.append(("core.sshCommand", self.ssh_command()))
        for key, value in want:
            if self.git("config", "--get", key, check=False).decode().strip() != value:
                self.git("config", key, value)
        if not self.key_file:
            self.git("config", "--unset", "core.sshCommand", check=False)
        self.git("config", "--unset-all", "remote.origin.fetch", check=False)     # fetch() names its refs itself

    def sync(self):
        """Fetch main and publish when the remote's heads moved. Sets `error` (a short line, no credentials) instead of
        raising, so a page can say what went wrong."""
        with self.lock:
            try:
                self.prepare()
                out = self.git("ls-remote", "--heads", "origin", MAIN, PUBLISH).decode()
                remote = {}
                for line in out.splitlines():
                    sha, _, ref = line.partition("\t")
                    if ref in ("refs/heads/" + MAIN, "refs/heads/" + PUBLISH):
                        remote[ref[11:]] = sha
                if MAIN not in remote:
                    raise BlogError("the blog has no %s branch" % MAIN)
                have = {b: self.rev(REFS[b]) for b in (MAIN, PUBLISH)}
                todo = ["+refs/heads/%s:%s" % (b, REFS[b]) for b, sha in remote.items() if have.get(b) != sha]
                if todo:
                    self.git("fetch", "--no-tags", "-q", "origin", *todo)
                self.heads = {MAIN: remote[MAIN], PUBLISH: remote.get(PUBLISH, "")}    # no publish branch yet: nothing live
                self.last_fetch, self.error = time.time(), ""
            except (BlogError, OSError, subprocess.SubprocessError) as err:
                self.error = str(err)[:200]
                print("niwa: blog: %s" % self.error, flush=True)
        return not self.error

    def worker(self, every, after=None):
        """Fetch every `every` seconds; after(), if given, runs after each fetch (the publish-card state), and its
        failure never stops the fetches."""
        while True:
            self.sync()
            if after is not None:
                try:
                    after()
                except Exception as err:
                    print("niwa: blog: %s" % str(err)[:200], flush=True)
            time.sleep(every)

    def rev(self, ref):
        return self.git("rev-parse", "--verify", "-q", ref + "^{commit}", check=False).decode().strip()

    def tree(self, sha, prefixes=(POSTS, DRAFTS)):
        """{path: blob sha} of a commit's files under the prefixes."""
        return {path: blob for path, (_, blob) in self.entries(sha, prefixes).items()}

    def entries(self, sha, prefixes=(POSTS, DRAFTS)):
        """{path: (mode, blob sha)} of a commit's files under the prefixes."""
        if not sha:
            return {}
        out = {}
        for entry in self.git("ls-tree", "-r", "-z", sha, "--", *[p.rstrip("/") for p in prefixes]).split(b"\0"):
            if not entry:
                continue
            meta, _, path = entry.partition(b"\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == b"blob":
                out[path.decode("utf-8", "replace")] = (parts[0].decode(), parts[2].decode())
        return out

    def raw(self, sha):
        """A blob's bytes, exactly as git has them (the Publish edit works on these, never on decoded text)."""
        return self.git("cat-file", "blob", sha)

    def taken(self, sha, paths):
        """The paths of `paths` that a commit already has, compared without case (the blog is also an Obsidian vault,
        on a phone whose file system ignores it), and any path whose folder is a file there. Promote adds only paths
        this leaves out."""
        want = {p.lower(): p for p in paths}
        folders = {p.rsplit("/", 1)[0].lower() for p in paths if "/" in p}
        tops = sorted({p.split("/", 1)[0] for p in paths if "/" in p})
        have = self.entries(sha, tuple(t + "/" for t in tops)) if tops else {}
        out = set()
        for path in have:
            low = path.lower()
            if low in want:
                out.add(want[low])
            if low in folders:                     # a file where a folder must be: every path under it is taken
                out.update(p for p in paths if p.lower().startswith(low + "/"))
        return sorted(out)

    def follow(self, since, draft):
        """Where a draft Niwa added in commit `since` went on main: ("draft", path) while main has it, ("post", post
        path, commit) once the first commit after `since` that removed it also added its post under _posts/ (the blog's
        prepare step does both in one change, and names the post by the draft's slug), or None (removed without its
        post, or history Niwa can't read). Reads the clone's history only."""
        head = self.heads.get(MAIN)
        if not head or not SHA_RE.match(since or ""):
            return None
        key = (head, since, draft)
        if key not in self._follows:
            if len(self._follows) > 1000:
                self._follows.clear()
            self._follows[key] = self._follow(head, since, draft)
        return self._follows[key]

    def _follow(self, head, since, draft):
        if draft in self.tree(head, (DRAFTS,)):
            return ("draft", draft)
        out = self.git("log", "--format=%H", "--no-renames", "--diff-filter=D", "%s..%s" % (since, head), "--",
                       ":(literal)" + draft, check=False).decode().split()
        if not out:
            return None
        gone = out[-1]                             # the first removal after Niwa added it
        # -z: a path as it is. Without it git quotes and escapes one that isn't ASCII, and no post is found.
        changes = self.git("log", "-1", "--format=", "--name-status", "--no-renames", "-z", gone,
                           check=False).decode("utf-8", "replace").strip("\n").split("\0")
        added = [path for status, path in zip(changes[::2], changes[1::2])
                 if status == "A" and path.startswith(POSTS) and POST_NAME.match(path.rsplit("/", 1)[-1])]
        if not added:
            return None
        before = self.git("cat-file", "blob", "%s^:%s" % (gone, draft), check=False).decode("utf-8", "replace")
        was = classify(draft, before, False)            # the draft as prepare last saw it: its slug names the post
        added = [p for p in added if was and POST_NAME.match(p.rsplit("/", 1)[-1]).group(4) == was.slug]
        return ("post", added[0], gone) if len(added) == 1 else None

    def blobs(self, shas):
        """{sha: text} for blobs, read once each (git cat-file --batch)."""
        todo = sorted({s for s in shas if s not in self._blobs})
        if todo:
            out = self.git("cat-file", "--batch", input="".join(s + "\n" for s in todo).encode())
            pos = 0
            for sha in todo:
                end = out.index(b"\n", pos)
                header = out[pos:end].split()
                if len(header) < 3 or header[1] == b"missing":
                    pos = end + 1
                    continue
                size = int(header[2])
                self._blobs[sha] = out[end + 1:end + 1 + size].decode("utf-8", "replace")
                pos = end + 1 + size + 1
        return {s: self._blobs.get(s, "") for s in shas}

    # -- the posts ------------------------------------------------------------------------------------------------------

    def posts(self, today=None):
        """Every post and draft on main, as Posts, newest first; [] before the first fetch."""
        key = (self.heads[MAIN], self.heads[PUBLISH], (today or datetime.date.today()).isoformat())
        if key == self._posts_key:
            return self._posts
        if not self.heads[MAIN]:
            return []
        with self.lock:
            main = self.tree(self.heads[MAIN])
            published = set(self.tree(self.heads[PUBLISH], (POSTS,)))
            texts = self.blobs(main.values())
            posts = [classify(path, texts[sha], path in published, today, sha) for path, sha in sorted(main.items())]
            posts = sorted((p for p in posts if p), key=lambda p: (p.date, p.path), reverse=True)
            self._posts, self._posts_key = posts, key
        return posts

    def listed(self, today=None):
        """What the Blog tab lists: {state: [Post]}, every post that isn't live and the LIVE_ROWS most recent live ones."""
        out = {s: [] for s in STATES}
        for p in self.posts(today):
            if p.state != "live" or len(out["live"]) < LIVE_ROWS:
                out[p.state].append(p)
        return out

    def status(self, owner=False):
        if not owner:
            return {"on": True, "ok": not self.error}
        return {"on": True, "ok": not self.error, "main": self.heads[MAIN] or None, "publish": self.heads[PUBLISH] or None,
                "last_fetch": datetime.datetime.fromtimestamp(self.last_fetch, datetime.timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ") if self.last_fetch else None, "error": self.error or None}


# -- findings: the scan and the link check, for the Blog tab ---------------------------------------------------------

class LinkSource:
    """What links.Links reads, over the blog's listed posts: index() and notes {path: note}. Every listed post counts,
    so its links are checked; the blog's Links has no archive backend, so nothing goes to archive.org from here."""

    class Note:
        published = True

        def __init__(self, post):
            self.rel, self.text = post.path, post.text

    def __init__(self, blog):
        self.blog = blog
        self.notes = {}

    def index(self):
        self.notes = {p.path: self.Note(p) for ps in self.blog.listed().values() for p in ps}


def link_findings(post, records):
    """Link findings for a post from its link records: [(line, "warn", rule, message, url)] for dead links."""
    out = []
    for r in records:
        if r.get("status") != "dead":
            continue
        at = post.text.find(r["url"])
        line = post.text.count("\n", 0, at) + 1 if at >= 0 else 0
        code = r.get("http")
        out.append((line, "warn", "dead-link", "a dead link%s" % (" (HTTP %d)" % code if code else ""), r["url"]))
    return sorted(out)


def findings(post, deny=None, links=None):
    """What the Blog tab shows for a post: the scan (not for live posts) and its dead links, as
    [(line, severity, rule, message, url)], url "" for a scan finding. Severities are the blog's, as `niwa check` gives
    them: a tailnet name is an error, since a blog post is public."""
    import check
    import garden
    out = [] if post.state == "live" else [
        (line, "error" if rule in check.PUBLIC_ERRORS else sev, rule, message, "")
        for line, sev, rule, message in garden.scan_lines(post.text, deny, not post.path.lower().endswith(".html"))]
    if not post.parsed and post.state != "live":
        out.insert(0, (1, "error", "front-matter", "front matter that doesn't parse", ""))
    if links is not None:
        out += link_findings(post, links.for_note(post.path))
    return out
