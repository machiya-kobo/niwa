"""Promote to post: a new blog draft made from a garden note (Machiya's docs/contracts/blog.md, "What Niwa may write").

build() makes the draft from what the garden already publishes of the note, and nothing else:

  _drafts/<slug>.md        the slug from the blog's slugify of the note's title (blog.slugify, as prepare does)
  _attachments/<file>      each image the copied part embeds, without its location, camera and other data (images.py)

The draft's front matter is `title` (quoted), `description` (the note's summary, quoted, or empty), `category` (empty:
prepare refuses until the owner fills it in), `tags` (one line, lowercase, only [a-z0-9-] tags, so nested ones such
as topic/x are dropped) and `published: false`. No date, slug, topic or layout, which prepare sets, and no key naming
the note, since every key prepare doesn't drop goes public.

Its body is the note's published part (Garden.source() has already cut it down to the Garden section and Updates), without
what the note's web page doesn't show: comments, scripts, forms (Garden.visible). Then:
  - a [[wikilink]] that names a live blog post (its title, its file's stem or its slug) becomes
    [[<post file stem>|<post title>]], the form prepare resolves and Obsidian's autocomplete writes;
  - every other wikilink, and a non-image ![[embed]], becomes its plain display text (the garden is on the tailnet,
    and the blog refuses tailnet names);
  - each image, an ![[embed]] or a Markdown image of a vault file, becomes ![[file|alt]], with the note's own alt text
    or else the file's name in plain words; a remote image stays as it is;
  - a first line that is the note's title as a # heading is dropped: the post's title is its heading.

The draft and its file names go through the scan the Blog tab and `niwa check` use (blog.findings), and two checks of its
own (copied()): Liquid is an error, since Jekyll would run it, in code too, and other HTML a warning. So does the text in
an SVG. An error refuses.
build() only reads: blogpublish.Publisher.promote writes, after its own checks.
"""
import hashlib
import json
import os
import re
import unicodedata

from vaultkit import EMBED_RE, FRONT_RE, IMAGE_EXT, LINK_RE, MDIMG_RE, _str, sub_outside_code

import blog as blog_mod
import garden as garden_mod
import images as images_mod
import visible
from blogpublish import Refused

MAX_IMAGES = images_mod.MAX       # bytes in a draft's images together: they are all in memory until the push
MAX_NAME = 200           # bytes in the draft's file name: file systems stop at 255, and prepare puts the date before it
TAG = re.compile(r"[a-z0-9-]+\Z")
SIZE = re.compile(r"\d+(?:x\d+)?\Z")              # ![[file.png|300]], ![[file.png|300x200]]: a size, not alt text
LIQUID = re.compile(r"\{[{%]")
KRAMDOWN = re.compile(r"\{:(?::|/|[ \t]*[.#\w])[^{}\n]*\}")      # {::comment}, {:/comment}, {: .class}, {:toc}, {:name: .class}
H1 = re.compile(r"#[ \t]+(.*?)[ \t]*#*[ \t]*\Z")


class Draft:
    """What Promote would add: path (the draft's), text, files [(path, bytes)], found (the scan, as the Blog tab lists
    findings) and digest (of every path and its bytes: the confirmation carries it, so the press writes what it
    showed)."""

    def __init__(self, title, path, text, images):
        self.title, self.path, self.text = title, path, text
        self.files = [(path, text.encode("utf-8"))] + [(blog_mod.ATTACHMENTS + name, data) for name, data in images]
        self.found = []
        self.digest = hashlib.sha256(json.dumps(
            [[p, hashlib.sha256(d).hexdigest()] for p, d in self.files]).encode()).hexdigest()


def quoted(text):
    """A YAML double-quoted scalar (JSON's string syntax is YAML's)."""
    return json.dumps(text, ensure_ascii=False)


