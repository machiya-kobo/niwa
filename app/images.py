"""An image's bytes without what its picture doesn't show, for a copy that goes to the blog (Promote to post).

clean() writes the file again from the parts a browser draws from, and only those: a list of what stays, so anything
Niwa doesn't know is left out. Gone are EXIF (the place, the camera, the time, a thumbnail), XMP, IPTC, comments, text
chunks, and whatever follows the picture's end (a phone's motion clip or second image). The pixels aren't touched: no
decoding, no new compression. Two things stay that aren't pixels: the color profile, and which way up the picture is, as
the only entry of a new EXIF block, since a phone's photo would lie on its side without it.

An SVG is written again from its drawing: no metadata, comments, scripts, event handlers, editor's data or links to files,
and the images inside it are cleaned too. words() is the text it still has, for the scan.

A file it can't follow to its end raises BadImage: Niwa then copies nothing. Standard library only.
"""
import base64
import binascii
import re
import struct
import xml.etree.ElementTree as ET
from xml.parsers import expat

SVG, XLINK, XML = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink", "http://www.w3.org/XML/1998/namespace"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)

PNG_HEAD = b"\x89PNG\r\n\x1a\n"
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"mDCV", b"cLLI",
            b"sBIT", b"bKGD", b"pHYs", b"acTL", b"fcTL", b"fdAT"}
# JPEG segments the picture is decoded from: frames, Huffman and quantization tables, arithmetic coding, restart interval
JPEG_KEEP = set(range(0xC0, 0xD0)) | {0xDB, 0xDC, 0xDD, 0xDE, 0xDF}
SCAN_END = re.compile(rb"\xff+[^\x00\xff\xd0-\xd7]")          # the next marker: not a stuffed 0xFF or a restart
WEBP_KEEP = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}
DATA_IMAGE = re.compile(r"\s*data:image/(?:png|jpe?g|gif|webp)\s*;\s*base64\s*,(.*)\Z", re.I | re.S)
# SVG attributes that are only numbers or ids the drawing needs: "10.1.2.3" in a path isn't an address
SHAPES = {"d", "points", "transform", "gradientTransform", "patternTransform", "viewBox", "values", "keyTimes",
          "keySplines", "keyPoints", "path", "rotate", "stroke-dasharray", "tableValues", "kernelMatrix", "x", "y", "dx", "dy"}


class BadImage(ValueError):
    """Niwa can't tell all of this file's parts apart; the message says why, for the page."""


def clean(name, data):
    """The image's bytes with only its picture. What it is comes from its bytes, never from its name, except an SVG."""
    try:
        if data.startswith(PNG_HEAD):
            return png(data)
        if data.startswith(b"\xff\xd8"):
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


def take(data, at, n):
    """n bytes at `at`, all of them."""
    if n < 0 or at + n > len(data):
        raise BadImage("it is cut short or damaged")
    return data[at:at + n]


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


# -- the formats -------------------------------------------------------------------------------------------------------

def png(data):
    out, at, seen = [PNG_HEAD], 8, set()
    while b"IEND" not in seen:
        size, = struct.unpack(">I", take(data, at, 4))
        kind, whole = take(data, at + 4, 4), take(data, at, size + 12)
        if not seen and kind != b"IHDR":
            raise BadImage("it is cut short or damaged")
        if kind == b"eXIf" and turned(whole[8:-4]) and kind not in seen:
            body = kind + upright(turned(whole[8:-4]))
            out.append(struct.pack(">I", len(body) - 4) + body + struct.pack(">I", binascii.crc32(body)))
        elif kind in PNG_KEEP:
            out.append(whole)
        elif not kind[0] & 0x20:           # a capital first letter: the picture can't be drawn without it
            raise BadImage("it has a part Niwa doesn't know")
        seen.add(kind)
        at += size + 12
    if b"IDAT" not in seen:
        raise BadImage("it has no picture")
    return b"".join(out)


