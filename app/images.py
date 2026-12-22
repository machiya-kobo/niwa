"""An image's bytes without what its picture doesn't show, for every copy that leaves the vault: the ones Niwa serves
(Cleaned, below) and the ones Promote to post adds to the blog.

clean() writes the file again from the parts a browser draws from, and only those: a list of what stays, so anything
Niwa doesn't know is left out. Gone are EXIF (the place, the camera, the time, a thumbnail), XMP, IPTC, comments, text
chunks, and whatever follows the picture's end (a phone's motion clip or second image). The pixels aren't touched: no
decoding, no new compression. Two things stay that aren't pixels. One is the color profile, written again with only what
the colors need (icc.py): a screenshot's names the display it was made on, with its serial number. The other is which way
up the picture is, as the only entry of a new EXIF block, since a phone's photo would lie on its side without it.

An SVG is written again from its drawing: no metadata, comments, scripts, event handlers, editor's data or links to files,
and the images inside it are cleaned too. words() is the text it still has, for the scan.

A file it can't follow to its end raises BadImage: Niwa then copies or serves nothing. Anyone can ask for a published
image, so the work grows only with the file's size, there is a limit to that, and it takes little more memory than the
file itself: a raster image is read once and copied stretch by stretch (Parts), an SVG is never a tree in memory, and the
copies Niwa serves are on disk. Standard library only.
"""
import base64
import binascii
import hashlib
import io
import mmap
import os
import re
import shutil
import struct
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from xml.parsers import expat

import icc

SVG, XLINK, XML = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink", "http://www.w3.org/XML/1998/namespace"

MAX = 20 * 1024 * 1024               # bytes in an image
MAX_SVG = 2 * 1024 * 1024
PARTS = 50000                        # chunks, segments or frames in a raster image: a real one has a few thousand at most
SVG_PARTS = 100000                   # tags and attributes in an SVG, counted by its "<" and "="
SVG_PROFILES = 32 * 1024 * 1024      # bytes the color profiles of the images in an SVG unpack to, together
DEEP = 1000                          # elements inside each other in an SVG
ROOM = 200 * 1024 * 1024             # bytes of cleaned images Cleaned keeps on disk
AGAIN = 60                           # seconds before Niwa tries again when it couldn't write a copy

PNG_HEAD = b"\x89PNG\r\n\x1a\n"
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"cICP", b"mDCV", b"cLLI",
            b"sBIT", b"bKGD", b"pHYs", b"acTL", b"fcTL", b"fdAT"}
# JPEG segments the picture is decoded from: frames, Huffman and quantization tables, arithmetic coding, restart interval
JPEG_KEEP = set(range(0xC0, 0xD0)) | {0xDB, 0xDC, 0xDD, 0xDE, 0xDF}
FILLING = re.compile(rb"\xff+")
SCAN_END = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]")           # the next marker: not a stuffed 0xFF or a restart
PICTURE = re.compile(rb"\xff\xd8\xff[\xdb\xe0-\xef]")         # how a JPEG picture starts
GAIN_MAP = re.compile(rb"hdrgm|HDRGainMap|urn:iso:std:iso:ts:21496")
WEBP_KEEP = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF"}
SEP = "\x01"                          # between a namespace and a name, from expat: no XML file can hold this character
DATA_IMAGE = re.compile(r"\s*data:image/(?:png|jpe?g|gif|webp)\s*;\s*base64\s*,(.*)\Z", re.I | re.S)
# SVG attributes that are only numbers or ids the drawing needs: "10.1.2.3" in a path isn't an address
SHAPES = {"d", "points", "transform", "gradientTransform", "patternTransform", "viewBox", "values", "keyTimes",
          "keySplines", "keyPoints", "path", "rotate", "stroke-dasharray", "tableValues", "kernelMatrix", "x", "y", "dx", "dy"}


class BadImage(ValueError):
    """Niwa can't tell all of this file's parts apart; the message says why, for the page."""


