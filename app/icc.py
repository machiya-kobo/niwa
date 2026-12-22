"""An image's color profile (ICC) with what its colors need, and nothing about the display or the program it came from.

A screenshot's profile is often the display's own: it holds the display's name, its serial number and the day it was
made. clean() writes a new profile from a list of what stays: the tags a color is worked out from (KEEP), each read by
its type and written again with only the bytes that type uses, so nothing hides behind a tag, between two of them or in
a reserved field. The numbers themselves are copied as they are: the colors don't change. The name and the copyright
line, which the format asks for, are the same in every profile, and so is the header but for what the colors need.

A profile it can't follow is None, and the image is better off without it: a browser ignores a broken one too. The work
and the result grow only with the profile's size, and there is a limit to that. Standard library only, and nothing of
Niwa's: other programs take a copy of this file.
"""
import struct

MAX = 4 * 1024 * 1024                # bytes in a profile, unpacked: a printer's biggest has some 3 MB
TAGS = 100                           # a display's own has about 25
ROOM = 64                            # bytes a part may grow by, beside what fills it up to 4
CHANNELS = 15

HEAD = struct.Struct(">I4s4s4s4s4s12s4s4s4s4s4s8sI12s4s16s28s")
CLASSES = (b"mntr", b"scnr", b"prtr", b"spac")                 # the others aren't an image's own
SPACES = (b"RGB ", b"GRAY", b"CMYK")
D50 = 0xF6D6, 0x10000, 0xD32D        # the only white a profile is made for
NAME, RIGHTS = "Color profile", "Not given"


class Unclear(ValueError):
    """This profile, or this part of it, can't be followed."""


def clean(profile):
    """The profile's bytes with only what its colors need, or None when it can't be followed."""
    try:
        return written(memoryview(profile))
    except (Unclear, struct.error):
        return None


def written(p):
    size, _, version, kind, space, pcs, _, magic, *_, intent, white, _, _, _ = HEAD.unpack_from(p)
    count, = struct.unpack_from(">I", p, 128)
    if (size > min(len(p), MAX) or magic != b"acsp" or version[0] > 4 or kind not in CLASSES or space not in SPACES
            or pcs not in (b"XYZ ", b"Lab ") or count > TAGS
            or any(abs(a - b) > 655 for a, b in zip(struct.unpack(">3i", white), D50))):
        raise Unclear
    p, start, found = p[:size], 132 + 12 * count, {}
    for i in range(count):
        name, at, n = struct.unpack_from(">4sII", p, 132 + 12 * i)
        if at < start or n < 4 or at + n > size:
            raise Unclear
        found.setdefault(name, (at, n))                        # of two with one name, the first counts
    new = [(b"desc", described(NAME, version[0])), (b"cprt", rights(RIGHTS, version[0]))]
    made, total = {}, 0
    for name, read in KEEP.items():
        if name not in found:
            continue
        key = found[name], read
        if key not in made:                                    # tags may share their bytes
            try:
                made[key] = read(part(p, *found[name]))
            except (Unclear, struct.error):
                if name in SPARE:
                    continue
                raise
            total += len(made[key])
            if total > size + ROOM:                            # they overlap
                raise Unclear
        new.append((name, made[key]))
    body = Body(132 + 12 * len(new))
    table = b"".join(name + struct.pack(">II", body.add(data), len(data)) for name, data in new)
    head = HEAD.pack(body.end, b"", version[:2], kind, space, pcs, b"", magic, b"", b"", b"", b"", b"",
                     intent if intent < 4 else 0, struct.pack(">3I", *D50), b"", b"", b"")
    return b"".join((head, struct.pack(">I", len(new)), table, *body.all))


class Body:
    """Parts one after the other, each filled up to 4 bytes, and equal ones once."""

    def __init__(self, start):
        self.all, self.at, self.end = [], {}, start

    def add(self, data):
        """Where it is."""
        if data not in self.at:
            self.at[data] = self.end
            self.all.append(filled(data))
            self.end += len(self.all[-1])
        return self.at[data]


def filled(data):
    return data + b"\0" * (-len(data) % 4)


def part(d, at, n):
    """n bytes at `at`, all of them."""
    if at + n > len(d):
        raise Unclear
    return d[at:at + n]


def fields(d, form, at):
    return struct.unpack_from(">" + form, d, at)


def named(d, kind):
    if d[:4] != kind:
        raise Unclear
    return kind + b"\0\0\0\0"        # the type, and four bytes no program reads


def channels(*counts):
    if not all(1 <= n <= CHANNELS for n in counts):
        raise Unclear


# -- text of our own ---------------------------------------------------------------------------------------------------

def described(text, version):
    if version >= 4:
        return words(text)
    return b"desc\0\0\0\0" + struct.pack(">I", len(text) + 1) + text.encode("ascii") + bytes(1 + 8 + 3 + 67)


def rights(text, version):
    return words(text) if version >= 4 else b"text\0\0\0\0" + text.encode("ascii") + b"\0"


def words(text):
    return b"mluc\0\0\0\0" + struct.pack(">II4sII", 1, 12, b"enUS", 2 * len(text), 28) + text.encode("utf-16-be")


# -- the types a tag can have: each takes its bytes and gives those the type uses --------------------------------------

def xyz(d):
    return named(d, b"XYZ ") + part(d, 8, 12)


def matrix(d):
    return named(d, b"sf32") + part(d, 8, 36)


def cicp(d):
    return named(d, b"cicp") + part(d, 8, 4)


def curve(d):
    if d[:4] == b"para":
        which, = fields(d, "H", 8)
        if which > 4:
            raise Unclear
        return named(d, b"para") + struct.pack(">HH", which, 0) + part(d, 12, 4 * (1, 3, 4, 5, 7)[which])
    return named(d, b"curv") + part(d, 8, 4 + 2 * fields(d, "I", 8)[0])


