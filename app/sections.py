"""The part of a note the garden publishes: the section under its Garden heading, plus Updates (docs/writing.md).

cut() reads the note's block structure the way CommonMark (and Obsidian) does, as far as it decides where a section
starts and ends: code fences with their character, length and closing rule, list items and what is indented under them,
indented code, and both kinds of heading ("## Name" and an underlined line). Only "## Garden", at the start of its
line and outside code, starts the section. When the note looks as if it has a Garden section that cut() can't be sure
of, it says why, and garden.py holds the note: publishing it whole could publish what the author kept outside.
"""
import itertools
import re

from vaultkit.front import FRONT_RE

HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
BARE = re.compile(r"(#{1,6})[ \t]*$")                                  # a heading with no name still ends a section
FENCE = re.compile(r"(`{3,})[^`]*$|(~{3,})")                            # a backtick fence has no backtick after it
CLOSE = re.compile(r"[ \t]*(`{3,}|~{3,})[ \t]*$")
ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)")
RULE = re.compile(r"([-*_])[ \t]*(?:\1[ \t]*){2,}$")
UNDERLINE = re.compile(r"(=+|-+)[ \t]*$")
NO_SPACE = re.compile(r"#{2,6}[^\s#]|#{1,6}[^\S \t]")                   # "##Garden"; "#garden" alone is a tag
HTML_HEAD = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]\s*>", re.I)
NOT_TEXT = re.compile(r"<|\||\[[^\]]*\]:")                              # HTML, a table, a link definition
COMMENT = re.compile(r"<!--.*?-->", re.S)


def garden_like(name):
    """Is this a heading named Garden once its decoration is off (bold, an emoji, a colon, a block id, a tag)?"""
    name = re.sub(r"<[^>]*>|\{[^}]*\}|\s\^[\w-]+\s*$", "", name)
    return re.sub(r"[\W_]+", "", name).lower() == "garden"


def width(line):
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip(" "))