def jpeg(data):
    head, out, at, turn, drawn = [], [], 2, None, False
    while True:
        if take(data, at, 1) != b"\xff":
            raise BadImage("it is cut short or damaged")
        while take(data, at, 1) == b"\xff":           # any number of 0xFF may come before a marker
            at += 1
        marker, at = data[at], at + 1
        if marker == 0xD9:
            break
        size, = struct.unpack(">H", take(data, at, 2))
        body = take(data, at + 2, size - 2)
        whole = b"\xff" + bytes([marker]) + data[at:at + size]
        at += size
        if marker in JPEG_KEEP:
            out.append(whole)
        elif marker == 0xDA:               # a scan: its header, then its data up to the next marker
            m = SCAN_END.search(data, at)
            if not m:
                raise BadImage("it is cut short or damaged")
            out.append(whole + data[at:m.start()])
            at, drawn = m.start(), True
        elif marker == 0xE0 and body.startswith(b"JFIF\0") and len(body) >= 14 and not head:
            head.append(b"\xff\xe0\x00\x10" + body[:12] + b"\0\0")                 # its density, not its thumbnail
        elif marker == 0xE1 and body.startswith(b"Exif\0") and turn is None:
            turn = turned(body[6:])
        elif marker == 0xE2 and body.startswith(b"ICC_PROFILE\0") or marker == 0xEE and body.startswith(b"Adobe"):
            out.append(whole)              # the color profile, and how Adobe's programs store the colors
        elif not 0xE0 <= marker <= 0xEF and marker != 0xFE:
            raise BadImage("it has a part Niwa doesn't know")
    if not drawn:
        raise BadImage("it has no picture")
    if turn:
        body = b"Exif\0\0" + upright(turn)
        head.append(b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body)
    return b"\xff\xd8" + b"".join(head + out) + b"\xff\xd9"


def gif(data):
    def table(flags):
        return 3 << ((flags & 7) + 1) if flags & 0x80 else 0

    def blocks(at):
        """The end of the sub-blocks that start at `at`."""
        while take(data, at, 1) != b"\0":
            at += 1 + len(take(data, at + 1, data[at]))
        return at + 1

    at = 13 + table(take(data, 0, 13)[10])
    out, control, drawn = [take(data, 0, at)], b"", False
    while take(data, at, 1) != b";":
        start = at
        if data[at] == 0x2C:               # a frame, with the control block before it
            at = blocks(at + 10 + table(take(data, at, 10)[9]) + 1)
            out += [control, data[start:at]]
            control, drawn = b"", True
        elif data[at] == 0x21:
            label = take(data, at, 2)[1]
            at = blocks(at + 2)
            if label == 0xF9:
                control = data[start:at]
            elif label == 0xFF and data[start + 3:start + 14] in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                loop = take(data, start + 14, 5)
                if loop[:2] == b"\x03\x01":                    # how often it repeats, and nothing after that
                    out.append(data[start:start + 14] + loop[:4] + b"\0")
            elif label == 0x01:
                control = b""              # a text block, which browsers don't draw, and the control block before it
        else:
            raise BadImage("it is cut short or damaged")
    if not drawn:
        raise BadImage("it has no picture")
    return b"".join(out) + b";"


def riff(data, at, end):
    """The chunks from `at` to `end`: [(name, bytes)]."""
    out = []
    while at < end:
        size, = struct.unpack("<I", take(data, at + 4, 4))
        out.append((data[at:at + 4], take(data, at + 8, size)))
        at += 8 + size + (size & 1)
    return out


def chunk(kind, body):
    return kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)


def webp(data):
    end = 8 + struct.unpack("<I", take(data, 4, 4))[0]
    take(data, 0, end)
    parts = riff(data, 12, end)
    exif = next((body for kind, body in parts if kind == b"EXIF"), b"")
    turn, out, drawn = turned(exif[6:] if exif.startswith(b"Exif\0") else exif), [], False
    for kind, body in parts:
        if kind not in WEBP_KEEP:
            continue
        if kind == b"VP8X":                # its flags say which other chunks there are: XMP is gone, EXIF nearly always
            body = bytes([take(body, 0, 10)[0] & ~0x0C | (0x08 if turn else 0)]) + body[1:10]
        elif kind == b"ANMF":              # a frame: 16 bytes, then chunks of its own
            body = take(body, 0, 16) + b"".join(chunk(k, b) for k, b in riff(body, 16, len(body))
                                                if k in (b"ALPH", b"VP8 ", b"VP8L"))
        drawn = drawn or kind in (b"VP8 ", b"VP8L", b"ANMF")
        out.append(chunk(kind, body))
    if not drawn:
        raise BadImage("it has no picture")
    if turn and parts[0][0] == b"VP8X":
        out.append(chunk(b"EXIF", upright(turn)))
    body = b"WEBP" + b"".join(out)
    return b"RIFF" + struct.pack("<I", len(body)) + body