class Parts:
    """What stays of a file: stretches of it, never copied, and bytes of Niwa's own, in order."""

    def __init__(self, data):
        self.data, self.all, self.size = data, [], 0
        self.left = ""                     # another whole picture that doesn't stay, in words (Promote says so)

    def keep(self, start, end):
        if self.all and type(self.all[-1]) is tuple and self.all[-1][1] == start:
            self.all[-1] = self.all[-1][0], end
        else:
            self.all.append((start, end))
        self.size += end - start

    def add(self, new):
        self.all.append(new)
        self.size += len(new)

    def __iter__(self):
        view = memoryview(self.data)
        for p in self.all:
            yield view[p[0]:p[1]] if type(p) is tuple else p


def clean(name, data, unpacked=None):
    """The image's bytes with only its picture."""
    return b"".join(parts(name, data, unpacked))


def parts(name, data, unpacked=None):
    """The Parts of the image's bytes that are its picture. What it is comes from its bytes, never from its name, except an
    SVG. unpacked, for the images in an SVG: [how many bytes of color profiles the file has so far]."""
    if len(data) > MAX:
        raise BadImage("it is over %d MB" % (MAX >> 20))
    try:
        if data[:8] == PNG_HEAD:
            return png(data, unpacked or [0])
        if data[:2] == b"\xff\xd8":
            return jpeg(data)
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return gif(data)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return webp(data)
        if name.lower().endswith(".svg"):
            return svg(data)
    except (IndexError, struct.error):
        raise BadImage("it is cut short or damaged") from None
    raise BadImage("it isn't a PNG, JPEG, GIF, WebP or SVG image")


def few(parts):
    if parts > PARTS:
        raise BadImage("it has too many parts")


def take(data, at, n):
    """n bytes at `at`, all of them. For a few bytes: whole() doesn't copy."""
    return data[at:whole(data, at, n)]


def whole(data, at, n):
    """Where the n bytes at `at` end, once they are all there."""
    if at + n > len(data):
        raise BadImage("it is cut short or damaged")
    return at + n


# -- which way up ------------------------------------------------------------------------------------------------------

def turned(tiff):
    """The orientation (2 to 8) an EXIF block's TIFF data gives, or 0 for upright, none, or data that can't be read."""
    try:
        end = {b"II*\0": "<", b"MM\0*": ">"}[tiff[:4]]
        at, = struct.unpack_from(end + "I", tiff, 4)
        count, = struct.unpack_from(end + "H", tiff, at)
        for i in range(count):
            tag, kind, n, value = struct.unpack_from(end + "HHIH", tiff, at + 2 + 12 * i)
            if tag == 0x0112:
                return value if kind == 3 and n == 1 and 2 <= value <= 8 else 0
    except (KeyError, struct.error):
        pass
    return 0


def upright(value):
    """TIFF data for an EXIF block that only says which way up the picture is."""
    return b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, value, 0, 0)


# -- the color profile -------------------------------------------------------------------------------------------------

def packed(body, unpacked):
    """The bytes of a PNG's iCCP chunk with a clean profile and a name that says nothing, or None."""
    name = body.find(b"\0", 0, 80)         # its name, a 0, how it is packed (0 is the only way), and the packed profile
    if name < 1 or body[name + 1:name + 2] != b"\0":
        return None
    try:
        profile = zlib.decompressobj().decompress(body[name + 2:], icc.MAX)
    except zlib.error:
        return None
    unpacked[0] += len(profile)
    if unpacked[0] > SVG_PROFILES:
        raise BadImage("it has too many parts")
    new = icc.clean(profile)
    return new and b"ICC profile\0\0" + zlib.compress(new, 9)


def joined(data, pieces):
    """The clean profile from a JPEG's segments of it, [(number, how many, start, end)] in the file's order, or None."""
    if (sorted(p[0] for p in pieces) != list(range(1, len(pieces) + 1)) or any(p[1] != len(pieces) for p in pieces)
            or sum(end - start for _, _, start, end in pieces) > icc.MAX):
        return None
    return icc.clean(b"".join(data[start:end] for _, _, start, end in sorted(pieces)))


