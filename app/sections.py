"""The part of a note the garden publishes: the section under its Garden heading, plus Updates (docs/writing.md).

cut() reads the note's blocks as CommonMark (and Obsidian) does, as far as they decide where a section starts and ends:
quotes and list items with what belongs to them, paragraphs and the lines that go on with them, code fences, indented
code, HTML blocks, and both kinds of heading ("## Name" and an underlined line). Only "## Garden", at the start of its
line and outside all of those, starts the section. When the note looks as if it has a Garden section that cut() can't be
sure of, it says why, and garden.py holds the note: publishing it could publish what the author kept outside. So a note
publishes whole only when no line outside code reads as a Garden heading.

Obsidian's %% comments %% are taken out first, from the whole note, so none is cut in two. The part itself keeps those that
stand in it: the scan holds a note for them.

The page itself is a second opinion, since it comes from another reader (Python-Markdown): a heading it shows inside the
section, where cut() saw none, holds the note too (page_headings).
"""
import functools
import itertools
import re
from html.parser import HTMLParser

import visible
from vaultkit.front import FRONT_RE
from vaultkit.regions import regions

HASHES = re.compile(r"(#{1,6})(?: |$)")
FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")                            # a backtick fence has no backtick after it
ITEM = re.compile(r"([-*+]|(\d{1,9})[.)])( +|$)")
RULE = re.compile(r"([-*_])[ ]*(?:\1[ ]*){2,}$")
UNDERLINE = re.compile(r"(=+|-+)$")
ROW = re.compile(r"\|?[ ]*:?-+:?[ ]*(?:\|[ ]*:?-+:?[ ]*)*\|?$")          # the dashes under a table's first row
NO_SPACE = re.compile(r"#{2,6}[^\s#]|#{1,6}[^\S \t]")                   # "##Garden"; "#garden" alone is a tag
# What the page shows as a heading and nobody takes for one: "#tag", and "- item" or "> quote" over a rule
PLAIN = re.compile(r"\s*(?:#[^\s#]|>|(?:[-*+]|\d{1,9}[.)])\s)")
HTML_HEAD = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]\s*>", re.I)
HTML_HEADS = re.compile(r"<h[1-6][^<>]*>([^<]*(?:<(?!/?h[1-6])[^<]*)*)</h[1-6]", re.I)
BEFORE = re.compile(r"(?:[\s>]|[-*+]\s|\d{1,9}[.)]\s)*")                  # what a list or a quote puts before a line's text
COMMENT = re.compile(r"<!--.*?-->", re.S)
# A link definition on one line, the plain ones only: a paragraph of nothing else is no text, so a line under it
# underlines nothing. One this doesn't know counts as text, and so as a heading, which only ends a section early
DEFINITION = re.compile(r"\[(?!\s*\])(?:[^\[\]\\]|\\.)+\]:[ ]*(?:<[^<>\\]*>|[^\s<>()\\]+)"
                        r"(?:[ ]+(?:\"[^\"\\]*\"|'[^'\\]*'|\([^()\\]*\)))?$")

DEFINED = re.compile(r"\[(?:[^\[\]\\]|\\.)+\]:")

# CommonMark's HTML blocks: how each starts, and what ends it (None: an empty line)
BLOCK_TAGS = ("address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|"
              "fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|"
              "menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|"
              "track|ul")
ATTRS = r"(?:\s+[a-z_:][\w:.-]*(?:\s*=\s*(?:[^\s\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*"
HTML = [(re.compile(start, re.I), end and re.compile(end, re.I)) for start, end in (
    (r"<(?:script|pre|style|textarea)(?:\s|>|$)", r"</(?:script|pre|style|textarea)>"),
    (r"<!--", r"-->"), (r"<\?", r"\?>"), (r"<!\[CDATA\[", r"\]\]>"), (r"<![a-z]", r">"),
    (r"</?(?:%s)(?:\s|/?>|$)" % BLOCK_TAGS, None))]
CLOSER = re.compile(r"</(?:script|pre|style|textarea)>", re.I)
HTML_ALONE = re.compile(r"(?:<[a-z][a-z0-9-]*%s\s*/?>|</[a-z][a-z0-9-]*\s*>)$" % ATTRS, re.I)      # and not after a paragraph's text