# -- SVG ---------------------------------------------------------------------------------------------------------------

def svg(data):
    def doctype(name, system, public, subset):
        if subset:                         # entities: text the file only makes up when it is read
            raise BadImage("its DOCTYPE defines entities: save it as a plain SVG")
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = doctype
    try:
        parser.Parse(data, True)
        root = ET.fromstring(data)
        if root.tag != "{%s}svg" % SVG:
            raise BadImage("it isn't an SVG drawing")
        drawing(root)
        root.tail = None
        return ET.tostring(root, encoding="unicode").encode("utf-8") + b"\n"
    except (expat.ExpatError, ET.ParseError, LookupError, ValueError, RecursionError) as err:
        raise err if isinstance(err, BadImage) else BadImage("its XML can't be read") from None


def drawing(el):
    """Leaves only the drawing in this element and those under it: SVG's own elements and attributes."""
    for key in list(el.attrib):
        space, _, local = key[1:].partition("}") if key.startswith("{") else ("", "", key)
        value = el.attrib[key]
        if local == "href" and space in ("", XLINK):
            value = reference(el, value)
            if value is not None:
                el.set(key, value)
                continue
        elif space in ("", XML) and local != "content" and not local.lower().startswith(("on", "data-")):
            if "data:image" in value.lower():
                raise BadImage("it has an image inside a style")
            continue
        del el.attrib[key]                 # `content` is where draw.io keeps the file it was drawn from
    before = None
    for child in list(el):
        space, _, local = child.tag[1:].partition("}")
        if child.tag.startswith("{" + SVG) and local == "foreignObject":
            raise BadImage("it has HTML inside (foreignObject): save it with its text as SVG text")
        if child.tag.startswith("{%s}" % SVG) and local not in ("metadata", "script"):
            drawing(child)
            before = child
            continue
        if before is None:                 # what comes after the element stays
            el.text = (el.text or "") + (child.tail or "")
        else:
            before.tail = (before.tail or "") + (child.tail or "")
        el.remove(child)
    if "data:image" in (el.text or "").lower():
        raise BadImage("it has an image inside a style")


def reference(el, value):
    """An href to keep, or None: a part of this drawing, a link's address, or an image inside the file, cleaned. A
    drawing shown as an image never loads another file, so the path of one would only tell where it was made."""
    if value.strip().startswith("#"):
        return value
    if value.strip().lower().startswith("data:"):
        m = DATA_IMAGE.match(value)
        if not m:
            raise BadImage("it has a file inside that isn't a PNG, JPEG, GIF or WebP image")
        try:
            inner = clean("", base64.b64decode(re.sub(r"\s+", "", m.group(1)), validate=True))
        except binascii.Error:
            raise BadImage("an image inside it can't be read") from None
        return value[:m.start(1)] + base64.b64encode(inner).decode("ascii")
    if el.tag == "{%s}a" % SVG and re.match(r"\s*(?:https?://|mailto:)", value, re.I):
        return value
    return None


def words(name, data):
    """The text a cleaned SVG still has, one piece a line: what it shows, its names, its links. "" for other images."""
    if data[:4] in (b"\x89PNG", b"RIFF", b"GIF8") or data[:2] == b"\xff\xd8" or not name.lower().endswith(".svg"):
        return ""
    out = []
    for el in ET.fromstring(data).iter():
        out += [el.text, el.tail]
        out += [v for k, v in el.attrib.items() if k not in SHAPES and not v.strip().lower().startswith("data:")]
    return "\n".join(t.strip() for t in out if t and t.strip())