def split(profile):
    """A JPEG's segments for it."""
    step = 65535 - 2 - 14
    count = -(-len(profile) // step)
    return b"".join(b"\xff\xe2" + struct.pack(">H", len(piece) + 16) + b"ICC_PROFILE\0" + bytes((k + 1, count)) + piece
                    for k in range(count) for piece in [profile[k * step:(k + 1) * step]])


# -- the formats -------------------------------------------------------------------------------------------------------

def png(data, unpacked):
    out, at, seen, count = Parts(data), 8, set(), 0
    out.keep(0, 8)
    while b"IEND" not in seen:
        size, = struct.unpack(">I", take(data, at, 4))
        kind, end = take(data, at + 4, 4), whole(data, at, size + 12)
        if not seen and kind != b"IHDR":
            raise BadImage("it is cut short or damaged")
        new = None
        if kind == b"eXIf" and kind not in seen:
            turn = turned(data[at + 8:min(end - 4, at + 65536)])
            new = turn and upright(turn)
        elif kind == b"iCCP" and kind not in seen:         # the first one counts, whatever it holds
            new = packed(data[at + 8:min(end - 4, at + 65536 + icc.MAX)], unpacked)
        if new:
            body = kind + new
            out.add(struct.pack(">I", len(new)) + body + struct.pack(">I", binascii.crc32(body)))
        elif kind in PNG_KEEP:
            out.keep(at, end)
        elif not kind[0] & 0x20:           # a capital first letter: the picture can't be drawn without it
            raise BadImage("it has a part Niwa doesn't know")
        seen.add(kind)
        at = end
        count += 1
        few(count)
    if b"IDAT" not in seen:
        raise BadImage("it has no picture")
    return out


def jpeg(data):
    jfif, out, at, turn, drawn, count = b"", Parts(data), 2, None, False, 0
    profile, spot = [], 0                  # the color profile's segments, and where in `out` the first one was
    while True:
        fill = FILLING.match(data, at)     # any number of 0xFF may come before a marker
        if not fill:
            raise BadImage("it is cut short or damaged")
        marker, at = data[fill.end()], fill.end() + 1
        count += 1
        few(count)
        if marker == 0xD9:
            break
        size, = struct.unpack(">H", take(data, at, 2))
        if size < 2:
            raise BadImage("it is cut short or damaged")
        end = whole(data, at, size)
        body = data[at + 2:end]
        if marker in JPEG_KEEP:
            out.keep(at - 2, end)
        elif marker == 0xDA:               # a scan: its header, then its data up to the next marker
            m = SCAN_END.search(data, end)
            if not m:
                raise BadImage("it is cut short or damaged")
            stop = m.start()
            while stop > end and data[stop - 1] == 0xFF:                            # 0xFF before a marker is filling
                block = data[max(end, stop - 65536):stop]
                stop -= len(block) - len(block.rstrip(b"\xff"))
            out.keep(at - 2, stop)
            end, drawn = m.start(), True
        elif marker == 0xE0 and body.startswith(b"JFIF\0") and len(body) >= 14 and not jfif:
            jfif = b"\xff\xe0\x00\x10" + body[:12] + b"\0\0"                       # its density, not its thumbnail
        elif marker == 0xE1 and body.startswith(b"Exif\0") and turn is None:
            turn = turned(body[6:])
        elif marker == 0xE2 and body.startswith(b"ICC_PROFILE\0") and len(body) >= 14:
            if not drawn:                  # later than that, nobody reads it
                spot = spot if profile else len(out.all)
                profile.append((body[12], body[13], at + 16, end))
        elif marker == 0xEE and body.startswith(b"Adobe"):
            out.keep(at - 2, end)          # how Adobe's programs store the colors
        elif not 0xE0 <= marker <= 0xEF and marker != 0xFE:
            raise BadImage("it has a part Niwa doesn't know")
        at = end
    if not drawn:
        raise BadImage("it has no picture")
    if PICTURE.search(data, at):           # a second JPEG after the first one's end
        out.left = "an HDR gain map" if GAIN_MAP.search(data) else "a second picture"
    new = joined(data, profile) if profile else None
    if new:
        out.all.insert(spot, split(new))
    exif = b"Exif\0\0" + upright(turn) if turn else b""
    out.add(b"\xff\xd9")
    out.all.insert(0, b"\xff\xd8" + jfif + (b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif if exif else b""))
    return out


def gif(data):
    def table(flags):
        return 3 << ((flags & 7) + 1) if flags & 0x80 else 0

    def blocks(at):
        """The end of the sub-blocks that start at `at`."""
        while data[at]:
            at += 1 + data[at]
        return at + 1

    at = whole(data, 0, 13 + table(take(data, 0, 13)[10]))
    out, control, frames = Parts(data), None, 0
    out.keep(0, at)
    while data[at] != 0x3B:
        start = at
        if data[at] == 0x2C:               # a frame, with the control block before it
            at = blocks(at + 10 + table(take(data, at, 10)[9]) + 1)
            if control:
                out.keep(*control)
            out.keep(start, at)
            control, frames = None, frames + 1
            few(frames)
        elif data[at] == 0x21:
            label = data[at + 1]
            at = blocks(at + 2)
            if label == 0xF9:
                control = start, at
            elif label == 0xFF and data[start + 3:start + 14] in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                loop = take(data, start + 14, 5)
                if loop[:2] == b"\x03\x01":                    # how often it repeats, and nothing after that
                    out.add(data[start:start + 14] + loop[:4] + b"\0")
            elif label == 0x01:
                control = None             # a text block, which browsers don't draw, and the control block before it
        else:
            raise BadImage("it is cut short or damaged")
        few(len(out.all))
    if not frames:
        raise BadImage("it has no picture")
    out.add(b";")
    return out


def riff(data, at, end, count):
    """The chunks from `at` to `end`: [(name, where its bytes start, and end)]. count: [how many the file has so far]."""
    out = []
    while at < end:
        size, = struct.unpack("<I", take(data, at + 4, 4))
        out.append((data[at:at + 4], at + 8, whole(data, at + 8, size)))
        at += 8 + size + (size & 1)
        count[0] += 1
        few(count[0])
    return out


def webp(data):
    def keep(start, end):
        """A chunk as it is, but for the byte that fills an odd one up."""
        out.keep(start - 8, end)
        if (end - start) & 1:
            out.add(b"\0")

    end, count = 8 + struct.unpack("<I", take(data, 4, 4))[0], [0]
    whole(data, 0, end)
    chunks, out, drawn = riff(data, 12, end, count), Parts(data), False
    exif = next((data[a:min(b, a + 65536)] for kind, a, b in chunks if kind == b"EXIF"), b"")
    turn = turned(exif[6:] if exif.startswith(b"Exif\0") else exif)
    flags = data[chunks[0][1]] if chunks and chunks[0][0] == b"VP8X" else 0
    a, b = next(((a, b) for kind, a, b in chunks if kind == b"ICCP"), (0, 0))              # the first one counts
    profile = icc.clean(data[a:b]) if flags & 0x20 and b - a <= icc.MAX else None         # and none its flags don't name
    for kind, a, b in chunks:
        if kind == b"ICCP" and profile:
            out.add(kind + struct.pack("<I", len(profile)) + profile)
            profile = None
        if kind not in WEBP_KEEP:
            continue
        if kind == b"VP8X":                # its flags say which other chunks there are: XMP is gone, EXIF nearly always
            head = take(data, a, 10) if b - a >= 10 else take(b"", 0, 10)
            gone = 0x0C if profile else 0x2C
            out.add(kind + struct.pack("<I", 10) + bytes([head[0] & ~gone | (0x08 if turn else 0)]) + head[1:])
        elif kind == b"ANMF":              # a frame: 16 bytes, then chunks of its own
            whole(data, a, 16)
            inner = [(x, y) for k, x, y in riff(data, a + 16, b, count) if k in (b"ALPH", b"VP8 ", b"VP8L")]
            out.add(kind + struct.pack("<I", 16 + sum(8 + y - x + ((y - x) & 1) for x, y in inner)))
            out.keep(a, a + 16)
            for x, y in inner:
                keep(x, y)
        else:
            keep(a, b)
        drawn = drawn or kind in (b"VP8 ", b"VP8L", b"ANMF")
    if not drawn:
        raise BadImage("it has no picture")
    if turn and chunks[0][0] == b"VP8X":
        body = upright(turn)
        out.add(b"EXIF" + struct.pack("<I", len(body)) + body)
    out.all.insert(0, b"RIFF" + struct.pack("<I", out.size + 4) + b"WEBP")
    return out


# -- SVG ---------------------------------------------------------------------------------------------------------------

def svg(data):
    if len(data) > MAX_SVG:
        raise BadImage("it is over %d MB, too much for an SVG" % (MAX_SVG >> 20))
    data = data[:]                         # expat wants bytes
    if data.count(b"<") + data.count(b"=") > SVG_PARTS:           # before expat makes a list of an element's attributes
        raise BadImage("it has too many parts")
    try:
        return [Drawing().read(data)]
    except (expat.ExpatError, LookupError, ValueError) as err:
        raise err if isinstance(err, BadImage) else BadImage("its XML can't be read") from None


TEXT = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\r": "&#13;"})
VALUE = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "\r": "&#13;", "\n": "&#10;", "\t": "&#9;"})