def garden_like(name):
    """Is this a heading named Garden once its decoration is off (bold, an emoji, a colon, a block id, a tag)?"""
    name = re.sub(r"<[^>]*>|\{[^}]*\}|\s\^[\w-]+\s*$", "", name)
    return re.sub(r"[\W_]+", "", name).lower() == "garden"


def reads_garden(lines, i):
    """Does line i read as a Garden heading on its own, whatever stands around it?"""
    text = lines[i].strip()
    rest = text[BEFORE.match(text).end():]
    found = hash_heading(rest)
    if found and garden_like(found[1]) or NO_SPACE.match(rest) and garden_like(rest):
        return True
    if rest[:1] == "<" and any(garden_like(m.group(1)) for m in HTML_HEADS.finditer(rest)):
        return True
    under = lines[i + 1].strip(" \t\r>") if i + 1 < len(lines) else ""
    text = text.lstrip("> \t")
    return bool(UNDERLINE.match(under)) and not PLAIN.match(text) and garden_like(text)


def hash_heading(text):
    """(level, name) of a "## Name" or "## Name ##" line, else None. One with no name still ends a section."""
    m = HASHES.match(text)
    if not m:
        return None
    name = text[m.end():].strip()
    bare = name.rstrip("#")
    return len(m.group(1)), bare.rstrip() if not bare or bare[-1] in " \t" else name


def spaces(line, at):
    return len(line) - at - len(line[at:].lstrip(" "))