def tags_line(tags):
    """The note's tags as the blog keeps them: lowercase, space-separated, only [a-z0-9-] ones, each once."""
    out = []
    for t in tags:
        t = str(t).strip().lstrip("#").lower()
        if TAG.match(t) and t not in out:
            out.append(t)
    return " ".join(out)


def stem_of(post):
    """A post's file name without its extension: what prepare resolves a [[wikilink]] by."""
    return os.path.splitext(post.path.rsplit("/", 1)[-1])[0]


def plain_words(name):
    """An image's alt text from its file name: the stem, dashes, underscores and dots as spaces."""
    words = re.sub(r"[-_.\s]+", " ", os.path.splitext(name)[0]).strip()
    return words or "image"


def front(title, summary, tags):
    return "\n".join(["---", "title: " + quoted(title),
                      "description: " + quoted(summary) if summary else "description:", "category:",
                      ("tags: " + tags) if tags else "tags:", "published: false", "---", ""])


def label(target, alias):
    """A wikilink's display text, as the garden shows it: the alias, else the target's last segment."""
    return alias.rstrip("\\").strip() if alias else target.rstrip("\\").strip().split("/")[-1]


def build(note, garden, posts, deny=None):
    """The Draft for a published note. posts: the blog's posts (blog.BlogRepo.posts()); only live ones keep a
    wikilink. Refused when the note isn't in the garden, its title makes no slug, or an image it embeds isn't one the
    garden shows."""
    if note is None or not note.published:
        raise Refused(409, "only a note in the garden can be promoted")
    title = note.title.strip()
    slug = blog_mod.slugify(title).strip("-")
    if not slug:
        raise Refused(409, "its title makes no file name for the draft")
    if len(slug.encode("utf-8")) > MAX_NAME:
        raise Refused(409, "its title is too long for a file name: shorten it in the note")
    live = {}               # a wikilink target, lowercased -> the live post's link: titles first, then stems and slugs
    shown = [p for p in posts if p.state == "live" and not re.search(r"[\]\[|#]", p.title + p.path)]
    for keys in (lambda p: [p.title], lambda p: [stem_of(p), p.slug]):
        for p in shown:
            for k in keys(p):
                live.setdefault(k.strip().lower(), "[[%s|%s]]" % (stem_of(p), p.title.strip()))
    images, missing, named, left = {}, [], {}, []

    def image(name, alt):
        base = os.path.basename(name.strip())
        rel = garden.assets.get(base)
        full = garden.public_asset_path(rel) if rel else None
        if not full:
            missing.append(base)
            return ""
        if base not in images:
            same = named.setdefault(unicodedata.normalize("NFC", base).casefold(), base)
            if same != base:             # one file on a phone or a Mac
                raise Refused(409, "two of its images have the same name but for its case: %s and %s" % (same, base))
            try:
                with garden.images.get(full) as copy:
                    if copy.size + sum(map(len, images.values())) > MAX_IMAGES:
                        raise Refused(409, "its images are over %d MB together: make them smaller first" % (MAX_IMAGES >> 20))
                    images[base] = copy.read()
                    if copy.left:
                        left.append((0, "warn", "dropped-picture", "%s also holds %s, which isn't copied" % (base, copy.left), ""))
            except images_mod.BadImage as err:
                raise Refused(409, "Niwa can't take the hidden data out of %s: %s" % (base, err)) from None
        alt = re.sub(r"\s+", " ", (alt or "").replace("|", " ")).strip() or plain_words(base)
        return "![[%s|%s]]" % (base, alt)

    def embed(m):
        name, rest = m.group(1).strip(), m.group(2) or ""
        if name.lower().endswith(IMAGE_EXT):
            return image(name, " ".join(w for w in rest.split("|") if w.strip() and not SIZE.match(w.strip())))
        return label(name, None)

    def mdimg(m):
        src = m.group(2)
        if re.match(r"https?://", src):
            return m.group(0)
        name = os.path.basename(src.replace("%20", " "))
        return image(name, m.group(1)) if name.lower().endswith(IMAGE_EXT) else m.group(0)

    def link(m):
        target, alias = m.group(1), m.group(3)
        key = target.rstrip("\\").strip()
        key = (key[:-3] if key.lower().endswith(".md") else key).lower()
        post = live.get(key) or live.get(key.split("/")[-1])
        return post or label(target, alias)

    seen = garden.visible(note)
    body = seen.markdown.strip("\n")
    first, _, rest = body.lstrip().partition("\n")
    h = H1.match(first.strip())
    if h and h.group(1).strip().lower() == title.lower():
        body = rest.strip("\n")
    for rx, made in ((EMBED_RE, embed), (MDIMG_RE, mdimg), (LINK_RE, link)):      # code stays as it is, as on the page
        body = sub_outside_code(rx, made, body)
    if missing:
        raise Refused(409, "it embeds an image the garden doesn't have: %s" % ", ".join(sorted(set(missing))))
    path = blog_mod.DRAFTS + slug + ".md"
    text = front(title, _str(note.fm.get("summary")), tags_line(note.tags)) + "\n" + body.strip() + "\n"
    draft = Draft(title, path, text, sorted(images.items()))
    hidden = [(0, "error", *garden_mod.RULES[label], "") for _, label, rx in garden_mod.CHECKS if rx is garden_mod.COMMENTS
              and visible.comments(FRONT_RE.sub("", note.text, count=1))]     # published anyway, and still not copied
    draft.found = sorted(scan(draft, deny) + copied(draft, seen.exact) + hidden + left, key=lambda f: (f[0] == 0, f[0]))
    return draft