class Drawing:
    """Writes an SVG again as expat reads it, with only the drawing: SVG's own elements and attributes. Nothing but the
    text written so far is kept, and the names of the open elements."""

    def __init__(self):
        self.out, self.open, self.skip, self.run = io.StringIO(), [], 0, []
        self.bare = False                  # has the element just opened nothing in it yet?
        self.links = False                 # is there an xlink:href?
        self.unpacked = [0]                # bytes of color profiles, in all its images

    def read(self, data):
        p = expat.ParserCreate(namespace_separator=SEP)
        p.buffer_text = p.ordered_attributes = True
        p.StartDoctypeDeclHandler, p.SkippedEntityHandler = self.doctype, self.unknown
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = self.start, self.end, self.text
        p.Parse(data, True)
        spaces = ' xmlns="%s"' % SVG + (' xmlns:xlink="%s"' % XLINK if self.links else "")
        return ("<svg" + spaces + self.out.getvalue() + "\n").encode("utf-8")

    def doctype(self, name, system, public, subset):
        if subset:                         # entities: text the file only makes up when it is read
            raise BadImage("its DOCTYPE defines entities: save it as a plain SVG")

    def unknown(self, name, parameter):
        raise BadImage("its XML can't be read")

    def start(self, name, attrs):
        if self.skip:
            self.skip += 1
            return
        space, _, local = name.rpartition(SEP)
        if not self.open and (space, local) != (SVG, "svg"):
            raise BadImage("it isn't an SVG drawing")
        if space == SVG and local == "foreignObject":
            raise BadImage("it has HTML inside (foreignObject): save it with its text as SVG text")
        if space != SVG or local in ("metadata", "script"):
            self.skip = 1                  # what comes after it stays
            return
        if len(self.open) == DEEP or ":" in local:
            raise BadImage("its XML can't be read" if ":" in local else "it has too many parts")
        self.flush()
        if self.bare:
            self.out.write(">")
        if self.open:
            self.out.write("<" + local)    # the first one's name and namespaces are read()'s
        for key, value in zip(attrs[::2], attrs[1::2]):
            self.attribute(local, key, value)
        self.open.append(local)
        self.bare = True

    def attribute(self, element, key, value):
        space, _, local = key.rpartition(SEP)
        if ":" in local:
            raise BadImage("its XML can't be read")
        if local == "href" and space in ("", XLINK):
            value = reference(element, value, self.unpacked)
            if value is None:
                return
        elif space not in ("", XML) or local == "content" or local.lower().startswith(("on", "data-")):
            return                         # `content` is where draw.io keeps the file it was drawn from
        elif "data:image" in value.lower():
            raise BadImage("it has an image inside a style")
        self.links = self.links or space == XLINK
        self.out.write(' %s%s="' % ({XLINK: "xlink:", XML: "xml:"}.get(space, ""), local))
        self.out.write(value.translate(VALUE))
        self.out.write('"')

    def text(self, text):
        if self.open and not self.skip:
            self.run.append(text)

    def flush(self):
        """Writes the text since the last tag that stays, in one piece: what went from its middle can't split a word."""
        text, self.run = "".join(self.run), []
        if "data:image" in text.lower():
            raise BadImage("it has an image inside a style")
        if text:
            self.out.write((">" if self.bare else "") + text.translate(TEXT))
            self.bare = False

    def end(self, name):
        if self.skip:
            self.skip -= 1
            return
        self.flush()
        local = self.open.pop()
        self.out.write(" />" if self.bare else "</%s>" % local)
        self.bare = False


