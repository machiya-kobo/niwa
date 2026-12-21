"""The blog on the garden's own pages, for the owner only: read-only, from what Niwa already reads (blog.py).

The owner's Stream shows the blog's live and held posts (stream.py), each linked by post_link: a live post to the public
blog (NIWA_BLOG_PUBLIC_URL), else to its preview (NIWA_BLOG_PREVIEW_URL).

CrossLinks has the links between garden notes and blog posts, both ways, worked out from the blog clone's trees and the
garden's index, with no network call and no write anywhere:

  cited(rel)      the live posts that link a note: a link to its public page (NIWA_GARDEN_URL + /n/<slug>), to its Kura
                  page (NIWA_KURA_URL + /n/<slug>), or a [[wikilink]] that vaultkit's resolver takes to it. The note's
                  owner page shows them as "Cited in the Blog".
  linked(path)    the published notes that link a post: a link that starts with NIWA_BLOG_PUBLIC_URL or
                  NIWA_BLOG_PREVIEW_URL and goes on with one of the post's addresses: its Jekyll URL (its permalink:
                  when set, else /blog/YYYY/<slug>/) or a redirect_from entry, with or without a trailing /. The
                  post's Blog tab row shows them as "Linked from the garden".

They are worked out again when the blog's heads, the garden's revision or its holds, the day (a draft's URL can depend
on it) or an address changes, and kept otherwise. None of it is shown on the public garden, Gemini, Gopher or the feed:
only niwa.py's owner routes ask for it.
"""
import datetime
import subprocess
import threading
from urllib.parse import unquote, urlsplit

from links import URL_RE, clean_url
from vaultkit import LINK_RE

import blog as blog_mod

SHOWN = ("live", "held")        # the Stream's two kinds of blog entry


def post_link(post, public="", preview=""):
    """Where a post's links go: a live post to NIWA_BLOG_PUBLIC_URL + its URL, else to its preview; a post that isn't
    live yet only to its preview (the public blog doesn't have it). "" when neither is set."""
    if post.state == "live" and public:
        return public + post.url
    return preview + post.url if preview else ""


def posts_of(blog):
    """The blog's posts, or [] when the clone can't be read: a broken blog never takes a garden page down."""
    if blog is None:
        return []
    try:
        return blog.posts()
    except (blog_mod.BlogError, OSError, subprocess.SubprocessError, ValueError) as err:
        print("niwa: blog: %s" % str(err)[:200], flush=True)
        return []


def path_after(url, prefix):
    """The path of `url` after `prefix` (an http(s) address with no trailing /), without its query or fragment and
    percent-decoded; None when the URL isn't under the prefix."""
    if not prefix or not (url == prefix or url.startswith(prefix + "/")):
        return None
    try:
        rest = urlsplit(url[len(prefix):]).path
    except ValueError:
        return None
    return unquote(rest)


def urls_in(text):
    """Every http(s) link in a text, cleaned as the link check cleans them (trailing punctuation dropped)."""
    return [clean_url(m.group(0)) for m in URL_RE.finditer(text or "")]


class CrossLinks:
    """The links both ways, for one state of the blog and the garden; see the module docstring."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key = None
        self._cited, self._linked = {}, {}

    def refresh(self, blog, garden, garden_url="", kura_url="", public="", preview=""):
        """Work the links out again when anything they depend on changed. Returns self."""
        garden.index()
        heads = dict(blog.heads) if blog is not None else {}
        key = (id(blog), heads.get(blog_mod.MAIN), heads.get(blog_mod.PUBLISH), garden.key(), tuple(sorted(garden.held)),
               datetime.date.today().isoformat(), garden_url, kura_url, public, preview)
        if key == self.key:
            return self
        with self.lock:
            if key != self.key:
                posts = posts_of(blog)
                self._cited = self.citations(posts, garden, garden_url, kura_url)
                self._linked = self.links_to(posts, garden, public, preview)
                self.key = key
        return self

    @staticmethod
    def citations(posts, garden, garden_url, kura_url):
        """{note rel: [live Post]} from each live post's links and wikilinks."""
        out = {}
        for post in posts:
            if post.state != "live":
                continue
            rels = set()
            for url in urls_in(post.text):
                for prefix in (garden_url, kura_url):
                    rest = path_after(url, (prefix or "").rstrip("/"))
                    if rest and rest.startswith("/n/"):
                        note = garden.get(rest[3:].strip("/"))
                        if note is not None:
                            rels.add(note.rel)
            for m in LINK_RE.finditer(post.text):      # [[links]], not ![[embeds]], as the vault's index reads them
                rel = garden.resolve(m.group(1))
                if rel:
                    rels.add(rel)
            for rel in rels:
                out.setdefault(rel, []).append(post)
        return out

    @staticmethod
    def links_to(posts, garden, public, preview):
        """{post path: [published Note]} from each published note's links under the public or preview prefix."""
        by_url = {}
        for post in posts:
            for address in post.addresses:      # its URL (a permalink: honoured) and each redirect_from entry
                by_url.setdefault(address, []).append(post)
        out = {}
        if not by_url or not (public or preview):
            return out
        for note in sorted(garden.published(), key=lambda n: n.title.lower()):
            found = set()
            for url in urls_in(note.text):
                for prefix in (public, preview):
                    rest = path_after(url, prefix)
                    if rest is None:
                        continue
                    found.update(p.path for p in by_url.get(blog_mod.match_key(rest), ()))
            for path in found:
                out.setdefault(path, []).append(note)
        return out

    def cited(self, rel):
        return list(self._cited.get(rel, ()))

    def linked(self, path):
        return list(self._linked.get(path, ()))