class Outline:
    """The headings of a note's lines, and what is in doubt: marks [(line, level, name, whether it is "## Name" at the
    start of its line)], odd (the line of the first Garden heading written another way, or None), comment (the line of a
    Garden heading in an HTML comment, or None) and broken ((the line, what is wrong there) for a block whose end
    depends on who reads it, or None).

    CommonMark's own algorithm, a line at a time: which open quotes and list items the line belongs to, then which
    blocks it starts, then whether its text goes on with the open paragraph."""

    def __init__(self, lines):
        self.lines, self.marks, self.odd, self.comment, self.broken = lines, [], None, None, None
        self.boxes = []              # the open quotes and list items: [how far a line must be indented (None: a quote), empty?]
        self.para = None             # the open paragraph: (its first line, the texts of its lines)
        self.code = None             # the open code fence: (character, length, first line)
        self.html = None             # the open HTML block: (what ends it, first line)
        self.coded = set()           # the lines of code
        self.bare = None             # after a list item with nothing in it and an empty line: how far its text would be indented
        for i, line in enumerate(lines):
            self.read(i, line.expandtabs(4).rstrip(" \r"))
        self.leave()
        self.missed()

    # -- one line ------------------------------------------------------------------------------------------------------

    def read(self, i, line):
        at, depth = self.follow(line)
        inside = depth == len(self.boxes)
        if at + spaces(line, at) >= len(line):
            if not inside and self.boxes[depth][0]:
                self.bare = at + self.boxes[depth][0]
        elif self.bare is not None:
            if len(line) - len(line.lstrip(" >")) >= self.bare:
                self.doubt(i, "line %d may belong to the empty list item above it")
            self.bare = None
        if self.code or self.html:
            if inside:
                return self.go_on(i, line, at)
            self.leave(self.boxes[depth][0] is None)
        gap = spaces(line, at)
        started = False                            # a quote or list item on this line
        while at + gap < len(line):
            rest = line[at + gap:]
            if gap >= 4:
                if self.para is None:
                    self.coded.add(i)
                    return self.close(depth)       # indented code
                if not inside:
                    self.doubt(i, "the indented line %d runs into the list or quote above it")
                break
            if rest[0] == ">":
                self.close(depth)
                at += gap + 1
                at += line[at:at + 1] == " "
                self.boxes.append([None, True])
                depth, started, gap = depth + 1, True, spaces(line, at)
                continue
            found = hash_heading(rest)
            if found:
                self.close(depth)
                return self.heading(i, *found, self.lines[i][:1] == "#")
            m = FENCE.match(rest)
            if m:
                self.close(depth)
                run = m.group(1) or m.group(2)
                self.code = run[0], len(run), i
                return None
            if rest[0] == "<":
                end = next((end for start, end in HTML if start.match(rest)),
                           None if self.para is None and HTML_ALONE.match(rest) else False)
                if end is not False:
                    self.close(depth)
                    self.html = end, i
                    return self.go_on(i, line, at)
                if HTML_ALONE.match(rest) and (not inside or CLOSER.match(rest) or DEFINED.match(" ".join(self.para[1]))):
                    self.doubt(i, "the HTML on line %d runs into the text above it")
            here = self.para if inside and not started else None      # a paragraph this line is the next line of
            if here and UNDERLINE.match(rest) and self.underlined(1 if rest[0] == "=" else 2):
                return None
            if RULE.match(rest):
                return self.close(depth)
            m = ITEM.match(rest)
            if not m or here and (m.end() == len(rest) or m.group(2) and int(m.group(2)) != 1):
                break
            self.close(depth)
            pad = len(m.group(3))
            step = gap + len(m.group(1)) + (pad if 1 <= pad <= 4 else 1)
            at += step
            self.boxes.append([step, True])
            depth, started, gap = depth + 1, True, spaces(line, at)
        text = line[at + gap:]
        if not text:
            return self.close(depth, block=False)
        if self.para is None:
            self.close(depth)
            self.para = i, []
        elif not inside and DEFINED.match(" ".join(self.para[1])):
            self.doubt(self.para[0], "the link definition in a list or quote on line %d runs into the text below it")
        self.para[1].append(text)                  # a line that starts nothing goes on with the paragraph, wherever it is
        self.check(i, text)

    def follow(self, line):
        """(where the line's own text starts, how many of the open quotes and list items it is in)."""
        at = 0
        for depth, (step, empty) in enumerate(self.boxes):
            gap = spaces(line, at)
            if step is None:
                if gap > 3 or line[at + gap:at + gap + 1] != ">":
                    return at, depth
                at += gap + 1
                at += line[at:at + 1] == " "
            elif at + gap >= len(line):            # an empty line belongs to the item, unless there is nothing in it yet
                if empty:
                    return at, depth
            elif gap >= step:
                at += step
            else:
                return at, depth
        return at, len(self.boxes)

    def go_on(self, i, line, at):
        """A line of the open code fence or HTML block."""
        text = line[at:].lstrip(" ")
        if self.code:
            self.coded.add(i)
            char, length, _ = self.code
            if spaces(line, at) <= 3 and len(text) >= length and not text.strip(char):
                self.code = None
            return
        end, first = self.html
        found = hash_heading(text)
        if self.comment is None and end is HTML[1][1] and found and garden_like(found[1]):
            self.comment = i
        self.check(i, text)
        if not text if end is None else end.search(text):
            self.html = None

    # -- blocks --------------------------------------------------------------------------------------------------------

    def close(self, depth, block=True):
        """Ends the paragraph, and the quotes and list items the line isn't in. block: another block starts there."""
        del self.boxes[depth:]
        self.para = None
        if block and self.boxes:
            self.boxes[-1][1] = False

    def leave(self, quote=False):
        """Ends a code fence or an HTML block nothing closed: readers don't agree on where, but at the end of a quote."""
        if self.code and not quote:
            self.doubt(self.code[2], "the code block that starts on line %d never closes, or closes outside its list")
        elif self.html and self.html[0] and not quote:
            self.doubt(self.html[1], "the HTML that starts on line %d never closes, or closes outside its list")
        self.code = self.html = None

    def heading(self, i, level, name, own):
        if not self.boxes:
            self.marks.append((i, level, name.lower(), own))
        if garden_like(name) and (self.boxes or not (own and (name.lower() == "garden" or self.is_title(i, level)))):
            self.note(i)

    def underlined(self, level):
        """A line of = or - under a paragraph makes it a heading. -> False when it has no text: only link definitions."""
        first, texts = self.para
        if len(texts) > 1 and "|" in texts[0] and ROW.match(texts[1]):
            self.doubt(first, "the table that starts on line %d runs into a line of dashes")
        texts = list(itertools.dropwhile(DEFINITION.match, texts))
        if not texts:
            self.doubt(first, "the link definition on line %d has a line of dashes right under it")
            return False
        name = " ".join(texts)
        if garden_like(name) or garden_like(texts[-1]):
            self.note(first + len(self.para[1]) - 1)
        if not self.boxes:
            self.marks.append((first, level, name.lower(), False))
        self.para = None
        return True

    def check(self, i, rest):
        """A line that isn't a heading to cut(): is it a Garden heading to its author?"""
        rest = rest.lstrip("> \t") if rest[:1] == ">" else rest
        found = hash_heading(rest)
        html = HTML_HEAD.match(rest)
        if found and garden_like(found[1]) or html and garden_like(html.group(1)) or \
                NO_SPACE.match(rest) and garden_like(rest):
            self.note(i)

    def missed(self):
        """A last look, at each line alone: one outside code that reads as a Garden heading starts the section, is the
        note's title, or is in doubt, however its block was read."""
        mine = {i for i, level, name, own in self.marks if own and (name == "garden" or self.is_title(i, level))}
        for i in range(len(self.lines)):
            if self.odd is None and i not in mine and i not in self.coded and reads_garden(self.lines, i):
                self.note(i)

    def is_title(self, i, level):
        return level == 1 and not any(l.strip() for l in self.lines[:i])

    def doubt(self, i, why):
        if self.broken is None:
            self.broken = i, why

    def note(self, i):
        if self.odd is None:
            self.odd = i


