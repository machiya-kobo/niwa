"""Niwa's two writes to the blog (Machiya's docs/contracts/blog.md, "What Niwa may write"), both on an explicit press
by the owner, with NIWA_BLOG_WRITE_KEY_FILE set:

  Publish, on a draft: that draft's `published` set to `true` and nothing else: its `published` line changed in place,
  or `published: true` added as the front matter's last line. The body and every other byte stay as they were, line
  endings included.
  Promote to post, on a garden note: a new draft and the images it embeds (blogpromote.py builds them), added and
  nothing else: Niwa refuses when any of the paths is already on main, so no file is ever changed or removed.

Each is one commit on the blog's main, on top of the author's latest, pushed to refs/heads/main and nowhere else, never
forced. The blog's prepare step, its publish approval and its release step do the rest; Niwa runs none of them.

Small and auditable by construction:
  - every git call goes through Publisher.git, which runs only the verbs in WRITE_GIT, with the write key as its own
    core.sshCommand on the command line (key file, IdentitiesOnly, BatchMode, the read clone's known-hosts handling)
    and no GIT_* setting from Niwa's environment (GIT_SSH_COMMAND would win over the key), and no git config but the
    read clone's own (a url.<x>.pushInsteadOf in ~/.gitconfig would send the push elsewhere);
  - the one push is `git push --porcelain --no-verify <blog url> <commit>:refs/heads/main` (--no-verify: no pre-push
    hook of the read clone's runs; the blog's own hooks still do), and git() refuses any other shape: no +, no other
    ref, no --force, --delete, --all, --mirror or --tags;
  - it writes nothing into the read clone: the new blob, trees and commit go to a temporary object directory (the read
    clone's objects are only read through it, as an alternate) with a temporary index, both removed afterwards;
  - reads (main's tree, the draft's bytes, the fetch) go through the read clone (blog.BlogRepo), whose verbs stay
    read-only.
"""
import os
import re
import shlex
import subprocess
import tempfile
import threading

import blog as blog_mod
from vaultkit.notes import for_log