def reference(element, value, unpacked):
    """An href to keep, or None: a part of this drawing, a link's address, or an image inside the file, cleaned. A
    drawing shown as an image never loads another file, so the path of one would only tell where it was made."""
    if value.strip().startswith("#"):
        return value
    if value.lstrip()[:5].lower() == "data:":
        m = DATA_IMAGE.match(value)
        if not m:
            raise BadImage("it has a file inside that isn't a PNG, JPEG, GIF or WebP image")
        try:
            inner = clean("", base64.b64decode("".join(m.group(1).split()), validate=True), unpacked)
        except binascii.Error:
            raise BadImage("an image inside it can't be read") from None
        return value[:m.start(1)] + base64.b64encode(inner).decode("ascii")
    if element == "a" and re.match(r"\s*(?:https?://|mailto:)", value, re.I):
        return value
    return None


def words(name, data):
    """The text a cleaned SVG still has, one piece a line: what it shows, its names, its links; and each text it draws in
    pieces, in one. "" for other images."""
    if data[:4] in (b"\x89PNG", b"RIFF", b"GIF8") or data[:2] == b"\xff\xd8" or not name.lower().endswith(".svg"):
        return ""
    out, run, drawn, depth, pieces = [], [], [], 0, 0

    def flush():
        text = "".join(run)
        run.clear()
        if text.strip():
            out.append(text.strip())
        if depth:
            drawn.append(text)

    def start(element, attrs):
        nonlocal depth, pieces
        flush()
        out.extend(v.strip() for k, v in zip(attrs[::2], attrs[1::2])
                   if k not in SHAPES and not k.startswith("xmlns") and v.strip() and v.lstrip()[:5].lower() != "data:")
        pieces += bool(depth)
        depth += bool(depth) or element == "text"

    def end(element):
        nonlocal depth, pieces
        flush()
        depth -= bool(depth)
        if drawn and not depth:
            if pieces:
                out.append("".join(line.strip() for line in "".join(drawn).split("\n")))
            drawn.clear()
            pieces = 0
    p = expat.ParserCreate()
    p.buffer_text = p.ordered_attributes = True
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, run.append
    p.Parse(data, True)
    return "\n".join(t for t in out if t)


