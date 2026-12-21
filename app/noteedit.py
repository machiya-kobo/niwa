"""The one edit Niwa makes to a note's file: a frontmatter line set, added or removed, every other byte as it was.

vaultkit's edit_front works on decoded text with "\\n" line ends, as the garden reads a note; this does the same edit (its
key_extent and yaml_scalar) on the file's own lines, so a note written with "\\r\\n" keeps it, on the changed line too.
"""
import re

import yaml

from vaultkit import EditError
from vaultkit.front import FRONT_RE, load_yaml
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


def decoded(data, any_encoding=False):
    """The file's text. A file that isn't UTF-8 is refused, or with any_encoding read with its odd bytes kept aside
    (surrogateescape) when they are all in the body, which the edit never touches."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        if not any_encoding:
            raise EditError(422, "this note isn't saved as UTF-8, so Niwa won't change it: save it as UTF-8 in your "
                                 "editor, then try again")
    text = data.decode("utf-8", "surrogateescape")
    opening, front, _ = split(text)
    if re.search("[\ud800-\udfff]", opening + "".join(front)):
        raise EditError(422, "this note's front matter isn't saved as UTF-8, so Niwa can't change it: save the note as "
                             "UTF-8 in your editor, then try again")
    return text


def front_of(text):
    """The frontmatter as the garden reads it: ({key: value}, {key: the lines it is on}), top level only."""
    opening, front, _ = split(text)
    try:
        fm = load_yaml(FRONT_RE.match(as_read(text)).group(1))         # what note_front reads, and {} for an empty one
    except yaml.YAMLError:
        fm = False
    if not isinstance(fm, dict) and fm is not None:
        raise EditError(422, "frontmatter can't be edited: invalid YAML, aliases or too large")
    if not fm:
        return {}, {}
    lines = {}
    for key, _ in yaml.compose(as_read("".join(front)), Loader=yaml.SafeLoader).value:
        lines.setdefault(key.value, []).append(key.start_mark.line + 2)
    return fm, lines


def edit(data, scalars, any_encoding=False):
    """The file's bytes with these top-level keys set (or, with None or "", removed). EditError, and nothing to write,
    unless reading the result back gives exactly that: each key once with its new value, every other key as it was and
    the rest of the file the same."""
    text = decoded(data, any_encoding)
    before, lines = front_of(text)
    for key in scalars:
        if len(lines.get(key, ())) > 1:
            raise EditError(409, "its front matter has %d %s lines (%s), and only the last one counts: keep one, then "
                                 "try again. Nothing was changed" % (len(lines[key]), key, ", ".join(
                                     "line %d" % n for n in lines[key])))
    opening, front, rest = split(text)
    for key, value in scalars.items():
        at = key_extent([bare(line) for line in front], key)
        new = [] if value in (None, "") else ["%s: %s" % (key, yaml_scalar(value))]
        like = front[at[0]] if at else opening
        new = [line + like[len(bare(like)):] for line in new]
        front[slice(*at) if at else slice(len(front), None)] = new
    front = front or [opening[len(bare(opening)):]]             # emptied: "---" twice in a row isn't front matter
    out = (opening + "".join(front) + rest).encode("utf-8", "surrogateescape")
    if not took(out, scalars, before, rest, any_encoding):
        raise EditError(422, "Niwa can't set %s in this note's front matter as it is written (a quoted key, or keys in "
                             "braces, for example): change it in your editor. Nothing was changed" % " and ".join(scalars))
    return out


def took(out, scalars, before, rest, any_encoding):
    try:
        text = decoded(out, any_encoding)
        after, lines = front_of(text)
    except EditError:
        return False
    others = lambda fm: repr({k: v for k, v in fm.items() if k not in scalars})       # repr: a .nan equals itself
    return (split(text)[2] == rest and others(after) == others(before) and all(
        key not in lines if value in (None, "") else
        len(lines.get(key, ())) == 1 and type(after[key]) is type(value) and after[key] == value
        for key, value in scalars.items()))