# -- the page's own headings -------------------------------------------------------------------------------------------

class _Headings(HTMLParser):
    """The headings of a rendered page that aren't in a list, a quote or a table: [(level, text)]."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self.level, self.nested = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("li", "blockquote", "dd", "td", "th"):
            self.nested += 1
        elif re.fullmatch("h[1-6]", tag) and not self.nested:
            self.level = int(tag[1])
            self.found.append((self.level, ""))

    def handle_endtag(self, tag):
        if tag in ("li", "blockquote", "dd", "td", "th"):
            self.nested = max(0, self.nested - 1)
        elif re.fullmatch("h[1-6]", tag):
            self.level = 0

    def handle_data(self, data):
        if self.level:
            self.found[-1] = self.level, self.found[-1][1] + data


@functools.lru_cache(maxsize=256)
def page_headings(body):
    """({line: level} for the headings the note's page shows, the level of the highest whose line isn't known, or 7).
    The page is rendered as it always is, with a marker on each line that could be a heading."""
    lines = body.split("\n")
    out = list(lines)
    for i, line in enumerate(lines):
        text = line.strip()
        under = lines[i + 1].strip(" \t\r>") if i + 1 < len(lines) else ""
        if re.search(r"</h[1-6]", line, re.I):
            out[i] = re.sub(r"(?=</h[1-6])", visible.MARK % i, line, flags=re.I)
        elif "#" in line and re.match(r"[\s>*+\d.)-]*#", line) or \
                text and UNDERLINE.match(under) and not (FENCE.match(text) or RULE.match(text) or UNDERLINE.match(text)
                                                       or COMMENT.fullmatch(text)):
            out[i] = line.rstrip() + " " + visible.MARK % i
    page = _Headings()
    page.feed(visible.page_html("\n".join(out)))
    page.close()
    shown, lost = {}, 7
    for level, text in page.found:
        at = [int(n) for n in visible.MARKED.findall(text)]
        for i in at:
            shown[i] = level
        if not at:
            lost = min(lost, level)
    return shown, lost


# -- the section -------------------------------------------------------------------------------------------------------

def commented(body):
    """The line of a Garden heading inside an Obsidian comment, or None."""
    for start, end in regions(body)[1] if "%%" in body else ():
        lines = body[start:end].split("\n")
        for k, line in enumerate(lines):
            bare = line.replace("%%", "").strip(" \t\r>*+-")
            under = lines[k + 1].strip(" \t\r>") if k + 1 < len(lines) else ""
            if garden_like(bare) and (bare.startswith("#") or UNDERLINE.match(under)):
                return body.count("\n", 0, start) + k
    return None


def cut(text):
    """(the part of a note the garden publishes, why it can't tell). The part is the note's frontmatter, the section
    under each Garden heading (to the next heading of the same level or above) and an Updates section; None when the
    note has no Garden heading, so it publishes whole. The reason is "" unless the note must be held."""
    if "garden" not in text.lower():
        return None, ""
    m = FRONT_RE.match(text)
    head = m.group(0) if m else ""
    whole = text[len(head):]
    at = commented(whole)
    if at is not None:
        return None, "the Garden heading on line %d is inside an Obsidian comment (%%%%)" % (head.count("\n") + at + 1)
    gone, body, at = visible.taken_out(whole), "", 0
    for a, b in gone:
        body += whole[at:a]
        at = b
    body += whole[at:]
    lines = body.split("\n")
    starts = [0] + list(itertools.accumulate(len(l) + 1 for l in lines))
    out = Outline(lines)

    def origin(at, past=False):
        """Where in the note this place in `body` is: before a comment taken out right there, or past it."""
        for a, b in gone:
            if a > at or a == at and not past:
                break
            at += b - a
        return at
    line_no = lambda i: head.count("\n") + 1 + whole.count("\n", 0, origin(starts[i], True))
    if out.comment is not None:
        return None, "the Garden heading on line %d is inside an HTML comment" % line_no(out.comment)
    if out.odd is not None and lines[out.odd][:1] == "#" and (hash_heading(lines[out.odd]) or (0, ""))[1].lower() == "garden":
        return None, ("the Garden heading on line %d is inside HTML, or right under it with no empty line between, so it "
                      "doesn't start the section" % line_no(out.odd))
    if out.odd is not None:
        return None, ('line %d looks like a Garden heading, but only one written as "## Garden", at the start of its '
                      'line, starts the section' % line_no(out.odd))
    if not any(garden_like(re.sub(r"^[\s>#*+-]+", "", l)) for l in lines):
        return None, ""
    if out.broken is not None:
        return None, out.broken[1] % line_no(out.broken[0]) + ", so where the Garden section starts and ends isn't certain"
    if not any(own and name == "garden" for _, _, name, own in out.marks):
        for i in sorted(out.coded & page_headings(body)[0].keys()):
            if reads_garden(lines, i):
                return None, "the page shows line %d as a Garden heading and Obsidian shows it as code" % line_no(i)
        return None, ""
    hidden = [m.span() for m in COMMENT.finditer(body)]
    known = {i for i, _, _, _ in out.marks}
    shown, lost = page_headings(body)
    parts, seen, covered = [], [], 0
    for k, (i, level, name, own) in enumerate(out.marks):
        if not own or name not in ("garden", "updates") or i < covered:
            continue                              # not ours, or already inside a section we took
        if any(a < starts[i] < b for a, b in hidden):
            return None, "the %s heading on line %d is inside an HTML comment" % (name.capitalize(), line_no(i))
        if i not in shown:
            return None, "the page doesn't show the %s heading on line %d as a heading" % (name.capitalize(), line_no(i))
        end = next((j for j, lv, _, _ in out.marks[k + 1:] if lv <= level), len(lines))
        for j in sorted(shown):
            if i < j < end and shown[j] <= level and j not in known and not PLAIN.match(lines[j]):
                return None, ("the page shows line %d as a heading and Obsidian doesn't, so where the %s section ends "
                              "isn't certain" % (line_no(j), name.capitalize()))
        if lost <= level:
            return None, "the page shows a heading Niwa can't find in the note, so where the %s section ends isn't certain" % (
                name.capitalize())
        a, b = starts[i + 1 if name == "garden" else i], min(starts[end], len(body))
        seen.append(body[a:b])
        parts.append(whole[origin(a, name != "garden"):origin(b, True)].strip())
        covered = end
    part = "\n\n".join(p for p in parts if p) + "\n"
    if "%%" in whole and visible.without_comments(part).split() != " ".join(seen).split():
        return None, "its Obsidian comments (%%) run into each other or into code, so what is in the Garden section isn't certain"
    return head + part, ""
