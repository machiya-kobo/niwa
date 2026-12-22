"""An image's color profile leaves with what its colors need and nothing about the display (app/icc.py), in every format
app/images.py writes. The profiles are built here: no serial, name or date in this file is a real one."""
import base64
import os
import random
import struct
import sys
import time
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import icc  # noqa: E402
import images  # noqa: E402

SERIAL, NAME, BEHIND = b"SN-MADE-UP-0042", "Kiln Room Display", b"hidden behind a tag"
MAKER, MODEL, DATE = b"KILN", b"K-27", struct.pack(">6H", 2031, 7, 9, 11, 13, 17)
SECRETS = (SERIAL, NAME.encode(), NAME.encode("utf-16-be"), BEHIND, MAKER, MODEL, DATE, b"the maker's profile", b"cmm?", b"PLAT",
           b"crea", b"profile id 16 by", b"the reserved bytes")
D50 = struct.pack(">3I", 0xF6D6, 0x10000, 0xD32D)
fixed = lambda *n: struct.pack(">%di" % len(n), *(round(x * 65536) for x in n))


# -- profiles ----------------------------------------------------------------------------------------------------------

def xyz(*n):
    return b"XYZ \0\0\0\0" + fixed(*n)


def curv(*n):
    return b"curv" + struct.pack(">II", 0, len(n)) + struct.pack(">%dH" % len(n), *n)


def para(which, *n):
    return b"para" + struct.pack(">IHH", 0, which, 0) + fixed(*n)


def mluc(text):
    return b"mluc" + struct.pack(">III2s2sII", 0, 1, 12, b"en", b"US", 2 * len(text), 28) + text.encode("utf-16-be")


def pad(data):
    return data + b"\0" * (-len(data) % 4)


def lut8(i=3, o=3, grid=2):
    line, cube = bytes(range(256)), bytes(k * 37 % 256 for k in range(grid ** i * o))
    return b"mft1\0\0\0\0" + bytes([i, o, grid, 0]) + fixed(1, 0, 0, 0, 1, 0, 0, 0, 1) + line * i + cube + line * o