def curves(d, at, count):
    """Some curves in a row, each filled up to 4 bytes."""
    out = []
    for _ in range(count):
        out.append(filled(curve(d[at:])))
        at += len(out[-1])
    return b"".join(out)


def lut(d):
    """mft1 and mft2: a matrix, a curve for each channel, a grid, and curves again."""
    kind = bytes(d[:4])
    if kind not in (b"mft1", b"mft2"):
        raise Unclear
    i, o, grid = fields(d, "3B", 8)
    channels(i, o)
    n, m = (256, 256) if kind == b"mft1" else fields(d, "HH", 48)
    if not (grid and n and m):
        raise Unclear
    size = 36 + n * i + grid ** i * o + m * o if kind == b"mft1" else 40 + 2 * (n * i + grid ** i * o + m * o)
    return named(d, kind) + bytes((i, o, grid, 0)) + part(d, 12, size)


def grid(d, at, i, o, width=0):
    """A grid of colors: 16 bytes for its points in each channel, how wide a number is where the type says so, and them."""
    points, body = part(d, at, i), at + 16
    if not width:
        width, body = part(d, at + 16, 1)[0], at + 20
        if width not in (1, 2):
            raise Unclear
    size = o * width
    for n in points:
        size *= n
    if not size:
        raise Unclear
    return bytes(points) + bytes(16 - i) + (bytes((width, 0, 0, 0)) if body == at + 20 else b"") + part(d, body, size)


def lut_ab(kind):
    """mAB and mBA: up to five parts, wherever their offsets say."""
    def read(d):
        head = named(d, kind)
        i, o = fields(d, "BB", 8)
        channels(i, o)
        inner, outer = (o, i) if kind == b"mAB " else (i, o)
        b, by, m, cube, a = fields(d, "5I", 12)
        if not b:
            raise Unclear
        body = Body(32)
        at = [body.add(curves(d, b, inner)), by and body.add(bytes(part(d, by, 48))), m and body.add(curves(d, m, inner)),
              cube and body.add(grid(d, cube, i, o)), a and body.add(curves(d, a, outer))]
        return b"".join((head, bytes((i, o, 0, 0)), struct.pack(">5I", *at), *body.all))
    return read


# -- mpet, the newest: a chain of steps in floating point --------------------------------------------------------------

def spread(d, head, at, count, read):
    """`head`, then a table at `at` of where each of some parts is, then those. Several may be one."""
    made, total, body, table = {}, 0, Body(at + 8 * count), []
    if not count:
        raise Unclear
    for where, n in struct.iter_unpack(">II", part(d, at, 8 * count)):
        if (where, n) not in made:
            new = read(part(d, where, n))
            total += len(new)
            if total > len(d) + ROOM:                          # they overlap
                raise Unclear
            made[where, n] = body.add(new), len(new)
        table.append(struct.pack(">II", *made[where, n]))
    return b"".join((head, *table, *body.all))


def steps(d):
    return spread(d, named(d, b"mpet") + part(d, 8, 8), 16, fields(d, "I", 12)[0], step)


def step(d):
    i, o = fields(d, "HH", 8)
    if d[:4] == b"cvst":
        return spread(d, named(d, b"cvst") + part(d, 8, 4), 12, i, pieces)
    if d[:4] == b"matf":
        return named(d, b"matf") + part(d, 8, 4 + 4 * (i + 1) * o)
    channels(i, o)
    return named(d, b"clut") + part(d, 8, 4) + grid(d, 12, i, o, 4)


def pieces(d):
    """A curve in pieces: where each ends, then each, a formula or samples."""
    count, = fields(d, "H", 8)
    if not count:
        raise Unclear
    out, at = [named(d, b"curf"), struct.pack(">HH", count, 0), part(d, 12, 4 * (count - 1))], 8 + 4 * count
    for _ in range(count):
        if d[at:at + 4] == b"parf":
            which, = fields(d, "H", at + 8)
            if which > 2:
                raise Unclear
            new = b"parf\0\0\0\0" + struct.pack(">HH", which, 0) + part(d, at + 12, 4 * (4, 5, 5)[which])
        else:
            new = named(d[at:], b"samf") + part(d, at + 8, 4 + 4 * fields(d, "I", at + 8)[0])
        out.append(new)
        at += len(new)
    return b"".join(out)


def from_device(d):
    return lut_ab(b"mAB ")(d) if d[:4] == b"mAB " else lut(d)


def to_device(d):
    return lut_ab(b"mBA ")(d) if d[:4] == b"mBA " else lut(d)


# The tags that stay, and how each is read
KEEP = {b"rXYZ": xyz, b"gXYZ": xyz, b"bXYZ": xyz, b"rTRC": curve, b"gTRC": curve, b"bTRC": curve, b"kTRC": curve,
        b"wtpt": xyz, b"bkpt": xyz, b"chad": matrix, b"cicp": cicp,
        b"A2B0": from_device, b"A2B1": from_device, b"A2B2": from_device,
        b"B2A0": to_device, b"B2A1": to_device, b"B2A2": to_device, b"gamt": to_device,
        b"D2B0": steps, b"D2B1": steps, b"D2B2": steps, b"D2B3": steps,
        b"B2D0": steps, b"B2D1": steps, b"B2D2": steps, b"B2D3": steps}
# The colors have other tags to come from, in Chromium always: one of these that can't be followed goes alone
SPARE = {b"bkpt", b"gamt", b"D2B0", b"D2B1", b"D2B2", b"D2B3", b"B2D0", b"B2D1", b"B2D2", b"B2D3"}