# -- the copies Niwa serves --------------------------------------------------------------------------------------------

def load(path, size):
    """The file's bytes in a mapping of their own, which goes back to the system when nothing uses it any more. Python's
    allocator would keep that much for the thread, and a few threads of it fill a small container."""
    if not size:
        return b""
    data, at = mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS), 0
    with open(path, "rb", buffering=0) as f:
        with memoryview(data) as view:
            while at < size and (n := f.readinto(view[at:])):
                at += n
    if at < size:
        raise OSError("%s changed while it was read" % os.path.basename(path))
    return data


def stamp(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino


class Copy:
    """A cleaned image, open: its size, its tag, the picture left out of it (Parts.left), and its bytes (read(), or pour()
    into a socket a little at a time)."""

    def __init__(self, file, size, tag, left=""):
        self.file, self.size, self.tag, self.left = file, size, tag, left

    def __len__(self):
        return self.size

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()

    def read(self):
        return self.file.read()

    def pour(self, out):
        shutil.copyfileobj(self.file, out, 65536)


class Cleaned:
    """Vault images as every listener serves them: clean()'s copy, made once for each state of the file and kept in
    `folder` (emptied of them when Niwa starts) up to ROOM bytes, the longest unused going first. A refusal is kept too,
    so asking again costs nothing. One thread reads and cleans, an image at a time, whoever asks, and the others wait
    without holding any of it. The vault's file is only read."""

    def __init__(self, folder=None, room=ROOM):
        self.folder, self.room, self.size, self.made = folder, room, 0, 0
        self.ready = False
        self.kept = OrderedDict()          # path -> (the file's stamp, the copy's file, its size, its tag, Parts.left)
        self.said = {}                     # path -> (the file's stamp, (tag, why not), when to try again): look()'s answers
        self.lock, self.worker = threading.Lock(), ThreadPoolExecutor(1, "images")

    def get(self, path):
        """The Copy, for a `with`. BadImage when it can't be cleaned, OSError when it can't be read."""
        copy = self.find(path, stamp(path)) or self.worker.submit(self.make, path).result()
        if isinstance(copy, str):
            raise BadImage(copy)
        return copy

    def find(self, path, now):
        with self.lock:
            then, (_, why), again = self.said.get(path, (None, ("", ""), 0))
            if then == now and why and (not again or time.monotonic() < again):
                raise BadImage(why)
            then, file, size, tag, left = self.kept.get(path, (None, "", 0, "", ""))
            if then != now:
                return None
            try:
                copy = Copy(open(file, "rb"), size, tag, left)
            except OSError:                # somebody emptied the folder: made again
                return None
            self.kept.move_to_end(path)
            return copy

    def make(self, path):
        """The Copy, or why there is none. Only the worker's thread runs this."""
        now, tag, why, again, tmp = stamp(path), "", "", 0, ""
        try:
            copy = self.find(path, now)    # made while this one waited
            if copy:
                return copy
        except BadImage as err:
            return str(err)
        try:
            if now[2] > MAX:
                raise BadImage("it is over %d MB" % (MAX >> 20))
            new = parts(path, load(path, now[2]))
            size, sha, left = sum(len(p) for p in new), hashlib.sha256(), getattr(new, "left", "")
            try:
                self.free(size)
                self.made += 1
                tmp = os.path.join(self.folder, str(self.made))
                with open(tmp, "xb") as f:
                    for p in new:
                        f.write(p)
                        sha.update(p)
                tag = sha.hexdigest()[:12]
            except OSError:
                again = time.monotonic() + AGAIN
                raise BadImage("Niwa can't write its copy") from None
        except BadImage as err:
            why = str(err)
        except OSError:
            raise
        except Exception as err:           # a mistake of Niwa's own: remembered too, or every request would repeat it
            print("niwa: cleaning an image failed: %s" % type(err).__name__, flush=True)
            why = "Niwa can't read it"
        with self.lock:
            if len(self.said) > 5000:
                self.said.clear()
            self.said[path] = now, (tag, why), again
            if path in self.kept:          # the copy of an older state of the file
                self.drop(path)
            if tag:
                self.kept[path] = now, tmp, size, tag, left
                self.size += size
                return Copy(open(tmp, "rb"), size, tag, left)
        if tmp:
            remove(tmp)
        return why

    def free(self, size):
        """Makes room for a copy: the folder, the first time, and then the oldest copies out."""
        if not self.ready:
            self.folder = self.folder or tempfile.mkdtemp(prefix="niwa-images-")
            os.makedirs(self.folder, mode=0o700, exist_ok=True)
            for name in os.listdir(self.folder):
                if name.isdigit():         # what the last run left; anything else isn't Niwa's
                    remove(os.path.join(self.folder, name))
            self.ready = True
        with self.lock:
            for path in list(self.kept):
                if self.size + size <= self.room:
                    break
                self.drop(path)

    def drop(self, path):
        _, file, size, _, _ = self.kept.pop(path)
        self.size -= size
        remove(file)

    def look(self, path):
        """(tag, "") for an image that can be served, ("", why) for one that can't, for a page that shows it. The tag
        goes into its address, so a browser or a proxy never shows an older copy; the file is read again only when its
        times or its size changed."""
        try:
            now = stamp(path)
            then, answer, again = self.said.get(path, (None, None, 0))
            if then == now and not again:
                return answer
            with self.get(path) as copy:
                return copy.tag, ""
        except BadImage as err:
            return "", str(err)
        except OSError:
            return "", "the file can't be read"


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
