"""What a reader of the web page sees of a note's Markdown, for everything that isn't the web page.

The page is safe by construction: Markdown makes HTML of the note and vaultkit's sanitizer drops from it the comments,
the tags that go with their content (script, style, form, svg, …) and every attribute it doesn't know. Gemini, Gopher,
search, the descriptions and a promoted draft are made from the Markdown itself, so what the page leaves out has to be
left out of it first. read() does that, once for all of them:

  markdown   the note's Markdown without what the page doesn't show: comments, declarations, the tags dropped with
             their content, and link definitions nothing uses. Other HTML stays.
  plain      the same without the other HTML's tags either, for the channels that have no HTML: a link and an image
             become their Markdown, the rest its text.
  tags       where the other HTML tags are, as offsets in the text read (Promote warns about them)
  hidden     where what it left out was, the same way
  exact      whether the page made from `markdown` says the same as the page made from the note. When it doesn't (HTML
             tangled with Markdown), `plain` is the page's own text and Promote refuses.

Whether a "<" is HTML or code isn't guessed: the text is rendered as the page is (Vault.render) with a marker at each
candidate, and a marker that shows up in the page's text was code. A note with none of these isn't rendered at all.
"""
import html
import re
from html.parser import HTMLParser

from vaultkit.notes import Note
from vaultkit.sanitize import DROP_WITH_CONTENT
from vaultkit.vault import Vault

# Where HTML may start: a comment, a declaration, a processing instruction, an end tag or a start tag (an autolink's
# "<https:" and "<name@" aren't).
CANDIDATE = re.compile(r"(?P<comment><!--)|(?P<decl><!(?:\[CDATA\[|doctype\b)?)|(?P<pi><\?)"
                       r"|(?P<end></(?P<endname>[a-z][^\s/>`]*)[^>]*>)|(?P<start><(?P<name>[a-z][^\s/>`:@]*)(?=[\s/>]))", re.I)
# A link definition, as Python-Markdown reads one: "[name]: address (title)". Unused, it is a comment in all but name.
DEFINITION = re.compile(r"^ {0,3}\[([^\[\]\n]*)\]:[ ]*\n?[ ]*(\S+)[ ]*(?:\n[ ]*)?(?:([\"'])(.*)\3[ ]*|\((.*)\)[ ]*)?$", re.M)
TAG_REST = re.compile(r"(?:[^>\"']|\"[^\"]*\"|'[^']*')*+>")
ATTR = re.compile(r"\b(href|src|alt)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))", re.I)
INLINE = {"a", "abbr", "b", "code", "del", "em", "i", "ins", "kbd", "mark", "s", "small", "span", "strong", "sub", "sup", "u"}
MARK = "\ue0f0%d\ue0f1"
MARKED = re.compile("\ue0f0(\\d+)\ue0f1")


class _Any:
    """Every image exists, so an image's rendering never depends on which vault this is."""

    @staticmethod
    def get(name, default=None):
        return "image.png"


class _Page(Vault):
    """Vault.render with no vault behind it."""

    def __init__(self):
        self.notes, self.by_name, self.assets = {}, {}, _Any

    def index(self):
        pass


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []

    def handle_starttag(self, tag, attrs):
        if tag not in INLINE:
            self.out.append("\n")

    def handle_data(self, data):
        self.out.append(data)


def page_html(markdown):
    # The front matter is off already, and this empty one keeps a body that starts with "---" from losing its own.
    return _Page().render(Note("x.md", {}, "---\n\n---\n" + markdown), "")


def page_text(markdown):
    """The text of the page rendered from this Markdown, a line per block."""
    p = _Text()
    p.feed(page_html(markdown))
    p.close()
    return "".join(p.out)


class Visible:
    __slots__ = ("markdown", "plain", "tags", "hidden", "exact")

    def __init__(self, markdown, plain, tags=(), hidden=(), exact=True):
        self.markdown, self.plain, self.tags, self.hidden, self.exact = markdown, plain, list(tags), list(hidden), exact


def read(body):
    """The Visible of a note's body (no front matter)."""
    found = list(CANDIDATE.finditer(body))
    links = [m for m in DEFINITION.finditer(body) if not used(m.group(1), body)]
    if not found and not links:
        return Visible(body, body)
    seen = shown_marks(body, found, links)
    tags, hidden = spans(body, found, links, seen)
    markdown = without(body, hidden)
    page = page_text(body)
    squeeze = lambda text: re.sub(r"\s+", "", text)
    exact = not hidden or squeeze(page_text(markdown)) == squeeze(page)
    return Visible(markdown, stripped(body, tags, hidden) if exact else page, tags, hidden, exact)


def used(label, body):
    return len(re.findall(r"\[%s\](?!:)" % re.escape(label), body, re.I)) > 0


