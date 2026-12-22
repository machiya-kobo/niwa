"""What a reader of the web page sees of a note's Markdown, for everything that isn't the web page.

The page is safe by construction: Markdown makes HTML of the note and vaultkit's sanitizer drops from it the comments,
the tags that go with their content (script, style, form, svg, …) and every attribute it doesn't know. Gemini, Gopher,
search, the descriptions and a promoted draft are made from the Markdown itself, so what the page leaves out has to be
left out of it first. read() does that, once for all of them:

  markdown   the note's Markdown without what the page doesn't show: comments (HTML's, and Obsidian's %% %% as vaultkit
             finds them), declarations, the tags dropped with their content, and link definitions nothing uses. Other
             HTML stays.
  plain      the same without the other HTML's tags either, for the channels that have no HTML: a link and an image
             become their Markdown, the rest its text.
  tags       where the other HTML tags are, as offsets in the text read, once its %% %% are out (Promote warns about them)
  hidden     where what it left out was, the same way
  exact      whether the page made from `markdown` says the same as the page made from the note. When it doesn't (HTML
             tangled with Markdown), `plain` is the page's own text and Promote refuses.

Whether a "<" is HTML or code isn't guessed: the text is rendered as the page is (Vault.render) with a marker at each
candidate, and a marker that shows up in the page's text was code. A note with none of these isn't rendered at all.
"""
import bisect
import html
import re
from html.parser import HTMLParser

from vaultkit.limits import TOO_LARGE
from vaultkit.notes import Note
from vaultkit.regions import regions, visible as no_comments
from vaultkit.sanitize import DROP_WITH_CONTENT
from vaultkit.vault import Vault

# Where HTML may start: a comment, a declaration, a processing instruction, an end tag or a start tag (an autolink's
# "<https:" and "<name@" aren't).
CANDIDATE = re.compile(r"(?P<comment><!--)|(?P<decl><!(?:\[CDATA\[|doctype\b)?)|(?P<pi><\?)"
                       r"|(?P<end></(?P<endname>[a-z][^\s/>`]*)[^>]*>)|(?P<start><(?P<name>[a-z][^\s/>`:@]*)(?=[\s/>]))", re.I)
# A link definition, as Python-Markdown reads one: "[name]: address (title)", in a list item or a quote too. Unused, it is
# a comment in all but name. NAMED finds every "[name]:", for one that DEFINITION doesn't follow to its end.
DEFINITION = re.compile(r"^(?:[ \t]*(?:>|[-*+][ \t]|\d{1,9}[.)][ \t]))*[ \t]*(?P<def>\[([^\[\]]*)\]:[ \t]*(?:\n[ \t>]*)?(\S+)[ \t]*"
                        r"(?:\n[ \t>]*)?(?:([\"'])(.*)\4[ \t]*|\((.*)\)[ \t]*)?)$", re.M)
NAMED = re.compile(r"\[([^\[\]]*)\](?=:)")
CODE = re.compile(r"<code\b[^>]*>.*?</code>", re.S)
TAG_REST = re.compile(r"(?:[^>\"']|\"[^\"]*\"|'[^']*')*+>")
ATTR = re.compile(r"\b(href|src|alt)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))", re.I)
URL = re.compile(r"[a-z][a-z0-9+.-]*://[^\s<>\"'`]*", re.I)
NOT_ESCAPED = re.compile(r"%%(?![0-9a-f]{2})", re.I)       # "%%20" in an address is a percent sign too many, no comment
ALL = re.compile(r".+", re.S)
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


def without_comments(text):
    """vaultkit's visible(), until there is none left: what stood around a comment can make another once it is out."""
    for _ in range(8):
        text, before = no_comments(text), text
        if text == before:
            return text
    return text[:text.index("%%")] if "%%" in text else text


def comments(body):
    """The Obsidian comments in a note's body, as matches: each pair of %% outside code and web addresses, and one that opens
    and never closes (after a space or at the start of a line; "100%%" is text). The scan holds a note that has one:
    Obsidian hides that text, so its author may count on nobody reading it."""
    if "%%" not in body:
        return []
    code = regions(body)[0]
    skip = sorted(code + [m.span() for m in URL.finditer(body) if not NOT_ESCAPED.search(m.group())])
    ends, last = [], 0
    for _, end in skip:                           # how far the spans up to each one reach
        last = max(last, end)
        ends.append(last)
    marks = []
    for m in re.finditer("%%", body):
        k = bisect.bisect_right(skip, (m.start(), len(body))) - 1
        if k < 0 or ends[k] <= m.start():
            marks.append(m.start())
    found = [(a, b + 2) for a, b in zip(marks[::2], marks[1::2])]
    if len(marks) % 2 and not re.match(r"[\w)\]%]", body[max(0, marks[-1] - 1):marks[-1]]):
        found.append((marks[-1], len(body)))
    return [ALL.fullmatch(body, a, b) for a, b in found]