def lut16(swap=(0, 1, 2), grid=2, i=3):
    """A LUT in Lab: lightness from the channels' mean, a and b from two of them, `swap` saying which."""
    cube = []
    for k in range(grid ** i):
        at = [k // grid ** (i - 1 - c) % grid / (grid - 1) for c in range(i)]
        x, y, z = (at[c % i] for c in swap)
        cube.append(struct.pack(">3H", int(65280 * (x + y + z) / 3), int(32768 + 12000 * (x - y)), int(32768 + 12000 * (y - z))))
    return (b"mft2\0\0\0\0" + bytes([i, 3, grid, 0]) + fixed(1, 0, 0, 0, 1, 0, 0, 0, 1) + struct.pack(">HH", 2, 2)
            + struct.pack(">HH", 0, 65535) * i + b"".join(cube) + struct.pack(">HH", 0, 65535) * 3)


def lut_ab(kind=b"mAB ", gap=b""):
    """All five parts, with `gap` before each: the offsets are free, so anything can lie between them."""
    curves, wide = pad(curv(0, 30000, 65535)) + pad(para(0, 1.8)) + pad(curv()), pad(para(3, 2.4, 0.9, 0.1, 0.08, 0.04)) * 3
    cube = (b"\2\2\2" + b"\0" * 13 + b"\2\0\0\0"
            + struct.pack(">24H", *(min(65535, 65535 * (k // (4 >> c) % 2) // (1 + (k + c) % 2)) for k in range(8) for c in range(3))))
    body, at = b"", []
    other = pad(curv(0, 20000, 65535)) + pad(para(0, 1.1)) + pad(curv(300))
    for part in (curves, fixed(0.9, 0.05, 0, 0, 1, 0, 0.02, 0, 0.8, 0.01, 0, 0), wide, cube, other):
        body += pad(gap)
        at.append(32 + len(body))
        body += pad(part)
    return kind + b"\0\0\0\0" + b"\3\3\0\0" + struct.pack(">5I", *at) + body


def mpet(gap=b""):
    """A cvst whose three curves are one, a matf and a clut."""
    f = lambda *n: struct.pack(">%df" % len(n), *n)
    curf = (b"curf" + struct.pack(">IHH", 0, 3, 0) + f(0, 1) + b"parf" + struct.pack(">IHH", 0, 0, 0) + f(1, 1, 0, 0)
            + b"samf" + struct.pack(">II", 0, 4) + f(0.1, 0.3, 0.7, 1) + b"parf" + struct.pack(">IHH", 0, 1, 0) + f(1, 1, 1, 1, 0))
    parts = (b"cvst" + struct.pack(">IHH", 0, 3, 3) + struct.pack(">II", 36 + len(pad(gap)), len(curf)) * 3 + pad(gap) + curf,
             b"matf" + struct.pack(">IHH", 0, 3, 3) + f(*range(12)) + gap,
             b"clut" + struct.pack(">IHH", 0, 3, 3) + b"\2\2\2" + b"\0" * 13 + f(*range(24)) + gap)
    table, body = b"", b""
    for part in parts:
        table += struct.pack(">II", 16 + 24 + len(body), len(part))
        body += pad(part)
    return b"mpet" + struct.pack(">IHHI", 0, 3, 3, 3) + table + body


def profile(tags, version=0x04400000, space=b"RGB ", pcs=b"XYZ ", secret=True, kind=b"mntr", intent=0):
    """A profile whose header says who, when and on what, as a display's own does. Equal tags share their bytes."""
    table, body, seen = b"", b"", {}
    for name, data in tags:
        if data not in seen:
            seen[data] = 132 + 12 * len(tags) + len(body)
            body += pad(data)
        table += name + struct.pack(">II", seen[data], len(data))
    who = (b"cmm?", DATE, b"PLAT", MAKER, MODEL, b"crea", b"profile id 16 by", b"the reserved bytes".ljust(28))
    cmm, date, plat, make, model, crea, ident, rest = who if secret else (bytes(len(x)) for x in who)
    head = (cmm + struct.pack(">I", version) + kind + space + pcs + date + b"acsp" + plat + bytes(4) + make + model + bytes(8)
            + struct.pack(">I", intent) + D50 + crea + ident + rest)
    return struct.pack(">I", 132 + len(table) + len(body)) + head + struct.pack(">I", len(tags)) + table + body


MATRIX = [(b"rXYZ", xyz(0.2, 0.6, 0.1)), (b"gXYZ", xyz(0.6, 0.3, 0.02)), (b"bXYZ", xyz(0.1642, 0.1, 0.7049)),
          (b"rTRC", para(0, 1.4)), (b"gTRC", curv(0, 9000, 30000, 65535)), (b"bTRC", curv(563)), (b"wtpt", xyz(0.9642, 1, 0.8249)),
          (b"bkpt", xyz(0, 0, 0)), (b"chad", b"sf32\0\0\0\0" + fixed(1, 0, 0, 0, 1, 0, 0, 0, 1)), (b"cicp", b"cicp\0\0\0\0\x0c\x0d\0\1")]
ABOUT = [(b"desc", mluc(NAME)), (b"cprt", b"text\0\0\0\0the maker's profile\0"), (b"dscm", mluc(NAME)), (b"dmnd", mluc(NAME)),
         (b"dmdd", mluc(NAME)), (b"vued", b"text\0\0\0\0" + NAME.encode()), (b"mmod", b"mmod\0\0\0\0" + MAKER + MODEL + SERIAL), (b"vcgt", b"vcgt" + SERIAL),
         (b"vcgp", b"vcgp" + SERIAL), (b"ndin", b"ndin" + SERIAL), (b"aarg", para(0, 1) + SERIAL), (b"what", b"what" + SERIAL)]


def display(version=0x04400000):
    """A display's own profile, with text behind the data of each tag that stays."""
    return profile(ABOUT + [(name, data + BEHIND) for name, data in MATRIX], version)


def tags(p):
    """{tag: its bytes} of a well-formed profile."""
    return {p[at:at + 4]: p[a:a + n] for at in range(132, 132 + 12 * struct.unpack_from(">I", p, 128)[0], 12)
            for a, n in [struct.unpack_from(">II", p, at + 4)]}


# -- images around them ------------------------------------------------------------------------------------------------

def png_part(kind, body=b""):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(*more):
    return b"".join((b"\x89PNG\r\n\x1a\n", png_part(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)), *more,
                     png_part(b"IDAT", zlib.compress(b"\0abc")), png_part(b"IEND")))


def iccp(p, name=NAME.encode(), method=b"\0"):
    return png_part(b"iCCP", name + b"\0" + method + zlib.compress(p))


def segment(marker, body):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body


FRAME, SCAN = segment(0xC0, b"f" * 15), segment(0xDA, b"s" * 10) + b"data"


def jpeg(*more):
    return b"\xff\xd8" + b"".join(more) + FRAME + SCAN + b"\xff\xd9"


def app2(p, pieces=1, order=None, count=None):
    step = -(-len(p) // pieces)
    out = [segment(0xE2, b"ICC_PROFILE\0" + bytes([k + 1, count or pieces]) + p[k * step:(k + 1) * step]) for k in range(pieces)]
    return [out[k] for k in order or range(pieces)]


def chunk(kind, body):
    return kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2)


def webp(p, flags=0x20):
    body = b"WEBP" + chunk(b"VP8X", bytes([flags]) + b"\0" * 9) + (b"" if p is None else chunk(b"ICCP", p)) + chunk(b"VP8L", b"x")
    return b"RIFF" + struct.pack("<I", len(body)) + body


def svg(*data):
    return (b'<svg xmlns="http://www.w3.org/2000/svg">' + b"".join(b'<image href="data:image/png;base64,%s" />' % base64.b64encode(d)
                                                                  for d in data) + b"</svg>\n")


def found(data):
    """The profile in an image images.py wrote, or None."""
    if data[:4] == b"<svg":
        return found(base64.b64decode(data.split(b"base64,")[1].split(b'"')[0]))
    if data[:4] == b"RIFF":
        at = data.find(b"ICCP")
        return data[at + 8:at + 8 + struct.unpack_from("<I", data, at + 4)[0]] if at > 0 else None
    if data[:2] == b"\xff\xd8":
        out, at = {}, 0
        while (at := data.find(b"ICC_PROFILE\0", at + 1)) > 0:
            out[data[at + 12]] = data[at + 14:at - 2 + struct.unpack_from(">H", data, at - 2)[0]]
        return b"".join(out[k] for k in sorted(out)) or None
    at = data.find(b"iCCP")
    return zlib.decompress(data[data.index(b"\0", at + 4) + 2:]) if at > 0 else None


class ProfileTest(unittest.TestCase):
    """icc.clean: a new profile from a list of what stays."""

    def clean(self, p):
        new = icc.clean(p)
        self.assertIsNotNone(new)
        self.assertEqual(icc.clean(new), new)                                           # cleaned twice is cleaned once
        self.assertEqual((struct.unpack_from(">I", new)[0], len(new) % 4), (len(new), 0))
        self.assertLessEqual(len(new), len(p) + 512)
        for secret in SECRETS:
            self.assertNotIn(secret, new)
        return new

    def test_what_stays_and_what_goes(self):
        for version in (0x02400000, 0x04400000):
            p = display(version)
            for secret in SECRETS:
                self.assertTrue(secret in p, secret)
            got = tags(self.clean(p))
            self.assertEqual(set(got), {name for name, _ in MATRIX} | {b"desc", b"cprt"})
            for name, data in MATRIX:
                self.assertEqual(got[name], data)
            self.assertEqual((got[b"desc"][:4], got[b"cprt"][:4]), (b"desc", b"text") if version < 0x04000000 else (b"mluc", b"mluc"))

    def test_the_header(self):
        new = self.clean(profile(MATRIX, 0x04400000 | 0x5A5A, intent=1))
        self.assertEqual(new[4:128], bytes(4) + b"\4\x40\0\0" + b"mntrRGB XYZ " + bytes(12) + b"acsp" + bytes(24)
                         + b"\0\0\0\1" + D50 + bytes(48))
        self.assertEqual(self.clean(profile(MATRIX, intent=0x4B494C4E))[64:68], bytes(4))      # no intent: four letters

    def test_reserved_bytes_and_padding(self):
        """The bytes no program reads, between a tag's fields and between the tags."""
        grid = lut_ab().index(b"\2\2\2\0")
        for name, clean, dirty in (
                (b"rXYZ", xyz(1, 2, 3), b"XYZ KILN" + fixed(1, 2, 3)), (b"rTRC", para(0, 2), b"paraKILN\0\0K-" + fixed(2)),
                (b"rTRC", curv(1, 2, 3), b"curvKILN" + curv(1, 2, 3)[8:]), (b"cicp", b"cicp\0\0\0\0\1\2\0\1", b"cicpKILN\1\2\0\1"),
                (b"A2B0", lut8(), b"mft1KILN\3\3\2K" + lut8()[12:]), (b"A2B0", lut16(), b"mft2KILN\3\3\2K" + lut16()[12:]),
                (b"A2B0", lut_ab(), lut_ab()[:4] + b"KILN\3\3K-" + lut_ab()[12:grid + 3] + b"SN-MADE-UP-00\2K-2" + lut_ab()[grid + 20:])):
            new = self.clean(profile([(name, dirty)]))
            self.assertEqual(tags(new)[name], clean, name)
        p = bytearray(profile([(b"rTRC", curv(1, 2, 3))]))
        p[-2:] = b"K-"                                                                  # what fills the last tag up
        self.assertEqual(self.clean(bytes(p) + SERIAL), self.clean(profile([(b"rTRC", curv(1, 2, 3))])))

    def test_tables(self):
        for name, plain, dirty in ((b"A2B0", lut8(), lut8() + BEHIND), (b"A2B1", lut16(), lut16() + BEHIND),
                                   (b"B2A0", lut8(4, 3, 3), lut8(4, 3, 3) + BEHIND), (b"gamt", lut8(3, 1), lut8(3, 1) + BEHIND),
                                   (b"A2B2", lut_ab(), lut_ab(gap=BEHIND) + BEHIND), (b"D2B0", mpet(), mpet(BEHIND) + BEHIND),
                                   (b"B2A1", lut_ab(b"mBA "), lut_ab(b"mBA ", BEHIND)), (b"B2D3", mpet(), mpet(BEHIND))):
            new = tags(self.clean(profile(ABOUT + [(name, dirty)], pcs=b"Lab ")))[name]
            self.assertEqual(new, tags(self.clean(profile([(name, plain)], pcs=b"Lab ")))[name], name)
            self.assertEqual(new, plain, name)                                          # built as clean() lays them out

    def test_shared_tags_stay_shared(self):
        big = lut16(grid=17)
        p = profile([(b"A2B0", big), (b"A2B1", big), (b"A2B2", big)] + [(c, curv(*range(1000))) for c in (b"rTRC", b"gTRC", b"bTRC")])
        self.assertLess(len(self.clean(p)), len(big) + 3000)

    def test_a_profile_that_cant_be_followed_is_none(self):
        good, first = profile(MATRIX, secret=False), 132 + 12 * len(MATRIX)
        self.assertIsNotNone(icc.clean(good))
        change = lambda at, new: good[:at] + new + good[at + len(new):]
        number = lambda n: struct.pack(">I", n)
        for name, p in {
                "empty": b"", "short": good[:131], "cut": good[:-1], "size": change(0, number(len(good) + 4)), "acsp": change(36, b"ACSP"),
                "class": change(12, b"link"), "space": change(16, b"SPAC"), "pcs": change(20, b"PCS?"), "version": change(8, b"\5"),
                "white": change(68, SERIAL[:12]), "many": change(128, number(1000000)), "huge": change(128, number(0xFFFFFFFF)),
                "far": change(136, number(len(good))), "over": change(136, number(0xFFFFFFFC)), "long": change(140, number(0xFFFFFFFF)),
                "header": change(136, number(0)), "type": change(first, b"text"), "small": change(140, number(19)),
                "grid": profile([(b"A2B0", lut16()[:10] + b"\xff" + lut16()[11:])]), "none": profile([(b"A2B0", lut16()[:8] + b"\0" + lut16()[9:])]),
                "count": profile([(b"rTRC", b"curv" + struct.pack(">II", 0, 0xFFFFFFFF))]), "which": profile([(b"rTRC", para(5, 1))]),
                "offset": profile([(b"A2B0", lut_ab()[:12] + number(0xFFFFFFF0) + lut_ab()[16:])]),
                "big": profile([(b"rTRC", curv(*[7] * 65535) + bytes(4 << 20))])}.items():
            self.assertIsNone(icc.clean(p), name)

    def test_a_broken_tag_the_colors_can_do_without_goes_alone(self):
        new = self.clean(profile(MATRIX[:7] + [(b"bkpt", b"text" + SERIAL), (b"D2B0", b"mpet" + SERIAL), (b"gamt", b"?" * 9)]))
        self.assertEqual(new, self.clean(profile(MATRIX[:7])))

    def test_tags_that_overlap_dont_multiply(self):
        """Tags, or thousands of parts in one, over the same bytes, each a little further on: refused before it is much work."""
        row = bytearray(curv(*[0x6375] * 60000))                                        # every tag could start inside another
        for k in range(0, 4000, 16):
            row[12 + k:24 + k] = b"curv" + struct.pack(">II", 0, 50000)
        names = [b"rTRC", b"gTRC", b"bTRC", b"kTRC"]
        table = b"".join(n + struct.pack(">II", 180 + 12 + 16 * k, 100012) for k, n in enumerate(names))
        head = profile([], secret=False)[4:128]
        p = struct.pack(">I", 180 + len(row)) + head + struct.pack(">I", 4) + table + bytes(180 - 132 - 48) + bytes(row)
        self.assertIsNone(icc.clean(p))
        spans = b"".join(struct.pack(">II", 16 + 8 * 60000 + 4 * k, 400000) for k in range(60000))
        many = b"mpet" + struct.pack(">IHHI", 0, 1, 1, 60000) + spans + (b"matf" + struct.pack(">IHH", 0, 100, 100)) * 60000
        began = time.time()
        self.clean(profile(MATRIX + [(b"D2B0", many)]))
        self.assertLess(time.time() - began, 2)

    def test_damaged_and_hostile_profiles_never_raise(self):
        luts = [(b"A2B0", lut16()), (b"A2B1", lut_ab()), (b"B2A0", lut_ab(b"mBA ")), (b"D2B0", mpet()), (b"gamt", lut8(3, 1))]
        rnd, whole, slowest, kept = random.Random(26), profile(ABOUT[:2] + MATRIX + luts, secret=False), 0, 0
        for cut in range(0, len(whole), 7):
            self.assertIsNone(icc.clean(whole[:cut]))
            icc.clean(struct.pack(">I", cut) + whole[4:cut])                            # one that says it's that long
        for n in range(6000):
            p = bytearray(whole)
            for _ in range(rnd.randint(1, 6)):
                at = rnd.randrange(128, len(p) - 4) if n % 2 else rnd.randrange(128, 132 + 12 * 17)
                p[at:at + 4] = rnd.choice((rnd.randbytes(4), b"\xff\xff\xff\xff", bytes(4), struct.pack(">I", rnd.randrange(len(p))),
                                           rnd.choice((b"curv", b"para", b"mft1", b"mft2", b"mAB ", b"mpet", b"cvst", b"clut"))))
            began = time.time()
            new = icc.clean(bytes(p))
            slowest = max(slowest, time.time() - began)
            if new is not None:
                kept += 1
                self.assertLessEqual(len(new), len(p) + 512)
                self.assertEqual(icc.clean(new), new)
        for n in range(2000):
            self.assertIsNone(icc.clean(rnd.randbytes(rnd.randrange(600))))
        self.assertLess(slowest, 1)
        self.assertGreater(kept, 500)


class ImageProfileTest(unittest.TestCase):
    """The same, through images.clean, for every format that carries a profile."""

    def clean(self, data, name="x"):
        new = images.clean(name, data)
        self.assertEqual(images.clean(name, new), new)
        return new

    def test_a_display_leaves_with_no_image(self):
        for version in (0x02400000, 0x04400000):
            p = display(version)
            for name, data in {
                    "png": png(iccp(p)), "jpeg": jpeg(*app2(p)), "three": jpeg(*app2(p, 3)), "mixed": jpeg(*app2(p, 3, (2, 0, 1))),
                    "webp": webp(p), "x.svg": svg(png(iccp(p)))}.items():
                new = self.clean(data, name)
                inside = found(new)
                self.assertEqual(inside, icc.clean(p), name)
                for secret in SECRETS:
                    self.assertNotIn(secret, new, name)
                    self.assertNotIn(secret, inside, name)

    def test_a_long_profile_is_split_again(self):
        p = profile(ABOUT + MATRIX + [(b"A2B0", lut16(grid=31))])
        new = self.clean(jpeg(*app2(p, 5, (4, 1, 0, 3, 2))))
        self.assertEqual((found(new), new.count(b"ICC_PROFILE\0")), (icc.clean(p), 3))

    def test_one_that_cant_be_followed_goes_and_the_picture_stays(self):
        p, bad = display(), display()[:200]
        plain = profile(MATRIX)
        for data in (png(iccp(bad)), png(iccp(b"")), png(iccp(p, b"n" * 80)), png(iccp(p, b"")), png(iccp(p, method=b"\1")), png(png_part(b"iCCP", b"x")),
                     png(png_part(b"iCCP", b"x\0\0" + SERIAL)), png(png_part(b"iCCP", b"x\0\0" + zlib.compress(p)[:60]))):
            self.assertEqual(self.clean(data), png())
        for more in (app2(bad), app2(p, 3, (0, 1)), app2(p, 3, (0, 1, 1)), app2(p, 2, count=3), app2(p) + app2(p), app2(p, count=2),
                     [segment(0xE2, b"ICC_PROFILE\0\1")]):
            self.assertEqual(self.clean(jpeg(*more)), jpeg())
        self.assertEqual(self.clean(webp(bad, 0x30)), webp(None, 0x10))                 # and its flag says so
        self.assertEqual(self.clean(webp(p, 0x10)), webp(None, 0x10))                   # one its flags don't name isn't used
        self.assertEqual(self.clean(png(iccp(plain), iccp(p), iccp(bad))), self.clean(png(iccp(plain))))    # the first counts
        late = b"\xff\xd8" + FRAME + SCAN + app2(p)[0] + SCAN + b"\xff\xd9"             # after the picture began: too late
        self.assertEqual(self.clean(late), b"\xff\xd8" + FRAME + SCAN + SCAN + b"\xff\xd9")

    def test_one_that_unpacks_without_end_is_cheap(self):
        """A few KB of a PNG's packed profile can be gigabytes: it is never unpacked past the limit."""
        import tracemalloc
        pack = zlib.compressobj(9)
        bomb = b"".join([pack.compress(b"\xff\xff\xff\xfc" + bytes(1 << 20))] + [pack.compress(bytes(1 << 20)) for _ in range(200)] + [pack.flush()])
        began = time.time()
        tracemalloc.start()
        try:
            self.assertEqual(self.clean(png(png_part(b"iCCP", b"x\0\0" + bomb))), png())
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 20 << 20)
        self.assertLess(time.time() - began, 2)

    def test_the_memory_the_biggest_profile_takes(self):
        import tracemalloc
        p = profile(MATRIX + [(b"A2B0", lut16(grid=86))])
        self.assertGreater(len(p), icc.MAX * 9 // 10)
        for data in (png(iccp(p)), jpeg(*app2(p, 65)), webp(p)):
            tracemalloc.start()
            try:
                self.assertEqual(found(images.clean("x", data)), icc.clean(p))
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertLess(peak, 24 << 20)

    def test_an_svg_full_of_big_profiles_is_refused(self):
        """2 MB of SVG can hold hundreds of images whose profile unpacks to a megabyte or more."""
        flat = profile([(b"A2B0", b"mft2\0\0\0\0\3\3\x3a\0" + bytes(36) + struct.pack(">HH", 2, 2) + bytes(24 + 6 * 0x3a ** 3))], secret=False)
        one = png(iccp(flat))
        self.assertLess(len(one), 4000)
        self.assertEqual(found(self.clean(svg(*[one] * 20), "x.svg")), icc.clean(flat))
        data = svg(*[one] * 350)
        self.assertLess(len(data), images.MAX_SVG)
        began = time.time()
        with self.assertRaisesRegex(images.BadImage, "too many parts"):
            images.clean("x.svg", data)
        self.assertLess(time.time() - began, 2)
        many = svg(*[png(iccp(display()))] * 500)                                       # real ones, by the hundred
        self.assertEqual(self.clean(many, "x.svg").count(b"<image"), 500)


if __name__ == "__main__":
    unittest.main()