class Outline:
    """The headings of a note's lines, and what is in doubt: marks [(line, level, name, whether it is "## Name" at the
    start of its line)], odd (the line of the first Garden heading written another way, or None) and broken (the line
    of a code fence that never closes, or whose end depends on who reads it, or None)."""

    def __init__(self, lines):
        self.lines, self.marks, self.odd, self.broken = lines, [], None, None
        self.items = []              # the open list items: the column their content starts at
        self.para = None             # (first line, column) of the open paragraph
        fence, blank = None, True
        for i, line in enumerate(lines):
            if fence:
                fence = self.in_fence(line, fence)
            elif not line.strip():
                self.para, blank = None, True
                continue
            else:
                fence = self.block(i, line, blank)
            blank = False
        if fence:
            self.doubt(fence[3])

    def in_fence(self, line, fence):
        char, length, column, start = fence
        m = CLOSE.match(line)
        if m and m.group(1)[0] == char and len(m.group(1)) >= length and width(line) <= column + 3:
            if width(line) < column:               # outside its list: another reader starts a new block here
                self.doubt(start)
            return None
        if line.strip() and width(line) < column and HEADING.match(line.lstrip()):
            self.doubt(start)
        return fence

    def block(self, i, line, blank):
        """Read one line outside a fence. -> the fence it opens, or None."""
        at, rest = width(line), line.lstrip()
        if blank or ITEM.match(rest) or FENCE.match(rest) or HEADING.match(rest) or BARE.match(rest) or rest[0] == ">":
            while self.items and self.items[-1] > at:
                self.items.pop()                   # a line left of an item ends it; plain text may still belong to it
        column = self.items[-1] if self.items else 0
        if at - column >= 4:
            if self.para is not None:              # it goes on with the paragraph above, whatever it looks like
                self.check(i, rest)
            return None                            # else indented code
        if self.para is not None and at >= self.para[1]:
            m = UNDERLINE.match(rest)
            if m:
                return self.underlined(i, 1 if rest[0] == "=" else 2)
        if RULE.match(rest):
            self.para = None
            return None
        m = ITEM.match(rest)
        while m:
            at += len(m.group(0).expandtabs(4))
            self.items.append(at)
            self.para, rest = None, rest[m.end():]
            m = ITEM.match(rest)
        m = FENCE.match(rest)
        if m:
            run = m.group(1) or m.group(2)
            self.para = None
            return run[0], len(run), self.items[-1] if self.items else 0, i
        m = HEADING.match(rest) or BARE.match(rest)
        if m:
            name = m.group(2).strip().lower() if m.re is HEADING else ""
            own = rest == line
            if not self.items:
                self.marks.append((i, len(m.group(1)), name, own))
            if garden_like(name) and not (own and (name == "garden" or self.is_title(i, m.group(1)))):
                self.note(i)
            self.para = None
            return None
        self.check(i, rest)
        if NOT_TEXT.match(rest) or rest[:1] in (">", ""):
            self.para = None
        elif self.para is None:
            self.para = (i, self.items[-1] if self.items else 0)
        return None

    def underlined(self, i, level):
        first, column = self.para
        name = " ".join(l.strip() for l in self.lines[first:i])
        if garden_like(name) or garden_like(self.lines[i - 1]):
            self.note(i - 1)
        if not column:
            self.marks.append((first, level, name.lower(), False))
        self.para = None

    def check(self, i, rest):
        """A line that isn't a heading to cut(): is it a Garden heading to its author?"""
        rest = rest.lstrip("> \t") if rest[:1] == ">" else rest
        m = HEADING.match(rest)
        html = HTML_HEAD.match(rest)
        if m and garden_like(m.group(2)) or html and garden_like(html.group(1)) or \
                NO_SPACE.match(rest) and garden_like(rest):
            self.note(i)

    def is_title(self, i, hashes):
        return hashes == "#" and not any(l.strip() for l in self.lines[:i])

    def doubt(self, i):
        if self.broken is None:
            self.broken = i

    def note(self, i):
        if self.odd is None:
            self.odd = i


def cut(text):
    """(the part of a note the garden publishes, why it can't tell). The part is the note's frontmatter, the section
    under each Garden heading (to the next heading of the same level or above) and an Updates section; None when the
    note has no Garden heading, so it publishes whole. The reason is "" unless the note must be held."""
    if "garden" not in text.lower():
        return None, ""
    m = FRONT_RE.match(text)
    head = m.group(0) if m else ""
    body = text[len(head):]
    lines = body.split("\n")
    out = Outline(lines)
    line_no = lambda i: head.count("\n") + i + 1
    if out.odd is not None:
        return None, ('line %d looks like a Garden heading, but only one written as "## Garden", at the start of its '
                      'line, starts the section' % line_no(out.odd))
    if out.broken is not None and any(garden_like(re.sub(r"^[\s>#*+-]+", "", l)) for l in lines):
        return None, ("the code block that starts on line %d never closes, or closes outside its list, so where the "
                      "Garden section starts and ends isn't certain" % line_no(out.broken))
    if not any(own and name == "garden" for _, _, name, own in out.marks):
        return None, ""
    hidden = [m.span() for m in COMMENT.finditer(body)]
    starts = [0] + list(itertools.accumulate(len(l) + 1 for l in lines))
    parts, covered = [], 0
    for k, (i, level, name, own) in enumerate(out.marks):
        if not own or name not in ("garden", "updates") or i < covered:
            continue                              # not ours, or already inside a section we took
        if any(a < starts[i] < b for a, b in hidden):
            return None, "the %s heading on line %d is inside an HTML comment" % (name.capitalize(), line_no(i))
        end = next((j for j, lv, _, _ in out.marks[k + 1:] if lv <= level), len(lines))
        parts.append("\n".join(lines[i + 1 if name == "garden" else i:end]).strip())
        covered = end
    return head + "\n\n".join(p for p in parts if p) + "\n", ""