def taken_out(text):
    """The spans of a note's body that vaultkit's visible() takes out of it."""
    out, at = [], 0
    for start, end in regions(text)[1] if "%%" in text else ():
        head, tail = text.rfind("\n", 0, start) + 1, text.find("\n", end)
        tail = len(text) if tail < 0 else tail
        if head >= at and not text[head:start].strip() and not text[end:tail].strip():
            start, end = head, min(tail + 1, len(text))
        elif text[start - 1:start] == " " and text[end:end + 1] == " ":
            end += 1
        out.append((start, end))
        at = end
    return out


def read(body, sure=True):
    """The Visible of a note's body (no front matter). sure: read the result again, and doubt it when that finds more to
    leave out."""
    body = without_comments(body)
    found = list(CANDIDATE.finditer(body))
    names = [m for m in NAMED.finditer(body)]
    if not found and not names:
        return Visible(body, body)
    links, known, page = [], [], page_html(body)
    if page == TOO_LARGE:                         # the page shows this line and nothing of the note: so does the rest
        return Visible("", page_text(body), exact=False)
    if names:
        known = list(DEFINITION.finditer(body))
        there = shown(body, [m.end(2) for m in known])
        known = [m for m in known if m.end(2) not in there]                         # the others are code
        links = [m for m in known if not used(m.group(2), m.group(3), body, page)]
        found = [m for m in found if not any(a.start("def") <= m.start() < a.end("def") for a in links)]
    seen = shown_marks(body, found)
    tags, hidden = spans(body, found, links, seen)
    markdown = without(body, hidden)
    page = page_text(body)
    squeeze = lambda text: re.sub(r"\s+", "", text)
    exact = not hidden or squeeze(page_text(markdown)) == squeeze(page)
    if names and exact:                           # a definition nothing above knew for one: the page says so
        exact = not lost(body, names, [m.span("def") for m in known] + hidden)
    exact = exact and not (hidden and sure and read(markdown, sure=False).hidden)
    return Visible(markdown, stripped(body, tags, hidden) if exact else page, tags, hidden, exact)


def used(label, address, body, page):
    """Does the page link this definition's address? (A "[x]" in code or a task list isn't a link.)"""
    return bool(re.search(r"\[%s\](?!:)" % re.escape(label), body, re.I)) and html.escape(address.strip("<>")) in page


def lost(body, names, known):
    """Is there a "[name]:" the page doesn't show, outside the spans we know?"""
    left = [m for m in names if not any(a <= m.start() < b for a, b in known)]
    return len(shown(body, [m.end(1) for m in left])) < len(left)


def shown(body, spots, code=True):
    """The offsets among `spots` whose place in the text shows on the page, in code too unless `code` is False."""
    out, at = [], 0
    for k, spot in enumerate(spots):
        out += [body[at:spot], MARK % k]
        at = spot
    said = page_html("".join(out) + body[at:])
    return [spots[k] for k in sorted({int(n) for n in MARKED.findall(said if code else CODE.sub("", said))})]


def shown_marks(body, found):
    """The numbers of the markers the page shows, one for each of `found`."""
    puts = []
    for k, m in enumerate(found):
        if m.lastgroup and m.group("end"):
            # inside an end tag, but after one that ends dropped content: some parsers want "</script>" bare
            puts.append((m.end(), MARK % k) if m.group("endname").lower() in DROP_WITH_CONTENT else
                        (m.start() + 2 + len(m.group("endname")), " " + MARK % k))
        else:
            puts.append((m.end(), (" " if m.group("start") else "") + MARK % k))
    out, at = [], 0
    for where, mark in sorted(puts):
        out += [body[at:where], mark]
        at = where
    return {int(n) for n in MARKED.findall(page_text("".join(out) + body[at:]))}


def spans(body, found, links, seen):
    """(the live tags that stay, [(start, end, name)], what the page doesn't show, [(start, end)])."""
    tags, hidden, pos = [], [], 0
    everything = sorted([(m.start(), k, m) for k, m in enumerate(found)] +
                        [(m.start("def"), len(found) + k, None) for k, m in enumerate(links)], key=lambda t: t[:2])
    for start, k, m in everything:
        if start < pos or (k in seen and not (m and m.group("end"))):
            continue                              # inside something already read, or the page shows it: code
        if m is None:
            pos = links[k - len(found)].end("def")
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