# The only git verbs the write path runs. The first five build one commit from main's tree in a temporary index and
# object directory; diff-tree only reads, comparing a Promote's new tree with main's before it is committed (add-only);
# push sends the commit to refs/heads/main.
WRITE_GIT = ("read-tree", "hash-object", "update-index", "write-tree", "diff-tree", "commit-tree", "push")
RETRIES = 3             # after a push that lost a race: re-fetch, re-read, and try again at most this many times
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
FRONT = re.compile(rb"\A(?:\xef\xbb\xbf)?---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)    # blog.FRONT, on bytes
PUBLISHED = re.compile(rb"(?m)^published[ \t]*:[^\r\n]*")
NEW_LINE = b"published: true"


class Refused(Exception):
    """Niwa wrote nothing; `message` says why, for the page."""

    def __init__(self, status, message, found=()):
        super().__init__(message)
        self.status, self.message, self.found = status, message, list(found)


def flip(data):
    """The draft's bytes with `published` set to true: (new bytes, "changed" | "added"). Only that line changes, or
    one line is added before the front matter's closing `---`, with the front matter's own line ending. Refuses what
    it can't change in one line: no front matter, two `published` lines, or a value that goes on to the next line."""
    m = FRONT.match(data)
    if not m:
        raise Refused(409, "it has no front matter for a published line")
    start, end = m.span(1)
    hits = list(PUBLISHED.finditer(data, start, end))
    if len(hits) > 1:
        raise Refused(409, "its front matter has more than one published line")
    if hits:
        hit = hits[0]
        rest = data[hit.end():end].lstrip(b"\r\n")
        if rest[:1] in (b" ", b"\t") and rest.split(b"\n", 1)[0].strip():
            raise Refused(409, "its published value goes on past its line")
        return data[:hit.start()] + NEW_LINE + data[hit.end():], "changed"
    eol = b"\r\n" if data[end:end + 2] == b"\r\n" else b"\n"
    return data[:end] + eol + NEW_LINE + data[end:], "added"


def one_line(old, new, how):
    """True when new is old with exactly one line changed (how "changed") or one line added (how "added"), and the
    body after the front matter is byte for byte the same."""
    a, b = old.split(b"\n"), new.split(b"\n")
    if how == "changed":
        ok = len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1
    else:
        ok = len(b) == len(a) + 1 and any(b[:i] + b[i + 1:] == a for i in range(len(b)))
    mo, mn = FRONT.match(old), FRONT.match(new)
    return ok and bool(mo and mn) and old[mo.end():] == new[mn.end():]


class Publisher:
    """The owner's Publish on a draft: check it, flip it, commit it, push it to main."""

    def __init__(self, blog, key_file, known_hosts="", author=("garden", "garden@niwa")):
        self.blog, self.key_file, self.known_hosts = blog, (key_file or "").strip(), (known_hosts or "").strip()
        self.author = author
        self.lock = threading.Lock()        # one publish at a time

    # -- git, the write verbs only -----------------------------------------------------------------------------------

    def ssh_command(self):
        """The write key's sshCommand, built as the read clone's is (BlogRepo.ssh_command), with its own key."""
        hosts = ["-o", "UserKnownHostsFile=" + self.known_hosts] if self.known_hosts else \
            blog_mod.host_key_options(os.environ.get("GIT_SSH_COMMAND"))
        return " ".join(["ssh -i", shlex.quote(self.key_file), "-o IdentitiesOnly=yes -o BatchMode=yes"]
                        + [shlex.quote(w) for w in hosts])

    def env(self, work):
        """Niwa's environment without any GIT_* setting, plus the temporary index and object directory (the read
        clone's objects only as an alternate) and the commit's author: NIWA_GIT_NAME and NIWA_GIT_EMAIL."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        name, email = self.author
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                   GIT_INDEX_FILE=os.path.join(work, "index"),
                   GIT_OBJECT_DIRECTORY=os.path.join(work, "objects"),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.path.join(os.path.abspath(self.blog.path), "objects"),
                   GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
        return env

    def git(self, work, *args, input=None, check=True):
        if not args or args[0] not in WRITE_GIT:
            raise blog_mod.BlogError("niwa never runs git %s to publish" % (args[0] if args else ""))
        if args[0] == "push" and not (len(args) == 5 and args[1:3] == ("--porcelain", "--no-verify")
                                      and args[3] == self.blog.url and not args[3].startswith("-") and re.fullmatch(
                                          r"[0-9a-f]{40}(?:[0-9a-f]{24})?:refs/heads/main", args[4])):
            raise blog_mod.BlogError("niwa pushes one commit to refs/heads/main and nothing else")
        argv = ["git", "-C", self.blog.path, "-c", "core.sshCommand=" + self.ssh_command(), *args]
        r = subprocess.run(argv, capture_output=True, input=input, env=self.env(work), timeout=120)
        if check and r.returncode:
            raise blog_mod.BlogError(blog_mod.telling_line((r.stderr or b"").decode("utf-8", "replace"),
                                                           "git %s failed" % args[0]))
        return r

    # -- one publish -----------------------------------------------------------------------------------------------

    def current(self, path, blob, deny=None, links=None):
        """The draft as main has it now, checked: (post, bytes, mode, findings). Refuses when it moved or was removed,
        changed since the page showed `blob`, isn't a draft, or the scan finds an error. Reads only, no fetch."""
        if not path.startswith(blog_mod.DRAFTS) or not path.endswith(".md"):
            raise Refused(409, "only a draft in _drafts/ can be published from here")
        head = self.blog.heads.get(blog_mod.MAIN)
        if not head:
            raise Refused(503, "Niwa hasn't fetched the blog yet")
        entry = self.blog.entries(head, (blog_mod.DRAFTS,)).get(path)
        if entry is None:
            raise Refused(409, "it was moved or removed since the page was drawn")
        mode, sha = entry
        if sha != blob:
            raise Refused(409, "it changed since the page was drawn")
        data = self.blog.raw(sha)
        post = blog_mod.classify(path, data.decode("utf-8", "replace"), False, blob=sha)
        if post is None or post.state != "draft":
            raise Refused(409, "it is no longer a draft")
        found = blog_mod.findings(post, deny, links)
        errors = [f for f in found if f[1] == "error"]
        if errors:
            raise Refused(422, "the check found %d error%s" % (len(errors), "" if len(errors) == 1 else "s"), found)
        return post, data, mode, found

    def workdir(self):
        """A temporary directory beside the read clone (never in it) for the index and the new objects."""
        work = tempfile.mkdtemp(prefix="niwa-publish-", dir=os.path.dirname(os.path.abspath(self.blog.path)))
        os.makedirs(os.path.join(work, "objects"))
        return work

    def commit(self, work, head, files, message, add=False):
        """One commit on `head` with each (path, mode, data) of `files` written, built in work's index and objects.
        add=False replaces files main has (Publish). add=True is Promote's: update-index --add would also replace a
        path main already has, so after write-tree the new tree is compared with main's, and anything but exactly
        these paths added (a path that was there, or anything changed or removed) refuses before a commit exists.
        That is the second check: check_new() already refused paths main has."""
        self.git(work, "read-tree", head)
        for path, mode, data in files:
            blob = self.git(work, "hash-object", "-w", "--no-filters", "--stdin", input=data).stdout.decode().strip()
            self.git(work, "update-index", *(("--add",) if add else ()), "--cacheinfo", "%s,%s,%s" % (mode, blob, path))
        tree = self.git(work, "write-tree").stdout.decode().strip()
        if add:
            self.only_added(work, head, tree, [path for path, _, _ in files])
        sha = self.git(work, "commit-tree", "--no-gpg-sign", "-p", head, "-m", message, tree).stdout.decode().strip()
        if not SHA.match(sha):
            raise blog_mod.BlogError("git commit-tree gave no commit")
        return sha

    def only_added(self, work, head, tree, paths):
        """Refuses (Refused, nothing committed) unless `tree` is `head`'s tree with exactly `paths` added."""
        out = self.git(work, "diff-tree", "-r", "-z", "--no-renames", "--name-status", head, tree).stdout
        words = out.decode("utf-8", "surrogateescape").split("\0")
        changes = sorted(zip(words[0::2], words[1::2])) if words and words[-1] == "" else None
        if changes != sorted(("A", path) for path in paths):
            print("niwa: blog: refused a commit that wasn't only the new files", flush=True)
            raise Refused(409, "Niwa's commit would have changed a file the blog already has")

    def push(self, work, sha):
        """"ok", or "raced" when main moved on the blog first (a non-fast-forward); anything else raises."""
        r = self.git(work, "push", "--porcelain", "--no-verify", self.blog.url, "%s:refs/heads/main" % sha, check=False)
        if not r.returncode:
            return "ok"
        said = (r.stdout + b"\n" + r.stderr).decode("utf-8", "replace")
        if "[rejected]" in said and ("fetch first" in said or "non-fast-forward" in said):
            return "raced"
        raise blog_mod.BlogError(blog_mod.telling_line(r.stderr.decode("utf-8", "replace") or said, "git push failed"))

    def publish(self, path, blob, deny=None, links=None):
        """Set `published: true` on the draft at `path`, as the page showed it (`blob`), and push it to main: the new
        commit's sha. Refused (nothing written) when the draft changed, moved, was removed or isn't a draft any more,
        when the scan finds an error, or when main keeps moving. One log line per publish, never a key path."""
        import shutil
        with self.lock:
            if not self.blog.sync():
                raise Refused(503, "Niwa couldn't fetch the blog: %s" % self.blog.error)
            for _ in range(RETRIES + 1):
                head = self.blog.heads[blog_mod.MAIN]
                try:
                    post, data, mode, _ = self.current(path, blob, deny, links)
                except blog_mod.BlogError as err:
                    raise Refused(502, "Niwa couldn't read the draft: %s" % str(err)[:200]) from None
                new, how = flip(data)
                if how == "added" and "published" in post.fm:     # a key written some other way: not ours to guess
                    raise Refused(409, "Niwa couldn't find its published line")
                after = blog_mod.classify(path, new.decode("utf-8", "replace"), False)
                if not one_line(data, new, how) or after is None or after.state != "ready":
                    raise Refused(409, "Niwa couldn't set published: true in one line")
                work = ""
                try:
                    work = self.workdir()
                    sha = self.commit(work, head, [(path, mode, new)], "niwa: publish %s" % path)
                    result = self.push(work, sha)
                except (blog_mod.BlogError, OSError, subprocess.SubprocessError) as err:
                    print("niwa: blog: publish %s failed: %s" % (for_log(path), str(err)[:200]), flush=True)
                    raise Refused(502, "the push to the blog failed: %s" % str(err)[:200]) from None
                finally:
                    if work:
                        shutil.rmtree(work, ignore_errors=True)
                if result == "ok":
                    print("niwa: blog: published %s as %s on main" % (for_log(path), sha), flush=True)
                    self.blog.sync()            # the Blog tab shows it as ready at once
                    return sha
                if not self.blog.sync():        # raced: fetch the new main and read the draft again
                    raise Refused(503, "Niwa couldn't fetch the blog: %s" % self.blog.error)
            raise Refused(409, "the blog's main kept moving; try again in a moment")

    # -- one promote -----------------------------------------------------------------------------------------------

    def check_new(self, draft, digest):
        """A built draft (blogpromote.Draft) checked against main as the read clone has it now: refuses when the scan
        found an error, when it isn't what the page showed (`digest`: the note or the blog changed since), or when
        any of its paths is on main already. Reads only, no fetch."""
        head = self.blog.heads.get(blog_mod.MAIN)
        if not head:
            raise Refused(503, "Niwa hasn't fetched the blog yet")
        errors = [f for f in draft.found if f[1] == "error"]
        if errors:
            raise Refused(422, "the check found %d error%s" % (len(errors), "" if len(errors) == 1 else "s"),
                          draft.found)
        if digest is not None and draft.digest != digest:
            raise Refused(409, "the note or the blog changed since the page was drawn", draft.found)
        taken = self.blog.taken(head, [path for path, _ in draft.files])
        if taken:
            raise Refused(409, "the blog already has %s" % ", ".join(taken), draft.found)
        return head

    def promote(self, build, digest):
        """Add the draft that build() makes (blogpromote.Draft: its files, its findings and their digest) to main as
        one commit that only adds files, and push it: (the new commit's sha, the Draft it wrote). build() runs again
        after each fetch, so the draft always matches the main it goes on; Refused (nothing written) when it no longer
        matches the page (`digest`), when the scan finds an error, when any path is on main already (a draft or image
        added in a race included), or when main keeps moving. One log line per promote, never a key path."""
        import shutil
        with self.lock:
            if not self.blog.sync():
                raise Refused(503, "Niwa couldn't fetch the blog: %s" % self.blog.error)
            for _ in range(RETRIES + 1):
                try:
                    draft = build()
                    head = self.check_new(draft, digest)
                except blog_mod.BlogError as err:
                    raise Refused(502, "Niwa couldn't read the blog: %s" % str(err)[:200]) from None
                work = ""
                try:
                    work = self.workdir()
                    sha = self.commit(work, head, [(path, "100644", data) for path, data in draft.files],
                                      "niwa: new draft %s" % draft.path, add=True)
                    result = self.push(work, sha)
                except (blog_mod.BlogError, OSError, subprocess.SubprocessError) as err:
                    print("niwa: blog: promote to %s failed: %s" % (for_log(draft.path), str(err)[:200]), flush=True)
                    raise Refused(502, "the push to the blog failed: %s" % str(err)[:200]) from None
                finally:
                    if work:
                        shutil.rmtree(work, ignore_errors=True)
                if result == "ok":
                    print("niwa: blog: added %s as %s on main" % (", ".join(for_log(p) for p, _ in draft.files), sha),
                          flush=True)
                    self.blog.sync()            # the Blog tab and the note's page show the draft at once
                    return sha, draft
                if not self.blog.sync():        # raced: fetch the new main, build and check the draft again
                    raise Refused(503, "Niwa couldn't fetch the blog: %s" % self.blog.error)
            raise Refused(409, "the blog's main kept moving; try again in a moment")