def shown_marks(body, found, links):
    """The numbers of the markers the page shows: found's by index, then links'."""
    puts = []
    for k, m in enumerate(found):
        if m.lastgroup and m.group("end"):
            # inside an end tag, but after one that ends dropped content: some parsers want "</script>" bare
            puts.append((m.end(), MARK % k) if m.group("endname").lower() in DROP_WITH_CONTENT else
                        (m.start() + 2 + len(m.group("endname")), " " + MARK % k))
        else:
            puts.append((m.end(), (" " if m.group("start") else "") + MARK % k))
    puts += [(m.end(1), MARK % (len(found) + k)) for k, m in enumerate(links)]
    out, at = [], 0
    for where, mark in sorted(puts):
        out += [body[at:where], mark]
        at = where
    return {int(n) for n in MARKED.findall(page_text("".join(out) + body[at:]))}


def spans(body, found, links, seen):
    """(the live tags that stay, [(start, end, name)], what the page doesn't show, [(start, end)])."""
    tags, hidden, pos = [], [], 0
    everything = sorted([(m.start(), k, m) for k, m in enumerate(found)] +
                        [(m.start(), len(found) + k, None) for k, m in enumerate(links)], key=lambda t: t[:2])
    for start, k, m in everything:
        if start < pos or (k in seen and not (m and m.group("end"))):
            continue                              # inside something already read, or the page shows it: code
        if m is None:
            pos = links[k - len(found)].end()
            hidden.append((start, pos))
        elif m.group("end"):
            if m.group("endname").lower() not in DROP_WITH_CONTENT and k not in seen:
                pos = m.end()
                tags.append((start, pos, "/" + m.group("endname").lower()))
        elif m.group("start"):
            name = m.group("name").lower()
            rest = TAG_REST.match(body, m.end())
            pos = rest.end() if rest else (body.find(">", m.end()) + 1 or len(body))
            if name not in DROP_WITH_CONTENT:
                tags.append((start, pos, name))
                continue
            if not body[start:pos].endswith("/>"):          # to the first end tag the page shows something after
                pos = next((x.end() for j, x in enumerate(found) if j > k and j in seen and x.group("end")
                            and x.group("endname").lower() in DROP_WITH_CONTENT), len(body))
            hidden.append((start, pos))
        else:
            close = r"--!?>" if m.group("comment") else r"\?>" if m.group("pi") else \
                r"\]\]>" if m.group().lower() == "<![cdata[" else ">"
            end = re.compile(close).search(body, m.end())
            pos = end.end() if end else len(body)
            hidden.append((start, pos))
    return tags, hidden


def without(body, hidden):
    """The body without the hidden spans, nor the space or empty line each leaves behind; but a line that keeps the one
    above from running into the one below stays, empty (the page starts a new paragraph there)."""
    out, at = "", 0
    for start, end in hidden:
        out += body[at:start]
        at = end
        line = out[out.rfind("\n") + 1:]
        stop = body.find("\n", end)
        stop = len(body) if stop < 0 else stop
        if not line.strip() and not body[end:stop].strip():
            out = out[:len(out) - len(line)]
            blank_above = not out or out.endswith("\n\n")
            blank_below = not body[stop + 1:].split("\n", 1)[0].strip()
            at = stop + 1 if (blank_above or blank_below) and stop < len(body) else stop
            if blank_above and blank_below and at < len(body):
                at = body.find("\n", at) + 1 or len(body)            # one empty line of the two is enough
        elif line.endswith(" ") and line.strip() and body[at:at + 1] == " ":
            at += 1                                                 # and one space
    return out + body[at:]


def stripped(body, tags, hidden):
    """without(), and without the live tags: a web link and an image as Markdown, other tags as nothing, or a space
    where they kept words apart."""
    gone, edits, open_link = {t[:2] for t in hidden}, [], None
    for start, end, name in tags:
        attrs = {m.group(1).lower(): html.unescape(next(g for g in m.groups()[1:] if g is not None))
                 for m in ATTR.finditer(body[start:end])} if name in ("a", "img") else {}
        put = "" if name.lstrip("/") in INLINE else " "
        if name == "a" and re.match(r"(?:https?|gemini|gopher)://[^\s()<>]+\Z", attrs.get("href", "")):
            open_link = (len(edits), end, attrs["href"])
        elif name == "/a" and open_link:
            k, at, url = open_link
            if re.search(r"[\[\]\n]", body[at:start]):
                put = " %s " % url
            else:
                edits[k][2], put = "[", "](%s)" % url
            open_link = None
        elif name == "img" and attrs.get("src"):
            src = re.sub(r"[\s()]+", "%20", attrs["src"].strip())
            put = "![%s](%s)" % (re.sub(r"[\[\]\s]+", " ", attrs.get("alt", "")).strip(), src)
        edits.append([start, end, put])
    out, at, shift, moved = [], 0, 0, []
    for start, end, put in edits:                 # the tags first, then the hidden spans where they are now
        for h in sorted(gone):
            if h[1] <= start:
                moved.append((h[0] + shift, h[1] + shift))
                gone.discard(h)
        out += [body[at:start], put]
        shift += len(put) - (end - start)
        at = end
    moved += [(a + shift, b + shift) for a, b in sorted(gone)]
    return without("".join(out) + body[at:], moved)
