"""The one edit Niwa makes to a note's file: a frontmatter line set, added or removed, every other byte as it was.

vaultkit's edit_front works on decoded text with "\\n" line ends, as the garden reads a note; this does the same edit (its
key_extent and yaml_scalar) on the file's own lines, so a note written with "\\r\\n" keeps it, on the changed line too.
"""
import re

from vaultkit import EditError
from vaultkit.front import FRONT_RE, note_front
from vaultkit.frontmatter import key_extent, yaml_scalar

LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")       # as Python reads a text file's lines: "\r" ends one too


def bare(line):
    return line.rstrip("\r\n")


def as_read(text):
    """The text as the garden reads it from the file, every line end "\\n"."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split(text):
    """(the opening line, the frontmatter's lines, the rest from the closing line on), each line with its own end."""
    m = FRONT_RE.match(as_read(text))
    if not m:
        raise EditError(422, "note has no frontmatter")
    lines = LINE.findall(text)
    n = m.group(1).count("\n") + 2
    return lines[0], lines[1:n], "".join(lines[n:])


def edit(data, scalars):
    """The file's bytes with these top-level keys set (or, with None or "", removed)."""
    opening, front, rest = split(data.decode("utf-8"))
    for key, value in scalars.items():
        at = key_extent([bare(line) for line in front], key)
        new = [] if value in (None, "") else ["%s: %s" % (key, yaml_scalar(value))]
        like = front[at[0]] if at else opening
        new = [line + like[len(bare(like)):] for line in new]
        front[slice(*at) if at else slice(len(front), None)] = new
    text = opening + "".join(front) + rest
    if note_front(as_read(text)) is None:
        raise EditError(422, "frontmatter can't be edited: invalid YAML, aliases or too large")
    return text.encode("utf-8")