def copied(draft, exact):
    """What the note's page and the blog would treat differently, as findings: Liquid anywhere in the draft (an error),
    kramdown's own commands outside code and HTML that stays in it (warnings), and HTML Niwa can't copy the way the page shows it (an error)."""
    line = lambda text, at: text.count("\n", 0, at) + 1
    found = {(line(draft.text, m.start()), "error", "liquid", "Liquid ({% or {{), which the blog would run", "")
             for m in LIQUID.finditer(draft.text)}
    if "{:" in draft.text:
        found |= {(line(draft.text, at), "warn", "kramdown", "a kramdown command ({:: or {:), which the blog acts on and may "
                   "hide text by", "") for at in visible.shown(draft.text, [m.start() for m in KRAMDOWN.finditer(draft.text)], code=False)}
    head = FRONT_RE.match(draft.text).group(0)
    fields = head.split("\n")
    parts = [(0, draft.text[len(head):], head.count("\n"))] + [(1, fields[i], i) for i in (1, 2)]     # title, description
    for quoted_text, text, above in parts:
        v = visible.read(text)
        found |= {(above + line(text, at[0]), "warn", "raw-html", "HTML, which the blog keeps as it is", "")
                  for at in v.tags + (v.hidden if quoted_text else [])}
        exact = exact and (quoted_text or not v.hidden and v.exact)
    if not exact:
        found.add((0, "error", "raw-html", "HTML that Niwa can't copy the way the note's page shows it", ""))
    return sorted(found)


def scan(draft, deny=None):
    """The draft's findings, as the Blog tab lists them: the scan of its text (blog.findings, as `niwa check` counts
    severities), then each file name's, which names the rule, never what matched."""
    import check
    post = blog_mod.classify(draft.path, draft.text, False)
    found = blog_mod.findings(post, deny)
    for path, data in draft.files:
        name = path.split("/", 1)[1]
        for text, where in ((name, "a file name"), (images_mod.words(name, data), "the text of an SVG image")):
            for f in sorted({(sev, rule, message) for _, sev, rule, message in garden_mod.scan_lines(text, deny, False)}):
                found.append((0, "error" if f[1] in check.PUBLIC_ERRORS else f[0], f[1], "%s in %s" % (f[2], where), ""))
    return found
