"""Niwa's tests: the garden served standalone, the owner gate, and the write path (form post -> frontmatter edit ->
garden event -> batch commit by `garden` -> push) against a real bare remote. The clone runs the way it does in the
Machiya stack: an existing full clone that adopts a reference mirror's objects (borrow) with a sparse checkout, so
every write test also proves commit, rebase and push over borrowed objects and a cone checkout.

Run in the image (the host lacks markdown/pyyaml):
  docker build -t niwa-test app && docker run --rm --user 1000:1000 -v "$PWD":/n -w /n --entrypoint python3 niwa-test -m unittest discover -s tests
"""
import base64
import http.server
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
NOTES = {
    "Garden.md": "---\ntitle: Garden\npublish: true\n---\nWelcome to the garden.\n",
    "MOC/Crafts.md": "---\ntags: [type/moc]\npublish: true\noffline: true\n---\nA map: [[Lantern]] and [[Paper lanterns]].\n",
    "Archive/Old map.md": "---\npublish: true\noffline: true\n---\nAn archived map.\n",
    "Projects/Lantern.md": "---\ntitle: Lantern\ndate: 2026-09-01\ntags: [type/project, topic/retro]\nproject: lantern\n"
                           "board: wip\nsummary: A tiny example project\n---\n# Lantern\n\nSee https://example.com/a for more.\n",
    "Notes/Paper lanterns.md": "---\ntitle: Paper lanterns\ntags: [topic/retro]\n---\nBamboo frames.\n",
}


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


src = os.path.join(TMP, "src")
for rel, text in NOTES.items():
    p = os.path.join(src, "personal", rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
os.makedirs(os.path.join(src, ".board", "events"))
with open(os.path.join(src, ".board", "events", "2026-09.jsonl"), "w") as f:     # pre-split history
    f.write(json.dumps({"ts": "2026-09-20T10:00:00Z", "card": "x", "type": "suggest", "actor": "a", "agent": "agent-a",
                        "path": "Notes/Paper lanterns.md", "body": "nice"}) + "\n")
    f.write(json.dumps({"ts": "2026-09-20T10:00:00Z", "card": "x", "type": "move", "actor": "a"}) + "\n")


def png_part(kind, body=b""):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(grey=0, *more):
    """A whole one-pixel PNG, with any more parts before its picture."""
    return b"".join((b"\x89PNG\r\n\x1a\n", png_part(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)), *more,
                     png_part(b"IDAT", zlib.compress(bytes([0, grey]))), png_part(b"IEND")))


for rel in ("Archive/old.png", "Notes/lantern.png"):                                # attachments
    with open(os.path.join(src, "personal", rel), "wb") as f:
        f.write(png())
os.makedirs(os.path.join(src, "scripts"))                                        # outside the sparse cone
with open(os.path.join(src, "scripts", "tool.sh"), "w") as f:
    f.write("echo hi\n")
git(src, "init", "-q", "-b", "main")
git(src, "add", "-A")
git(src, "commit", "-q", "-m", "init")
REMOTE = os.path.join(TMP, "remote.git")
git(TMP, "clone", "-q", "--bare", src, REMOTE)
MIRROR = os.path.join(TMP, "mirror")                 # the stack's vault copy (vault-mirror), read-only for Niwa
git(TMP, "clone", "-q", REMOTE, MIRROR)
CLONE = os.path.join(TMP, "clone")
git(TMP, "clone", "-q", "file://" + REMOTE, CLONE)   # Niwa's own full clone from before the stack shared a copy

os.environ.pop("MACHIYA_ROOMS", None)
os.environ.update(NIWA_REPO_URL="file://" + REMOTE, NIWA_REPO_DIR=CLONE, NIWA_REPO_REFERENCE=MIRROR, NIWA_REPO_SUBDIR="personal",
                  NIWA_REPO_SPARSE="personal, .garden,.board/",
                  NIWA_DB=os.path.join(TMP, "data", "niwa.sqlite3"), NIWA_USERS="owner@test", NIWA_ARCHIVE="none",
                  NIWA_PORT="0", NIWA_KONBINI_URL="", NIWA_HOST="niwa.test", NIWA_BIND="127.0.0.1")
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import niwa        # noqa: E402

SERVER = niwa.ThreadingHTTPServer(("127.0.0.1", 0), niwa.make_handler("tailnet"))
threading.Thread(target=SERVER.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % SERVER.server_address[1]
HOST = "127.0.0.1:%d" % SERVER.server_address[1]


def req(path, data=None, user="owner@test", origin=True, json_body=None, agent=None):
    headers = {"User-Agent": "Mozilla/5.0 Firefox/130"}
    if user:
        headers["Tailscale-User-Login"] = user
    if origin:
        headers["Origin"] = "http://" + HOST
    if agent:
        headers["X-Agent"] = agent
    body = None
    if json_body is not None:
        body, headers["Content-Type"] = json.dumps(json_body).encode(), "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    r = urllib.request.Request(BASE + path, data=body, headers=headers)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(r, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def raw(method, path, headers=(), body=b""):
    """A request with exactly these headers (urllib fixes Host and Content-Length): (status, headers, body)."""
    import socket
    head = "".join("%s: %s\r\n" % kv for kv in headers)
    with socket.create_connection(("127.0.0.1", SERVER.server_address[1]), timeout=10) as c:
        c.sendall(("%s %s HTTP/1.0\r\n%s\r\n" % (method, path, head)).encode() + body)
        data = b""
        while True:
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
    top, _, rest = data.partition(b"\r\n\r\n")
    lines = top.decode("latin-1").split("\r\n")
    return int(lines[0].split()[1]), dict(l.split(": ", 1) for l in lines[1:] if ": " in l), rest.decode("utf-8", "replace")


def write_note(rel, text):
    """A note added to the clone for one test (the caller removes it)."""
    path = os.path.join(niwa.garden.root, rel)
    with open(path, "w") as f:
        f.write(text)
    niwa.garden.revision += "x"
    return path


def published_anyway(slug):
    """The note, published with the owner's acknowledgement of what the scan finds in it now."""
    note = niwa.garden.get(slug)
    niwa.state.ack(note.rel, niwa.garden.hold_digest(note), "owner@test")
    niwa.garden.revision += "x"
    return niwa.garden.get(slug)


def remote_file(rel):
    return subprocess.run(["git", "--git-dir", REMOTE, "show", "HEAD:" + rel], capture_output=True, text=True).stdout


class ReadTest(unittest.TestCase):
    def test_pages_standalone(self):
        for p in ("/", "/n/MOC/Crafts", "/tags", "/t/topic/retro", "/stream", "/queue", "/api/status",
                  "/manifest.webmanifest", "/sw.js", "/offline", "/static/niwa.css", "/static/icons/niwa.svg",
                  "/settings", "/static/machiya.css", "/static/machiya.js"):
            self.assertEqual(req(p)[0], 200, p)
        self.assertEqual(req("/n/Notes/Paper%20lanterns")[0], 200)    # unpublished notes are readable by the owner

    def test_owner_gate(self):
        self.assertEqual(req("/", user=None)[0], 403)
        self.assertEqual(req("/", user="guest@test")[0], 403)
        self.assertEqual(req("/api/status", user=None)[0], 200)

    def test_changelog_endpoint(self):
        """GET/HEAD /api/changelog is open like /api/status: the file as text/markdown, an ETag and 304, 404 without it."""
        def get(headers=None, method="GET"):
            r = urllib.request.Request(BASE + "/api/changelog", headers=headers or {}, method=method)
            try:
                with urllib.request.urlopen(r, timeout=20) as resp:
                    return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as e:
                return e.code, dict(e.headers), e.read()
        status, headers, body = get()                                          # no Tailscale login: still open
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/markdown; charset=utf-8")
        with open(niwa.CHANGELOG_FILE, "rb") as f:
            self.assertEqual(body, f.read())
        self.assertIn("## ", body.decode())
        status, _, body = get({"If-None-Match": headers["ETag"]})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(get({"If-None-Match": '"nope"'})[0], 200)
        status, headers2, body = get(method="HEAD")
        self.assertEqual((status, body, headers2["ETag"]), (200, b"", headers["ETag"]))
        saved = niwa.CHANGELOG_FILE
        niwa.CHANGELOG_FILE = os.path.join(HERE, "no-such-changelog.md")
        try:
            self.assertEqual(get()[0], 404)
        finally:
            niwa.CHANGELOG_FILE = saved

    def test_borrowed_objects_and_sparse_checkout(self):
        with open(os.path.join(CLONE, ".git", "objects", "info", "alternates")) as f:
            self.assertIn(os.path.join(MIRROR, ".git", "objects"), f.read())
        counts = dict(l.split(": ") for l in git(CLONE, "count-objects", "-v").splitlines())
        self.assertEqual(counts["in-pack"], "0")        # the history is on disk once, in the mirror
        self.assertTrue(os.path.exists(os.path.join(CLONE, "personal", "Garden.md")))
        self.assertTrue(os.path.exists(os.path.join(CLONE, ".board", "events", "2026-09.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(CLONE, "scripts")))
        self.assertEqual(sorted(git(CLONE, "sparse-checkout", "list").split()), [".board", ".garden", "personal"])
        self.assertTrue(niwa.borrow_reference())         # idempotent: a restart finds it already in place

    def test_sister_links_only_when_set(self):
        _, body = req("/n/MOC/Crafts")
        self.assertNotIn('data-room="konbini"', body)    # no MACHIYA_ROOMS, no Konbini or Kura URL: no sister rooms
        self.assertNotIn("View in Kura", body)
        self.assertIn('<b class="here">Garden</b>', req("/")[1])   # Title Case nav, like the tab bar
        niwa.shell.BOARD_URL, niwa.shell.KURA_URL = "https://konbini.test", "https://kura.test"
        try:                                            # standing alone, the switcher falls back to Niwa's own settings
            _, body = req("/n/MOC/Crafts")
            self.assertIn('<a href="https://konbini.test/" data-room="konbini">', body)
            self.assertIn('<a href="https://kura.test/" data-room="kura">', body)
            self.assertIn('<a class="chip link is-note" href="https://kura.test/n/MOC/Crafts">View in Kura</a>', body)
        finally:
            niwa.shell.BOARD_URL = niwa.shell.KURA_URL = ""
        os.environ["MACHIYA_ROOMS"] = "shiori=https://shiori.test,kura=https://kura.stack"
        try:                                            # in the stack, MACHIYA_ROOMS wins
            _, body = req("/")
            self.assertIn('<a href="https://shiori.test/" data-room="shiori">', body)
            self.assertIn('<a href="https://kura.stack/" data-room="kura">', body)
        finally:
            del os.environ["MACHIYA_ROOMS"]

    def test_chip_colours_pills_and_tinted_rows_stay_readable_in_every_theme(self):
        """machiya's style guide, rule 4: every text at its minimum on what it is drawn on, in all ten themes, dark and
        light. The shared components are tested in vaultkit; this is Niwa's use of them: each colour a chip (outlined, on no
        fill since vaultkit 0.26.2), link chip or pill is drawn in, on the page and on a Konbini row's tint (the Stream: .card.tinted.is-card), the outlined pill
        and the current one (the page colour on the room's colour)."""
        from vaultkit import palettes
        failures = []
        for key, _ in palettes.CHOICES:
            for mode in ("dark", "light"):
                v = palettes.tokens(key, mode)
                tint = palettes.mix(v["magenta-panel"], v[palettes.tint_base(mode)], v["tint-mix"])
                for t in ("green", "teal", "yellow", "blue", "orange", "red", "magenta", "fg2", "muted", "comment"):
                    if palettes.contrast(v[t], v["bg"]) < palettes.minimum(mode, t):
                        failures.append("%s %s: --%s on the page" % (key, mode, t))
                    panel = v.get(t + "-panel", v["menu-muted"] if t in ("muted", "comment") else v["menu-fg"])
                    if palettes.contrast(panel, tint) < palettes.minimum(mode, t):
                        failures.append("%s %s: --%s on a Konbini row's tint" % (key, mode, t))
                for t in ("green", "teal", "yellow", "blue", "orange", "red", "magenta", "muted", "comment", "fg2"):     # a note's card (vaultkit 0.27)
                    panel = v.get(t + "-panel", v["menu-muted"] if t in ("muted", "comment") else v["menu-fg"])
                    if palettes.contrast(panel, v["card"]) < palettes.minimum(mode, t):
                        failures.append("%s %s: --%s on a card" % (key, mode, t))
                for t in ("orange", "red"):                                             # a finding marked on a card (.unready)
                    marked = palettes.mix(v[t + "-panel"], v["card"], 10)
                    if palettes.contrast(v["menu-fg"], marked) < 4.5:
                        failures.append("%s %s: a finding's text on its --%s mark" % (key, mode, t))
                hover = v["green-hover"]                                                # the hovered pill (vaultkit 0.27.4)
                if palettes.contrast(hover, palettes.mix(hover, v["hl"], palettes.HOVER_MIX)) < 4.5:
                    failures.append("%s %s: a hovered pill's --green-hover on its %d%% fill over --hl" % (key, mode, palettes.HOVER_MIX))
                if palettes.contrast(v["menu-fg"], v["card"]) < 4.5 or palettes.contrast(v["fg2"], v["card"]) < 4.5:
                    failures.append("%s %s: a card's snippet or text" % (key, mode))
                if palettes.contrast(v["bg"], v["green"]) < 4.5:
                    failures.append("%s %s: the current pill's --bg on --green" % (key, mode))
        self.assertEqual(failures, [])

    def test_icons_and_manifest(self):
        body = req("/")[1]
        for icon in ("/static/icons/niwa-small.svg", "/static/icons/niwa-apple-180.png"):
            self.assertIn('href="%s"' % icon, body)
            self.assertEqual(req(icon)[0], 200, icon)
        for old in ("garden.svg", "garden-192.png", "garden-512.png", "garden-apple-180.png", "garden-maskable-512.png"):
            st, headers, _ = call("GET", "/static/icons/" + old, {"Tailscale-User-Login": "owner@test"})
            self.assertEqual((st, headers["Location"]), (301, "/static/icons/niwa" + old[6:]), old)
        self.assertEqual(req("/static/icons/garden-nope.png")[0], 404)
        m = json.loads(req("/manifest.webmanifest")[1])
        self.assertEqual((m["lang"], m["categories"]), ("en", ["productivity", "education"]))
        self.assertEqual([s["url"] for s in m["shortcuts"]], ["/search", "/tags", "/random"])
        self.assertTrue(all(s["icons"] for s in m["shortcuts"]))
        for i in m["icons"] + [ic for s in m["shortcuts"] for ic in s["icons"]]:
            self.assertTrue(i["src"].startswith("/static/icons/niwa"), i)
            self.assertEqual(req(i["src"])[0], 200, i["src"])
        _, sw = req("/sw.js")
        self.assertIn("/static/icons/niwa.svg", sw)
        self.assertNotIn("garden-", sw)

    def test_the_favicon_is_the_sprout_at_every_size(self):
        import struct
        icons = os.path.join(niwa.shell.ICON_DIR)
        with open(os.path.join(icons, "niwa.ico"), "rb") as f:
            ico = f.read()
        count = struct.unpack_from("<HHH", ico)[2]
        self.assertEqual(sorted(ico[6 + 16 * i] or 256 for i in range(count)), [16, 32, 48])    # the small variant's sizes
        small = open(os.path.join(icons, "niwa-small.svg")).read()
        for leaf in ("#9ece6a", "#73daca"):                  # the sprout's two leaves, as icons/niwa.svg draws them
            self.assertIn(leaf, small)
            self.assertIn(leaf, open(os.path.join(icons, "niwa.svg")).read())
        body = req("/")[1]
        self.assertIn('<link rel="icon" href="/static/icons/niwa-small.svg" type="image/svg+xml">', body)     # the tab: the small variant
        self.assertIn('<link rel="alternate icon" href="/static/icons/niwa.ico" sizes="16x16 32x32 48x48">', body)
        for path in ("/favicon.ico", "/static/icons/niwa.ico", "/static/icons/niwa-small.svg", "/static/icons/niwa.svg"):
            st, headers, _ = call("GET", path, {"Tailscale-User-Login": "owner@test"})
            self.assertEqual(st, 200, path)
        self.assertEqual(call("GET", "/favicon.ico", {"Tailscale-User-Login": "owner@test"})[1]["Content-Type"], "image/x-icon")

    def test_the_landing_filter_is_a_row_of_pills(self):
        _, body = req("/visit")
        nav = body[body.index('<nav class="pills"'):]
        nav = nav[:nav.index("</nav>")]
        self.assertEqual(re.findall(r'<a class="pill" href="[^"]*"( aria-current="page")?>', nav)[0], ' aria-current="page"')   # All
        self.assertEqual(nav.count("aria-current"), 1)
        self.assertRegex(nav, r'>All <span class="count">\d+</span>')
        self.assertIn('<a class="pill" href="/visit?type=map">', nav)             # the pills stay on /visit
        _, typed = req("/visit?type=map")
        cur = re.findall(r'<a class="pill" href="[^"]*" aria-current="page">([^<]*)<', typed)
        self.assertEqual(cur, ["Maps "])
        self.assertNotIn("typechips", body)

    def test_a_light_device_gets_a_light_splash(self):
        self.assertEqual(json.loads(req("/manifest.webmanifest")[1])["background_color"], "#1a1b26")
        st, headers, body = call("GET", "/manifest.webmanifest", {"Tailscale-User-Login": "owner@test",
                                                                  "Sec-CH-Prefers-Color-Scheme": "light"})
        m = json.loads(body)
        self.assertEqual((m["background_color"], m["theme_color"]), ("#e1e2e7", "#e1e2e7"))     # the bar is --bg (vaultkit 0.32.3)
        dark = m["user_preferences"]["color_scheme_dark"]
        self.assertEqual((dark["background_color"], dark["theme_color"]), ("#1a1b26", "#1a1b26"))
        self.assertIn("Sec-CH-Prefers-Color-Scheme", headers["Vary"])
        st, headers, _ = call("GET", "/", {"Tailscale-User-Login": "owner@test"})
        self.assertEqual(headers["Accept-CH"], "Sec-CH-Prefers-Color-Scheme")
        st, _, body = call("GET", "/manifest.webmanifest", {"Tailscale-User-Login": "owner@test",
                                                            "Cookie": "palette=gruvbox; theme=night"})
        self.assertEqual(json.loads(body)["background_color"], "#282828")      # the chosen theme's colours
        st, _, body = call("GET", "/", {"Tailscale-User-Login": "owner@test", "Cookie": "palette=gruvbox; theme=night"})
        self.assertIn('class="theme-night palette-gruvbox', body)
        self.assertIn('<meta name="theme-color" content="#282828">', body)       # the status bar is the page's bg
        # the installed app draws under a see-through status bar, a dark one on Day (vaultkit 0.33)
        self.assertIn('<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">', body)
        st, _, body = call("GET", "/", {"Tailscale-User-Login": "owner@test", "Cookie": "theme=day"})
        self.assertIn('<meta name="apple-mobile-web-app-status-bar-style" content="default">', body)

    def test_link_preview_names_the_stage_as_the_badges_do(self):
        p = json.loads(req("/n/Projects/Lantern?preview=1")[1])
        from vaultkit.notes import STAGES
        name = dict((k, n) for k, n, _ in STAGES)[p["stage"]]
        self.assertEqual(p["stage_name"], name)
        self.assertTrue(name[0].isupper())
        self.assertIn('<span class="chip stage stage-%s">%s</span>' % (p["stage"], name), req("/n/Projects/Lantern")[1])

    def test_feed_carries_published_notes_only(self):
        import xml.etree.ElementTree as ET
        path = write_note("Notes/Fish & <chips>.md", '---\ntitle: Fish & <chips> "x"\npublish: true\n'
                          'summary: "<script>alert(1)</script> & more"\n---\nBody <b>text</b> never in the feed.\n')
        try:
            st, headers, body = call("GET", "/feed.xml", {"Tailscale-User-Login": "owner@test"})
            self.assertEqual(st, 200)
            self.assertTrue(headers["Content-Type"].startswith("application/rss+xml"))
            channel = ET.fromstring(body).find("channel")                  # well-formed: everything escaped
            items = {i.findtext("title"): i for i in channel.findall("item")}
            self.assertLessEqual({"Crafts", 'Fish & <chips> "x"'}, set(items))
            published = {n.title for n in niwa.garden.notes.values() if n.published}
            self.assertLessEqual(set(items), published - {"Garden", "Old map"})  # no intro, Archive/ or unpublished
            self.assertNotIn("Paper lanterns", items)
            fish = items['Fish & <chips> "x"']
            self.assertEqual(fish.findtext("description"), "<script>alert(1)</script> & more")
            self.assertNotIn("<script>", body)
            self.assertNotIn("never in the feed", body)
            self.assertTrue(fish.findtext("link").endswith("/n/Notes/Fish%20%26%20%3Cchips%3E"))
            self.assertTrue(items["Crafts"].findtext("pubDate").endswith("GMT"))
            self.assertEqual(req("/feed.xml", user=None)[0], 403)           # the garden's gate
            page = req("/")[1]
            self.assertIn('<link rel="alternate" type="application/rss+xml" title="Niwa" href="/feed.xml">', page)
            self.assertIn('<a href="/feed.xml">RSS</a>', page)
        finally:
            os.remove(path)
            niwa.garden.revision += "x"
        import feed
        dates = [d for _, d in feed.notes(niwa.garden)]
        self.assertEqual(dates, sorted(dates, reverse=True))                 # newest-tended first
        self.assertLessEqual(feed.LIMIT, 50)

    def test_settings_and_theme(self):
        _, body = req("/settings")
        for want in ('data-set="palette"', 'data-set="linkPreviews"', 'data-set="theme"', 'data-set="textSize"',
                     'data-device-size', 'data-clear-offline', 'Hover a note link to see its stage and summary.',
                     '<meta name="machiya-app-prefs"', 'niwa.link_previews'):
            self.assertIn(want, body)
        heads = re.findall(r'<h2 id="[^"]*">([^<]*)</h2>', body)
        self.assertEqual(heads, ["Appearance", "Garden", "About"])                 # the house order (docs/ui.md)
        garden = body.split('<h2 id="garden">', 1)[1].split("<h2", 1)[0]
        self.assertIn("data-clear-offline", garden)                                 # Offline Copies: Garden, no This Device
        self.assertIn("on this device only", garden)
        self.assertNotIn(">Display<", body)                                         # the old Appearance section is gone
        self.assertIn('class="iconbtn gear" href="/settings"', req("/")[1])
        status, _ = req("/theme?set=auto")
        self.assertEqual(status, 302)

    def test_titles_404_and_offline_are_the_shared_pages(self):
        for page, want in (("/", "Niwa"), ("/n/Projects/Lantern", "Lantern - Niwa"), ("/tags", "Tags - Niwa"),
                           ("/stream", "Stream - Niwa"), ("/queue", "Queue - Niwa"), ("/settings", "Settings - Niwa"),
                           ("/search", "Search - Niwa"), ("/t/topic/retro", "topic/retro - Niwa"),
                           ("/offline", "Offline - Niwa"), ("/nope", "Not Found - Niwa"), ("/n/Nope", "Not Found - Niwa")):
            self.assertIn("<title>%s</title>" % want, req(page)[1], page)
        status, body = req("/n/Nope")
        self.assertEqual(status, 404)
        self.assertIn("There&#x27;s nothing at /n/Nope.", body)
        self.assertIn('<a class="button primary" href="/">Go to Niwa</a>', body)
        for want in ('<nav class="nav">', 'class="tabbar"', 'action="/search"', 'class="status'):
            self.assertIn(want, body)                                        # never a dead end
        status, body = req("/offline")
        self.assertIn("<h2>Offline</h2>", body)
        for gone in ("Tailscale", 'class="status', 'action="/search"'):
            self.assertNotIn(gone, body)
        # 0.26.3: the installed app opens on the desk, which is never kept, so offline it says where the garden is
        self.assertIn('Try Again</a><a class="button" href="/visit">Open the Garden</a>', body)

    def test_search_is_the_header_pill_and_the_nav_and_phone_tabs_have_no_search(self):
        for page in ("/", "/stream", "/search", "/search?q=lantern", "/nope"):
            body = req(page)[1]
            tabbar = body[body.index('<nav class="tabbar"'):]
            tabbar = tabbar[:tabbar.index("</nav>")]
            self.assertEqual(re.findall(r'<a href="([^"]*)"', tabbar)[:3], ["/", "/stream", "/tags"], page)   # the desk links the Queue
            nav = body[body.index('<nav class="nav">'):body.index('<nav class="tabbar"')]
            nav = nav[:nav.index("</nav>")]
            self.assertEqual(re.findall(r'<(?:a href="[^"]*"|b class="here")>([^<]*)<', nav),    # the current page is a <b>
                             ["Garden", "Stream", "Tags"], page)
            self.assertEqual(body.count('<form class="search searchbar"'), 1, page)               # one pill, in the header
            self.assertIn('action="/search"', body)
            self.assertNotIn('<main class="garden search"><form', body, page)
        _, body = req("/search?q=lantern")
        self.assertIn('<form class="search searchbar" role="search" action="/search"><div class="field"><input type="search" '
                      'name="q" value="lantern"', body)                                    # the pill carries the query
        main = body[body.index("<main"):]
        self.assertNotIn("<form", main)                                                    # /search has no field of its own
        self.assertIn('class="title"', main)                                               # the results are in <main>, for the live swap
        self.assertNotIn("search searchbar", req("/offline")[1])                                 # nothing to search offline

    def test_empty_states(self):
        self.assertIn('<div class="empty"><h2>No Published Notes</h2>', req("/t/topic/nothing")[1])
        self.assertIn('<div class="empty"><h2>No Published Logs</h2>', req("/visit?type=log")[1])

    def test_room_search(self):
        self.assertIn('placeholder="Search the Garden"', req("/")[1])          # in the header on every page
        _, body = req("/search?q=MAP+lantern")                                  # every word, any case, [[links]] as words
        self.assertIn('href="/n/MOC/Crafts"', body)
        self.assertIn("<mark>map</mark>", body)
        _, body = req("/search?q=bamboo")                                       # unpublished notes are never found
        self.assertIn("<h2>No Matches</h2>", body)
        self.assertNotIn("Paper lanterns", body)
        self.assertNotIn("Search everything in Shiori", body)                  # no Shiori address: no handoff
        os.environ["MACHIYA_ROOMS"] = "shiori=https://shiori.test"
        try:
            self.assertIn('href="https://shiori.test/#/search?q=bamboo"', req("/search?q=bamboo")[1])
        finally:
            del os.environ["MACHIYA_ROOMS"]
        self.assertIn("<h2>Search the Garden</h2>", req("/search")[1])

    def test_service_worker_is_the_shared_core(self):
        _, sw = req("/sw.js")
        self.assertTrue(sw.startswith('importScripts("/static/machiya-sw.js?v='))
        cfg = json.loads(sw.split("machiyaSW(", 1)[1].rsplit(");", 1)[0])
        self.assertEqual((cfg["notes"], cfg["pins"], cfg["offline"]), ({"match": "^/n/", "limit": 200}, "/api/offline", "/offline"))
        self.assertIn("/offline", cfg["precache"])
        own = re.search(r'importScripts\("(/static/forms-sw\.js\?v=[0-9a-f]+)"\);\nmachiyaSW', sw).group(1)     # 0.26.4: Niwa's part
        self.assertIn('req.method !== "POST"', req(own)[1])
        self.assertEqual(cfg["ahead"], ["/visit"])                                # /offline links to it: kept before it's opened
        self.assertNotIn("/visit", cfg["precache"])                             # a 401 there would keep the worker from installing
        self.assertFalse([p for p in cfg["network"] if re.search(p, "/visit")])
        self.assertIsNone(call("GET", "/visit", {"Tailscale-User-Login": "owner@test"})[1]["Cache-Control"])    # published notes only
        for page in ("^/$", "^/queue$", "^/stream$", "^/signin$", "^/settings$", "^/search$"):
            self.assertIn(page, cfg["network"])                                 # owner-only or unpublished: never stored
        for page in ("/", "/queue", "/stream", "/n/Notes/Paper%20lanterns"):
            self.assertEqual(call("GET", page, {"Tailscale-User-Login": "owner@test"})[1]["Cache-Control"], "no-store", page)
        self.assertIsNone(call("GET", "/n/MOC/Crafts", {"Tailscale-User-Login": "owner@test"})[1]["Cache-Control"])
        code, core = req(sw.split('"', 2)[1])
        self.assertEqual(code, 200)
        install = core.split('addEventListener("install"', 1)[1].split("});", 1)[0]
        self.assertNotIn("self.skipWaiting", install)                           # waits for the toast
        self.assertIn('type === "SKIP_WAITING") self.skipWaiting()', core)
        _, js = req("/static/machiya.js")                                       # v0.31.1: a refresh is a yes to the waiting version
        self.assertIn('.type === "reload"', js)
        self.assertIn('reg.waiting.postMessage({ type: "SKIP_WAITING" })', js)
        self.assertIn("toast(reg.waiting)", js)                                 # and the toast stays for a visit that wasn't a refresh

    def test_offline_reading(self):
        self.assertEqual(json.loads(req("/api/offline")[1]), {"urls": ["/n/MOC/Crafts"]})   # Archive/ never
        self.assertIn('<meta name="machiya-offline" content="pin">', req("/n/MOC/Crafts")[1])
        self.assertNotIn("machiya-offline", req("/n/Garden")[1])
        r = urllib.request.urlopen(urllib.request.Request(BASE + "/n/Archive/Old%20map",
                                                          headers={"Tailscale-User-Login": "owner@test"}))
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertIn("Clear Offline Copies", req("/settings")[1])
        for path, want in (("/a/Archive/old.png", "no-store"), ("/a/Notes/lantern.png", "max-age=86400")):
            r = urllib.request.urlopen(urllib.request.Request(BASE + path, headers={"Tailscale-User-Login": "owner@test"}))
            self.assertEqual(r.headers.get("Cache-Control"), want, path)            # attachments too

    def test_history_suggestion_in_queue(self):
        _, body = req("/queue")
        self.assertIn("Paper lanterns", body)


class AuthTest(unittest.TestCase):
    def test_auth_modes(self):
        self.assertEqual(niwa.auth_mode(None), "tailscale")          # the default: the Tailscale-User-Login allow-list
        self.assertEqual(niwa.auth_mode(" Open "), "open")
        with self.assertRaises(SystemExit):
            niwa.auth_mode("none")                                    # a typo never opens the garden
        self.assertEqual(niwa.BIND, "127.0.0.1")                     # the suite's own bind: the default 0.0.0.0 refuses to start
        self.assertEqual(json.loads(req("/api/status")[1])["auth"], "tailscale")

    def test_open_mode_skips_the_allow_list_only(self):
        niwa.AUTH = "open"
        try:
            self.assertEqual(req("/", user=None)[0], 200)
            self.assertEqual(req("/queue", user="guest@test")[0], 200)
            status, _ = req("/dismiss", {"rel": "Notes/Nothing.md"}, user=None, origin=False)
            self.assertEqual(status, 403)                             # cross-site form posts are still refused
            status, body = req("/api/suggest", json_body={"path": "Notes/Paper lanterns.md", "reason": "x"},
                               user="mallory@test", agent="bot")
            self.assertIn(status, (201, 409))
            if status == 201:
                self.assertEqual(json.loads(body).get("actor"), "local")   # the header never names the actor
        finally:
            niwa.AUTH = "tailscale"
        self.assertEqual(req("/", user=None)[0], 403)


class ReleaseDefaultsTest(unittest.TestCase):
    """The generic defaults of a public install (no owner-specific host, User-Agent or folder names)."""
    APP = os.path.join(HERE, "..", "app")

    def links_in(self, **env):
        out = subprocess.run([sys.executable, "-c", "import links; print(links.UA); print(links.SKIP_HOSTS)"], cwd=self.APP,
                             env={**{k: v for k, v in os.environ.items() if not k.startswith("NIWA_")}, **env},
                             capture_output=True, text=True, check=True).stdout.splitlines()
        return out[0], out[1]

    def test_link_checker_user_agent(self):
        self.assertEqual(self.links_in()[0], "niwa-links/1")                          # nothing about the owner
        self.assertEqual(self.links_in(NIWA_LINKS_USER_AGENT=" bot/2 (+https://example.org) ")[0], "bot/2 (+https://example.org)")

    def test_skip_hosts_are_generic_and_extendable(self):
        _, hosts = self.links_in()
        self.assertEqual(hosts, "('localhost', 'ts.net')")
        _, hosts = self.links_in(NIWA_SKIP_HOSTS=" Intranet.Example , .wiki.test.")
        self.assertEqual(hosts, "('localhost', 'ts.net', 'intranet.example', 'wiki.test')")

    def stream_in(self, **env):
        out = subprocess.run([sys.executable, "-c", "import stream; print(stream.TZ); print(sorted(stream.IGNORED_AUTHORS))"],
                             cwd=self.APP, env={**{k: v for k, v in os.environ.items() if k not in ("TZ",) and not k.startswith("NIWA_")}, **env},
                             capture_output=True, text=True, check=True).stdout.splitlines()
        return out[0], out[1]

    def test_stream_time_zone_defaults_to_utc(self):
        self.assertEqual(self.stream_in()[0], "UTC")
        self.assertEqual(self.stream_in(TZ="Europe/Berlin")[0], "Europe/Berlin")

    def test_stream_ignored_authors(self):
        self.assertEqual(self.stream_in()[1], "['garden']")                                  # only Niwa's own writes
        self.assertEqual(self.stream_in(NIWA_IGNORE_AUTHORS=" bot-a , bot-b ,")[1], "['bot-a', 'bot-b', 'garden']")
        self.assertEqual(self.stream_in(NIWA_GIT_NAME="tender", NIWA_IGNORE_AUTHORS="bot-a")[1], "['bot-a', 'tender']")

    def test_version_is_reported_and_in_the_changelog(self):
        self.assertEqual(json.loads(req("/api/status")[1])["version"], niwa.VERSION)
        with open(os.path.join(HERE, "..", "app", "CHANGELOG.md")) as f:
            self.assertIn("\n## %s\n" % niwa.VERSION, f.read())

    def test_the_streams_konbini_rows_are_tinted_and_the_rest_is_plain(self):
        """Style guide rule 3: tint what comes from another room in a mixed list. Konbini's Now rows and project entries
        are .card.tinted.is-card with a "Card · Konbini" line; garden events stay plain."""
        import datetime
        from konbini import Konbini
        today = datetime.date.today().isoformat()

        class FakeBoard(Konbini):
            def get(self, path):
                if path.startswith("/api/digest"):
                    return {"now": {"wip": [{"slug": "hush", "title": "Hush Card", "next": "n", "claim": "", "updated": "", "note_slug": ""}],
                                    "blocked": [{"slug": "hush2", "title": "Hush Blocked", "blocked_by": "waiting", "note_slug": ""}]},
                            "entries": [{"kind": "project", "date": today, "slug": "hush", "title": "Hush Card", "path": "Notes/Paper lanterns.md",
                                         "moves": ["wip"], "top": ["m"], "more": 0, "next": "", "board": "wip", "done": False,
                                         "started": True, "rows_n": 1, "has_card": True, "note_slug": ""}]}
                return None

        old_board = niwa.garden.konbini
        try:
            niwa.garden.konbini = FakeBoard("http://board.test")
            req("/api/suggest", json_body={"path": "Notes/Paper lanterns.md", "reason": "x"}, origin=False, agent="agent-a")
            body = req("/stream")[1]
            self.assertEqual(body.count('class="card tinted is-card"'), 2)                      # the Now rows
            self.assertEqual(body.count('dentry project card tinted is-card"'), 1)              # the day's project entry
            self.assertEqual(body.count("Card \u00b7 Konbini"), 3)
            self.assertIn('<li class="dentry garden"><span class="ev ev-garden">', body)        # garden events: plain
        finally:
            niwa.garden.konbini = old_board

    def test_gemini_and_gopher_stream_never_carry_the_board_or_unpublished_notes(self):
        import datetime
        import smallweb
        from konbini import Konbini

        today = datetime.date.today().isoformat()

        class FakeBoard(Konbini):
            def get(self, path):
                if path.startswith("/api/digest"):
                    return {"now": {"wip": [{"slug": "hush", "title": "Hush Card", "next": "call the hush contact"}],
                                    "blocked": [{"slug": "hush2", "title": "Hush Blocked", "blocked_by": "waiting on hush"}]},
                            "entries": [{"kind": "project", "date": today, "slug": "hush", "title": "Hush Card",
                                         "path": "Notes/Paper lanterns.md", "moves": ["wip"], "top": ["hush milestone"],
                                         "more": 0, "next": "hush next step", "board": "wip", "done": False, "started": True,
                                         "rows_n": 1}]}
                if path.startswith("/api/cards"):
                    return {"cards": [{"path": "Notes/Paper lanterns.md", "slug": "hush"}]}
                return None

        old_board = niwa.garden.konbini
        try:
            niwa.garden.konbini = FakeBoard("http://board.test")
            self.assertEqual(req("/api/suggest", json_body={"path": "Notes/Paper lanterns.md", "reason": "x"},
                                 origin=False, agent="agent-a")[0], 201)       # an unpublished note, now in the stream's events
            owner = json.dumps(niwa.stream.build(niwa.garden), default=str)
            self.assertIn("Hush Card", owner)                                    # the owner's stream keeps the board
            self.assertIn("call the hush contact", owner)
            self.assertIn("Paper lanterns", owner)
            lines = smallweb.stream_lines(niwa.garden, None)
            text = "\n".join(t for t, _ in lines)
            for private in ("Hush", "hush", "Paper lanterns", "next:"):
                self.assertNotIn(private, text)                                 # gemini and gopher: no board, no unpublished title
            public = niwa.stream.build(niwa.garden, public=True)
            self.assertEqual(public["now"], {"wip": [], "blocked": []})
        finally:
            niwa.garden.konbini = old_board

    def test_gopher_listener_rebinds_right_after_a_connection(self):
        import socket
        import socketserver
        import smallweb

        class Hello(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.sendall(b"hello\r\n")                              # the server closes first: TIME_WAIT on its side

        first = smallweb.GopherServer(("127.0.0.1", 0), Hello)
        port = first.server_address[1]
        threading.Thread(target=first.handle_request, daemon=True).start()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            self.assertEqual(c.recv(20), b"hello\r\n")
        time.sleep(0.2)
        first.server_close()
        second = smallweb.GopherServer(("127.0.0.1", port), Hello)                # a restart: must not fail with EADDRINUSE
        second.server_close()

    def test_gopher_public_port_and_konbini_api_url_settings(self):
        import socket
        import smallweb
        self.assertEqual(niwa.port_setting(None, 70), 70)
        self.assertEqual(niwa.port_setting(" ", 70), 70)
        self.assertEqual(niwa.port_setting(" 7070 ", 70), 7070)
        for bad in ("0", "65536", "x", "-1", "70.5"):
            with self.assertRaises(SystemExit):
                niwa.port_setting(bad, 70)
        self.assertEqual(niwa.GOPHER_PUBLIC_PORT, 70)                               # the default is unchanged
        self.assertEqual(niwa.server_url("", "http://localhost:8081/"), "http://localhost:8081")
        self.assertEqual(niwa.server_url(" http://konbini:8081/ ", "http://localhost:8081"), "http://konbini:8081")
        self.assertEqual(niwa.server_url(None, None), "")
        server = smallweb.GopherServer(("127.0.0.1", 0), smallweb.gopher_handler(niwa.garden, None, "garden.test", 7071))
        threading.Thread(target=server.handle_request, daemon=True).start()
        with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as c:
            c.sendall(b"\r\n")
            data = b""
            while True:
                chunk = c.recv(4096)
                if not chunk:
                    break
                data += chunk
        server.server_close()
        self.assertIn(b"\tgarden.test\t7071\r\n", data)                              # the menus advertise the given port
        self.assertNotIn(b"\tgarden.test\t70\r\n", data)

    def test_gemini_certificate_without_an_openssl_config(self):
        import smallweb
        tmp = tempfile.mkdtemp()
        try:
            bindir = os.path.join(tmp, "bin")
            os.makedirs(bindir)
            fake = os.path.join(bindir, "openssl")             # fails like a system without openssl.cnf, unless told not to read it
            with open(fake, "w") as f:
                f.write('#!/bin/sh\n[ "$OPENSSL_CONF" = /dev/null ] || { echo "Can\'t open openssl.cnf" >&2; exit 1; }\n'
                        'while [ $# -gt 0 ]; do case "$1" in -keyout) k=$2;; -out) c=$2;; esac; shift; done\n'
                        'echo key > "$k"; echo cert > "$c"\n')
            os.chmod(fake, 0o755)
            old_path = os.environ["PATH"]
            os.environ["PATH"] = bindir + os.pathsep + old_path
            try:
                crt, key = smallweb.ensure_cert(tmp, "garden.test")
            finally:
                os.environ["PATH"] = old_path
            self.assertTrue(os.path.exists(crt) and os.path.exists(key))
            self.assertEqual(oct(os.stat(key).st_mode & 0o777), "0o600")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_landing_intro_is_a_plain_text_setting(self):
        out = subprocess.run([sys.executable, "-c", "import gmodern; print(gmodern.INTRO)"], cwd=self.APP, capture_output=True, text=True,
                             check=True, env={**{k: v for k, v in os.environ.items() if not k.startswith("NIWA_")}, "NIWA_INTRO": " My <b>notes</b> & more "})
        self.assertEqual(out.stdout.strip(), "My <b>notes</b> & more")
        self.assertEqual(niwa.gmodern.INTRO, "Notes, shared as they grow.")      # the suite sets no NIWA_INTRO
        old_intro, old_text = niwa.garden.intro, niwa.gmodern.INTRO
        try:
            niwa.garden.intro = lambda base: ""                                                 # no published Garden.md
            niwa.gmodern.INTRO = "My <b>notes</b> & more"
            body = req("/visit")[1]
            self.assertIn("My &lt;b&gt;notes&lt;/b&gt; &amp; more", body)
            self.assertNotIn("<b>notes</b>", body)
        finally:
            niwa.garden.intro, niwa.gmodern.INTRO = old_intro, old_text

    def test_only_ip_literals_match_private_ranges(self):
        import links
        for url in ("https://100.example.com/x", "https://10.example.org/", "https://192.168.example.net/", "https://93.184.216.34/",
                    "https://notts.net.example.com/", "https://example.com:8443/a"):
            self.assertTrue(links.is_external(url), url)
        for url in ("http://10.0.0.5/x", "http://192.168.1.20:8080/", "http://100.64.1.2/", "http://127.0.0.1/", "http://172.16.0.9/",
                    "https://laptop.example.ts.net/", "https://ts.net/", "http://localhost:3000/", "https://web.archive.org/web/1/x",
                    "https://archive.org/", "http://konbini/", "http://[::1]:80/"):
            self.assertFalse(links.is_external(url), url)

    def test_nogon_leaves_out_internal_hosts(self):
        import links
        self.assertTrue(links.is_internal("laptop.tail1234.ts.net"))
        self.assertTrue(links.is_internal("10.1.2.3"))
        self.assertFalse(links.is_internal("100.example.com"))
        self.assertFalse(links.is_internal("web.archive.org"))       # archive hosts are skipped for link checks only

    def test_footer_links_only_with_a_host(self):
        old = niwa.shell.GARDEN_HOST
        try:
            niwa.shell.GARDEN_HOST = ""
            foot = niwa.shell.footer()
            self.assertNotIn("gemini://", foot)
            self.assertNotIn("gopher://", foot)
            niwa.shell.GARDEN_HOST = "garden.example"
            self.assertIn('href="gemini://garden.example/"', niwa.shell.footer())
        finally:
            niwa.shell.GARDEN_HOST = old

    def test_private_folders(self):
        note = niwa.garden.get("Notes/Paper lanterns")
        niwa.garden.private = ()
        try:
            self.assertFalse(any(sev == "error" for sev, _ in niwa.garden.check(note)))
            self.assertIn("Paper lanterns", req("/queue")[1])
            niwa.garden.private = ("Notes/",)
            found = niwa.garden.check(note)
            self.assertIn(("error", "Notes/ notes are private and shouldn't be published"), found)
            queue = req("/queue")[1]
            self.assertIn("Private notes (Notes/) are left out.", queue)
            niwa.garden.private = ()
            self.assertNotIn("left out", req("/queue")[1])
        finally:
            niwa.garden.private = ()


class NogonSignInTest(unittest.TestCase):
    """NIWA_AUTH=nogon with the Tailscale fallback (vaultkit.nogonauth), against a fake sign-in helper: signed out
    never falls back, only "nobody answered" does; a Nogon user outside NIWA_NOGON_USERS is a 403."""
    SID = "mhs_" + "A" * 43
    SID2 = "mhs_" + "B" * 43
    TOKEN = "owner-nogon-token"
    SIGNIN = "https://nogon.test/machiya/signin"
    PAGE = {"Accept": "text/html"}
    LOGIN = {"Tailscale-User-Login": "owner@test"}

    def setUp(self):
        from vaultkit import nogonauth
        self.helper = FakeHelper(self)
        self.saved = (niwa.NOGON_AUTH, niwa.SECURE, niwa.ORIGINS, niwa.shell.SIGNIN)
        niwa.SECURE, niwa.ORIGINS = False, (BASE,)               # http, as the tests serve it
        niwa.NOGON_AUTH = nogonauth.NogonAuth("niwa", self.SIGNIN, ["owner"], BASE, "http://helper", "tailscale",
                                                 ["owner@test"], secure=False, fetch=self.helper)
        niwa.shell.SIGNIN = True
        self.addCleanup(lambda: (setattr(niwa, "NOGON_AUTH", self.saved[0]), setattr(niwa, "SECURE", self.saved[1]),
                                 setattr(niwa, "ORIGINS", self.saved[2]), setattr(niwa.shell, "SIGNIN", self.saved[3])))

    def cookie(self, sid=None):
        return {"Cookie": "machiya_sso=%s" % (sid or self.SID)}

    def test_vaultkit_believes_the_fallback_login_only_from_the_trusted_proxies_itself(self):
        """v0.29: Niwa passes the peer's address (resolve(client=…)), so nogonauth's own trusted proxies decide, not only
        Niwa's header stripping (which is off here: niwa.TRUSTED_PROXIES is empty)."""
        import ipaddress
        self.helper.down = True
        self.assertEqual(niwa.TRUSTED_PROXIES, ())
        niwa.NOGON_AUTH.trusted = (ipaddress.ip_network("192.0.2.10/32"),)
        self.assertEqual(as_("/", dict(self.LOGIN, **self.PAGE))[0], 503)          # the peer is 127.0.0.1: not the proxy
        niwa.NOGON_AUTH.trusted = (ipaddress.ip_network("127.0.0.0/8"),)
        self.assertEqual(as_("/", dict(self.LOGIN, **self.PAGE))[0], 200)
        niwa.NOGON_AUTH.trusted = None                                              # unset: as before
        self.assertEqual(as_("/", dict(self.LOGIN, **self.PAGE))[0], 200)

    def test_signed_out_is_a_redirect_for_a_page_and_401_json_for_an_api_never_a_fallback(self):
        status, headers, _ = as_("/", self.PAGE)
        self.assertEqual(status, 302)
        self.assertTrue(headers["Location"].startswith(self.SIGNIN + "?return="), headers["Location"])
        self.assertIn(urllib.parse.quote(BASE + "/", safe=""), headers["Location"])     # the way back is NIWA_PUBLIC_URL's
        guard = niwa.NOGON_AUTH.try_cookie                  # host-only per room since vaultkit 0.22: machiya_sso_niwa_try
        self.assertEqual(guard, "machiya_sso_niwa_try")      # (with https: __Host-machiya_sso_niwa_try)
        self.assertTrue(any(c.startswith(guard + "=1") for c in headers.get_all("Set-Cookie")))
        status, headers, body = as_("/", dict(self.PAGE, Cookie=guard + "=1"))          # the loop guard: a page, no 302
        self.assertEqual(status, 401)
        self.assertIn("Sign In", body)
        status, headers, body = as_("/api/suggestions", {})
        self.assertEqual(status, 401)
        data = json.loads(body)
        self.assertEqual((data["error"], sorted(data)), ("sign in", ["error", "signin"]))
        self.assertTrue(data["signin"].startswith(self.SIGNIN + "?return="))
        self.assertNotIn("Location", headers)
        for extra in (self.LOGIN, dict(self.LOGIN, **self.PAGE)):                       # signed out + a tailnet login
            self.assertEqual(as_("/", extra)[0], 302 if "Accept" in extra else 401)       # still signed out
            self.assertEqual(as_("/api/suggestions", extra)[0], 401)

    def test_a_session_or_a_token_admits_the_owner_other_nogon_users_get_403(self):
        self.helper.sessions[self.SID] = "owner"
        status, _, body = as_("/", dict(self.cookie(), **self.PAGE))
        self.assertEqual(status, 200)
        self.assertIn('<meta name="machiya-signin" content="/signout">', body)
        self.assertNotIn("machiya-banner", body)
        self.helper.sessions[self.SID2] = "stranger"
        for extra in ({}, self.LOGIN):                                  # a tailnet login doesn't rescue a stranger
            self.assertEqual(as_("/api/suggestions", dict(self.cookie(self.SID2), **extra))[0], 403)
        self.helper.tokens[self.TOKEN] = "owner"
        self.assertEqual(as_("/api/suggestions", {"X-Access-Token": self.TOKEN})[0], 200)
        self.assertEqual(as_("/api/suggestions", {"Authorization": "Bearer " + self.TOKEN})[0], 200)
        self.assertEqual(as_("/api/suggestions", {"Authorization": "Bearer " + self.SID})[0], 200)   # an app's mhs_ id
        # a present but invalid token is 401, even beside a good cookie or a tailnet login
        self.assertEqual(as_("/api/suggestions", dict(self.cookie(), **{"X-Access-Token": "wrong"}))[0], 401)
        self.assertEqual(as_("/api/suggestions", dict(self.LOGIN, **{"X-Access-Token": "wrong"}))[0], 401)
        self.assertEqual(as_("/api/status", {})[0], 200)                # the probe stays open

    def test_the_owners_status_names_the_notes_that_cant_be_read(self):
        path = write_note("Notes/Nodate.md", "---\ntitle: No date\ndate: 2026-02-30\npublish: true\n---\nA note.\n")
        self.addCleanup(lambda: (os.remove(path), setattr(niwa.garden, "revision", niwa.garden.revision + "x")))
        self.helper.sessions[self.SID] = "owner"
        self.assertIn("Notes/Nodate.md", json.loads(as_("/api/status", self.cookie())[2])["skipped"])
        self.assertNotIn("skipped", json.loads(as_("/api/status", {})[2]))
        self.assertFalse(niwa.garden.get("Notes/Nodate").published)       # no front matter, so nothing says publish
        self.assertEqual(as_("/n/Notes/Paper lanterns".replace(" ", "%20"), self.cookie())[0], 200)

    def test_the_tailscale_fallback_only_when_nobody_answers_with_a_banner(self):
        self.helper.down = True
        status, headers, body = as_("/", dict(self.LOGIN, **self.PAGE))
        self.assertEqual(status, 200)
        self.assertIn('<div class="machiya-banner" role="status">Signed in through the tailnet: sign-in is unavailable</div>',
                      body)
        self.assertNotIn("Set-Cookie", headers)                         # nothing cached, nothing set
        self.assertEqual(niwa.NOGON_AUTH.fallback_total, 1)
        self.assertEqual(as_("/", self.PAGE)[0], 503)                   # no tailnet login: nobody
        self.assertEqual(as_("/", dict(self.PAGE, **{"Tailscale-User-Login": "other@test"}))[0], 403)
        self.assertEqual(as_("/api/suggestions", self.LOGIN)[0], 200)
        with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("192.0.2.10/32")):
            self.assertEqual(as_("/", dict(self.LOGIN, **self.PAGE))[0], 503)    # not from the proxy: no fallback login
        with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("127.0.0.0/8")):
            self.assertEqual(as_("/", dict(self.LOGIN, **self.PAGE))[0], 200)    # from the proxy: as before
        self.helper.down = False
        self.helper.off = True                                          # Nogon's user handling is off: the check says so
        status, _, body = as_("/", dict(self.LOGIN, **self.PAGE))
        self.assertEqual((status, "machiya-banner" in body), (200, True))
        for who in (self.cookie(), {"X-Access-Token": self.TOKEN}, {"Authorization": "Bearer " + self.SID}):
            self.assertEqual(as_("/", dict(who, **dict(self.LOGIN, **self.PAGE)))[0], 503)   # not a browser for certain

    def test_sign_out_is_same_origin_only_ends_the_session_and_clears_the_cookie(self):
        self.helper.sessions[self.SID] = "owner"
        self.assertEqual(as_("/api/suggestions", self.cookie())[0], 200)
        status, _, _ = as_("/signout", dict(self.cookie(), Origin="http://evil.test"), data={})
        self.assertEqual(status, 403)
        self.assertNotIn(("POST", "/v1/signout"), [c[:2] for c in self.helper.calls])
        status, headers, _ = as_("/signout", dict(self.cookie(), Origin=BASE), data={})
        self.assertEqual((status, headers["Location"]), (303, "/"))
        self.assertTrue(any(c.startswith("machiya_sso=;") and "Max-Age=0" in c for c in headers.get_all("Set-Cookie")))
        ended = [c for c in self.helper.calls if c[:2] == ("POST", "/v1/signout")]
        self.assertEqual(len(ended), 1)
        self.assertEqual(ended[0][2]["X-Machiya-Session"], self.SID)
        self.assertEqual(as_("/api/suggestions", self.cookie())[0], 401)   # signed out at once (the helper dropped it)
        self.helper.down = True                                         # it works while the helper is down too
        self.assertEqual(as_("/signout", dict(self.cookie(), Origin=BASE), data={})[0], 303)

    def test_a_cookie_borne_write_must_be_same_origin_a_token_need_not(self):
        self.helper.sessions[self.SID] = "owner"
        self.helper.tokens[self.TOKEN] = "owner"
        body = {"path": "Notes/No-Such-Note"}
        self.assertEqual(as_("/api/suggest", self.cookie(), json_body=body)[0], 403)             # no Origin at all
        self.assertEqual(as_("/api/suggest", dict(self.cookie(), Origin="http://evil.test"), json_body=body)[0], 403)
        self.assertEqual(as_("/api/suggest", dict(self.cookie(), Origin=BASE), json_body=body)[0], 404)   # past the gate
        self.assertEqual(as_("/api/suggest", {"X-Access-Token": self.TOKEN}, json_body=body)[0], 404)

    def test_a_cookie_needs_the_same_origin_whatever_the_id_in_it_is(self):
        """0.26.0: a browser sends the shared cookie with any site's post, also when an app's id is in it."""
        for kind in ("app", None, "browser"):
            self.helper.sessions, self.helper.kinds = {self.SID: "owner"}, {self.SID: kind}
            niwa.NOGON_AUTH.cache.clear()
            for route, how in (("/api/suggest", {"json_body": {"path": "Notes/No-Such-Note"}}),
                               ("/meta", {"data": {"rel": "Notes/No-Such-Note.md", "growth": "budding"}})):
                for origin in ({}, {"Origin": "http://evil.test"}):
                    status, _, body = as_(route, dict(self.cookie(), **origin), **how)
                    self.assertEqual(status, 403, (kind, route, origin))
                    self.assertIn("cross-site", body)
            own = dict(self.cookie(), Origin=BASE)
            self.assertEqual(as_("/api/suggest", own, json_body={"path": "Notes/No-Such-Note"})[0], 404)
            status, _, body = as_("/meta", own, {"rel": "Notes/No-Such-Note.md", "growth": "budding"})
            self.assertEqual("only the owner" in body, kind != "browser", kind)            # an app isn't the owner's browser

    def test_only_the_owners_browser_makes_the_owners_writes_a_token_reads_and_suggests(self):
        """0.25.1: every token of the owner's account is the owner to nogonauth, so the owner's writes look at how the
        caller signed in (through the real resolver): the sign-in's cookie or the Tailscale login, never a token or an
        app's session, whatever Origin and X-Agent it sends."""
        import blog
        import blogpublish
        self.helper.sessions[self.SID] = "owner"
        self.helper.tokens[self.TOKEN] = "owner"
        path = write_note("Notes/Tokened.md", "---\ntitle: Tokened\n---\nA note.\n")
        self.addCleanup(lambda: (os.remove(path), setattr(niwa.garden, "revision", niwa.garden.revision + "x")))
        _, url = small_blog(tempfile.mkdtemp(dir=TMP), {"_drafts/a.md": b"---\ntitle: a\n---\nx\n"})
        repo = blog.BlogRepo(url, os.path.join(tempfile.mkdtemp(dir=TMP), "clone.git"))
        self.assertTrue(repo.sync(), repo.error)
        pub = blogpublish.Publisher(repo, os.path.join(TMP, "key"), "", ("garden", "garden@niwa"))
        blob = repo.entries(repo.heads["main"], ("_drafts/",))["_drafts/a.md"][1]
        writes = [("/publish", {"rel": "Notes/Tokened.md", "on": "1", "confirm": "1"}),
                  ("/meta", {"rel": "Notes/Tokened.md", "growth": "evergreen"}),
                  ("/dismiss", {"rel": "Notes/Tokened.md"}),
                  ("/blog/publish", {"path": "_drafts/a.md", "blob": blob, "confirm": "1"}),
                  ("/blog/promote", {"slug": "Notes/Paper lanterns", "confirm": "1", "digest": "0" * 64})]
        programs = [{"X-Access-Token": self.TOKEN}, {"Authorization": "Bearer " + self.TOKEN},
                    {"Authorization": "Bearer " + self.SID}, dict(self.cookie(), **{"X-Access-Token": self.TOKEN})]
        with mock.patch.object(niwa, "blog", repo), mock.patch.object(niwa, "blog_publisher", pub), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            refs, events = remote_refs(url), len(niwa.state.load_events())
            for who in programs:
                for extra in ({}, {"X-Agent": "web"}, {"X-Agent": "some-agent"}):
                    for route, form in writes:
                        st, _, body = as_(route, dict(who, Origin=BASE, **extra), form)
                        self.assertEqual(st, 403, (who, extra, route))
                        self.assertIn("only the owner", body)
            self.assertEqual(remote_refs(url), refs)
            self.assertEqual(len(niwa.state.load_events()), events)
            with open(path) as f:
                self.assertEqual(f.read(), "---\ntitle: Tokened\n---\nA note.\n")
            # reading and suggesting stay, the owner's full status too; no event calls a program "web"
            for who in programs:
                self.assertEqual(as_("/n/Notes/Tokened", who)[0], 200)
                self.assertIn("publish", json.loads(as_("/api/status", who)[2])["blog"])
                for extra, name in (({}, "api"), ({"X-Agent": "web"}, "api"), ({"X-Agent": "some-agent"}, "some-agent")):
                    st, _, body = as_("/api/suggest", dict(who, Origin=BASE, **extra), json_body={"path": "Notes/Tokened.md"})
                    self.assertEqual((st, json.loads(body)["agent"]), (201, name))
            # the owner's browser: the sign-in's cookie, then the Tailscale login while sign-in is down, then with no helper
            for n, who in enumerate((self.cookie(), self.LOGIN, self.LOGIN)):
                if n == 1:
                    self.helper.down, niwa.NOGON_AUTH.health = True, (None, True)     # (forget the last good answer)
                if n == 2:
                    niwa.NOGON_AUTH.standalone = True
                st, _, body = as_("/meta", dict(who, Origin=BASE), {"rel": "Notes/Tokened.md", "growth": "budding" if n % 2
                                                                    else "evergreen"})
                self.assertEqual(st, 302, body)
                self.assertEqual((last_event()["type"], last_event()["agent"]), ("garden", "web"))
            self.helper.down, niwa.NOGON_AUTH.standalone = False, False
            niwa.NOGON_AUTH.health = (None, True)
            st, _, body = as_("/blog/publish", dict(self.cookie(), Origin=BASE), writes[3][1])
            self.assertEqual(st, 200, body)
            self.assertNotEqual(remote_refs(url)["refs/heads/main"], refs["refs/heads/main"])
        niwa.sync.commit()

    def test_the_accounts_preferences_are_forwarded_and_draw_the_first_page(self):
        self.helper.sessions[self.SID] = "owner"
        self.helper.account = {"theme": "night", "palette": "nord", "text_size": "large"}
        status, _, body = as_("/", dict(self.cookie(), **self.PAGE))              # a fresh browser: no cookies of its own
        self.assertEqual(status, 200)
        self.assertIn('class="theme-night palette-nord room-niwa"', body)
        self.assertIn('data-text="large"', body)
        self.assertIn('<meta name="machiya-prefs" content="/api/prefs">', body)
        status, headers, body = as_("/api/prefs", self.cookie())                   # GET goes to the helper
        self.assertEqual((status, json.loads(body)["prefs"]), (200, self.helper.account))
        self.assertEqual(self.helper.calls[-1][:2], ("GET", "/v1/prefs"))
        self.assertEqual(self.helper.calls[-1][2]["X-Machiya-Session"], self.SID)   # the caller's own credential
        put = {"prefs": {"text_size": "xlarge"}}
        status, _, _ = call("PUT", "/api/prefs", dict(self.cookie(), Origin="http://evil.test"), json.dumps(put).encode(),
                            "application/json")
        self.assertEqual(status, 403)                                              # a cookie's PUT must be same-origin
        self.assertEqual(self.helper.account["text_size"], "large")
        status, _, body = call("PUT", "/api/prefs", dict(self.cookie(), Origin=BASE), json.dumps(put).encode(),
                               "application/json")
        self.assertEqual((status, json.loads(body)["prefs"]["text_size"]), (200, "xlarge"))
        self.assertEqual(self.helper.account["text_size"], "xlarge")
        self.helper.tokens[self.TOKEN] = "owner"                                   # a token only reads: the helper's 403
        status, headers, body = call("PUT", "/api/prefs", {"X-Access-Token": self.TOKEN}, json.dumps(put).encode(),
                                     "application/json")
        self.assertEqual((status, json.loads(body)), (403, {"error": "this token only reads"}))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(self.helper.calls[-1][2]["X-Access-Token"], self.TOKEN)
        self.assertNotIn("X-Machiya-Session", self.helper.calls[-1][2])
        self.helper.down = True                                                    # the helper gone: the tailnet login still
        niwa.NOGON_AUTH.health = (None, True)                                     # (forget the last good answer)
        status, _, body = call("GET", "/api/prefs", self.LOGIN)                    # gets in, but no account then: 503
        self.assertEqual(status, 503)

    def test_settings_says_where_the_shared_choices_are_kept(self):
        self.helper.sessions[self.SID] = "owner"
        _, _, body = as_("/settings", dict(self.cookie(), **self.PAGE))
        self.assertIn('data-prefs-state="account"', body)
        self.assertIn("Saved to your account.", body)
        self.assertEqual(re.findall(r'<h2 id="[^"]*">([^<]*)</h2>', body), ["Appearance", "Garden", "About"])
        self.helper.down = True
        niwa.NOGON_AUTH.health = (None, True)
        _, _, body = as_("/settings", dict(self.LOGIN, **self.PAGE))
        self.assertIn('data-prefs-state="unavailable"', body)                      # the fallback: no account

    def test_a_room_session_comes_back_from_the_helper_as_a_code_and_is_this_rooms_alone(self):
        helper = self.helper
        helper.back = BASE + "/stream"
        status, headers, _ = as_("/stream", self.PAGE)                             # the trip out: a state cookie, a nonce
        self.assertEqual(status, 302)
        self.assertIn("state=", headers["Location"])
        state = next(c for c in headers.get_all("Set-Cookie") if c.startswith(niwa.NOGON_AUTH.state_cookie + "="))
        nonce = state.split(";")[0].split("=", 1)[1]
        callback = "/machiya/callback?code=" + helper.code
        status, headers, _ = as_(callback, dict(self.PAGE, Cookie="%s=%s" % (niwa.NOGON_AUTH.state_cookie, nonce)))
        self.assertEqual((status, headers["Location"]), (302, BASE + "/stream"))   # back to the page it started from
        redeem = [c for c in helper.calls if c[1] == "/v1/redeem"][0][2]
        self.assertEqual((redeem["X-Machiya-Room"], redeem["X-Machiya-State"]), (BASE, nonce))   # this room, this browser
        room_cookie = next(c for c in headers.get_all("Set-Cookie") if c.startswith(niwa.NOGON_AUTH.room_cookie + "="))
        self.assertIn(helper.rsid, room_cookie)
        self.assertNotIn("Domain=", room_cookie)                                    # host-only: no other host gets it
        sid_cookie = {"Cookie": "%s=%s" % (niwa.NOGON_AUTH.room_cookie, helper.rsid)}
        self.assertEqual(as_("/api/suggestions", sid_cookie)[0], 200)               # and it signs this room in
        self.assertEqual(helper.calls[-1][2]["X-Machiya-Room"], BASE)               # every check names the room
        self.assertEqual(as_(callback, dict(self.PAGE))[0], 401)                    # no state cookie: nothing is traded
        self.assertEqual(as_("/machiya/callback?code=mhc_" + "x" * 43, dict(self.PAGE, Cookie="%s=%s" % (
            niwa.NOGON_AUTH.state_cookie, nonce)))[0], 401)                        # a code the helper refuses: a page, no loop

    def test_it_is_inert_unless_asked_for(self):
        niwa.NOGON_AUTH, niwa.shell.SIGNIN = self.saved[0], self.saved[3]
        self.assertIsNone(niwa.NOGON_AUTH)
        self.assertNotIn("machiya-signin", req("/")[1])
        self.assertEqual(req("/", user=None)[0], 403)

    def test_start_up_settings(self):
        code = "import niwa; print(sorted(niwa.NOGON_AUTH.users), niwa.NOGON_AUTH.fallback, niwa.NOGON_AUTH.standalone)"
        base = dict(os.environ, NIWA_AUTH="nogon", NIWA_BIND="127.0.0.1",
                    NIWA_DB=os.path.join(TMP, "nogon-start", "niwa.sqlite3"))
        for k in ("NIWA_AUTH_URL", "NIWA_AUTH_SIGNIN_URL", "NIWA_NOGON_USERS", "NIWA_PUBLIC_URL", "NIWA_USERS",
                  "MACHIYA_IDENTITY_FILE", "NIWA_AUTH_FALLBACK"):
            base.pop(k, None)
        app = os.path.join(HERE, "..", "app")

        def run(**extra):
            return subprocess.run([sys.executable, "-c", code], cwd=app, env=dict(base, **extra), capture_output=True,
                                  text=True, timeout=60)
        r = run()
        self.assertIn("NIWA_AUTH=nogon needs NIWA_AUTH_SIGNIN_URL", r.stderr)
        full = dict(NIWA_AUTH_SIGNIN_URL="https://nogon.test/machiya/signin", NIWA_NOGON_USERS="owner",
                    NIWA_PUBLIC_URL="https://niwa.test", NIWA_USERS="owner@test")
        for missing, text in (("NIWA_NOGON_USERS", "needs NIWA_NOGON_USERS"), ("NIWA_PUBLIC_URL", "needs NIWA_PUBLIC_URL")):
            r = run(**{k: v for k, v in full.items() if k != missing})
            self.assertNotEqual(r.returncode, 0, missing)
            self.assertIn(text, r.stderr)
        r = run(**dict(full, NIWA_NOGON_USERS="*"))
        self.assertIn("'*' is refused", r.stderr)
        r = run(**dict(full, NIWA_AUTH_FALLBACK="none"))
        self.assertIn("needs NIWA_AUTH_URL", r.stderr)
        r = run(**dict(full, MACHIYA_IDENTITY_FILE=os.path.join(TMP, "identity.toml")))
        self.assertIn("identity file", r.stderr)
        r = run(**full)                                                 # no helper address: the tailnet identity alone
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1]), (0, "['owner'] tailscale True"), r.stderr)
        self.assertIn("Tailscale identity only", r.stderr)


class FakeHelper:
    """The nogon-login helper as a room sees it: GET /v1/check, /healthz and POST /v1/signout."""

    def __init__(self, test):
        self.calls, self.sessions, self.tokens = [], {}, {}
        self.kinds = {}                         # what an id is, when it isn't a browser's; None: a helper that doesn't say
        self.down = self.off = False
        self.account = {}                       # the account's preferences, as /v1/prefs and /v1/check keep them
        self.code, self.rsid, self.back = "mhc_" + "C" * 43, "mhr_" + "R" * 43, ""
        self.rev = 0

    def __call__(self, method, path, headers, timeout, data=None):
        self.calls.append((method, path, dict(headers or {})))
        if self.down:
            raise OSError("helper down")
        if path == "/healthz":
            return 200, b"{}"
        if path == "/v1/prefs":
            headers = headers or {}
            if not (self.sessions.get(headers.get("X-Machiya-Session")) or self.tokens.get(headers.get("X-Access-Token"))):
                return 401, b"{}"
            if method == "PUT":
                if not self.sessions.get(headers.get("X-Machiya-Session")):
                    return 403, b'{"error": "this token only reads"}'
                for k, v in json.loads(data)["prefs"].items():
                    self.account.pop(k, None) if v is None else self.account.__setitem__(k, v)
                self.rev += 1
            return 200, json.dumps({"v": 1, "rev": self.rev, "prefs": self.account, "updated": {}}).encode()
        if path == "/v1/redeem":                # a one-time code, traded for this room's own session
            headers = headers or {}
            if headers.get("X-Machiya-Code") != self.code or not headers.get("X-Machiya-State"):
                return 401, b"{}"
            self.sessions[self.rsid], self.kinds[self.rsid] = "owner", "room"
            return 200, json.dumps({"session": self.rsid, "username": "owner", "user_id": 1, "max_age": 3600,
                                    "return": self.back}).encode()
        if path == "/v1/signout":
            self.sessions.pop((headers or {}).get("X-Machiya-Session"), None)
            return 204, b""
        if self.off:
            return 503, b'{"reason": "user-handling-off"}'
        headers = headers or {}
        user = self.sessions.get(headers.get("X-Machiya-Session")) or self.tokens.get(headers.get("X-Access-Token"))
        if user:
            sid = headers.get("X-Machiya-Session")
            kind = self.kinds.get(sid, "browser") if self.sessions.get(sid) else "token"
            return 200, json.dumps({"username": user, "user_id": 1, "prefs": self.account, "room": BASE,
                                    **({"kind": kind} if kind else {})}).encode()
        return 401, b"{}"


class SweepFixesTest(unittest.TestCase):
    """The 2026-10 security sweep's items for Niwa (NIWA-1 to NIWA-8 and NIWA-10)."""
    OWNER = {"Tailscale-User-Login": "owner@test"}

    @staticmethod
    def gemini(path):
        import smallweb

        class Sock:
            def do_handshake(self):
                pass
        h = object.__new__(smallweb.GeminiHandler)
        h.garden, h.timeline, h.request = niwa.garden, None, Sock()
        h.rfile, h.wfile = io.BytesIO(("gemini://garden.test" + path + "\r\n").encode()), io.BytesIO()
        h.handle()
        return h.wfile.getvalue().decode("utf-8", "replace")

    @staticmethod
    def gopher(selector):
        import socket
        import smallweb
        server = smallweb.GopherServer(("127.0.0.1", 0), smallweb.gopher_handler(niwa.garden, None, "garden.test", 70))
        threading.Thread(target=server.handle_request, daemon=True).start()
        try:
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as c:
                c.sendall(selector.encode("latin-1") + b"\r\n")
                data = b""
                while True:
                    chunk = c.recv(4096)
                    if not chunk:
                        break
                    data += chunk
        finally:
            server.server_close()
        return data.decode("latin-1")

    # -- NIWA-1

    def test_a_vault_svg_is_served_sandboxed_with_nosniff(self):
        path = os.path.join(TMP, "evil.svg")
        with open(path, "w") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg"><script>fetch("/queue")</script></svg>')
        saved = niwa.garden.asset_path
        niwa.garden.asset_path = lambda rel: path if rel == "evil.svg" else saved(rel)
        try:
            status, headers, _ = as_("/a/evil.svg", self.OWNER)
        finally:
            niwa.garden.asset_path = saved
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertEqual(headers["Content-Security-Policy"], niwa.websafe.ASSET_CSP)
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(headers.get_all("X-Content-Type-Options"), ["nosniff"])                  # sent once
        self.assertEqual(as_("/api/status", {})[1]["X-Content-Type-Options"], "nosniff")      # every response, not only HTML

    # -- NIWA-2

    def test_publish_true_in_a_private_folder_is_never_published(self):
        crafts = niwa.garden.get("MOC/Crafts")
        self.assertTrue(crafts.published)
        self.assertIn("/n/MOC/Crafts", self.gemini("/"))
        self.assertIn("MOC/Crafts", self.gopher("/"))
        niwa.garden.private = ("MOC/",)
        try:
            self.assertFalse(crafts.published)
            self.assertNotIn(crafts, niwa.garden.published())
            self.assertNotIn("/n/MOC/Crafts", self.gemini("/"))
            self.assertTrue(self.gemini("/n/MOC/Crafts").startswith("51 "))          # not found
            self.assertNotIn("MOC/Crafts", self.gemini("/tags") + self.gemini("/stream"))
            gopher = self.gopher("/n/MOC/Crafts")
            self.assertIn("not found", gopher)
            self.assertNotIn("MOC/Crafts", self.gopher("/"))
            self.assertNotIn("MOC/Crafts", req("/feed.xml")[1])
            status, body = req("/publish", data={"rel": "MOC/Crafts.md", "on": "1", "confirm": "1"})
            self.assertEqual(status, 422)                                             # "Publish anyway" can't get past it
            self.assertIn("private folder", body)
        finally:
            niwa.garden.private = ()
        self.assertTrue(crafts.published)                                            # a setting, not a change to the note
        self.assertIn("/n/MOC/Crafts", self.gemini("/"))

    # -- NIWA-3

    def test_a_cross_site_api_post_is_refused_a_client_is_not(self):
        body = {"path": "Notes/No-Such-Note"}
        hdr = dict(self.OWNER, Host=HOST)
        self.assertEqual(as_("/api/suggest", dict(hdr, Origin="http://evil.test"), json_body=body)[0], 403)
        self.assertEqual(as_("/api/suggest", dict(hdr, Origin="null"), json_body=body)[0], 403)
        self.assertEqual(as_("/api/suggest", dict(hdr, **{"Sec-Fetch-Site": "cross-site"}), json_body=body)[0], 403)
        self.assertEqual(as_("/api/suggest", dict(hdr, **{"Sec-Fetch-Site": "same-site"}), json_body=body)[0], 403)
        self.assertEqual(as_("/api/suggest", dict(hdr, Origin="http://" + HOST), json_body=body)[0], 404)   # past the gate
        self.assertEqual(as_("/api/suggest", dict(hdr, **{"Sec-Fetch-Site": "same-origin"}), json_body=body)[0], 404)
        self.assertEqual(as_("/api/suggest", dict(hdr), json_body=body)[0], 404)             # curl: no Origin at all
        self.assertEqual(as_("/api/suggest", dict(hdr, Origin="http://evil.test", Authorization="Bearer x"),
                             json_body=body)[0], 404)                                       # a header a page can't add

    # -- NIWA-4

    def test_control_characters_cannot_start_a_line_in_gemini_or_gopher(self):
        crafts = niwa.garden.get("MOC/Crafts")
        title = crafts.title
        crafts.title = "Crafts\r\n=> https://evil.test/ fake\r\n1Fake\tmenu\t/\tevil.test\t70"
        try:
            gem = self.gemini("/")
            self.assertNotIn("\n=> https://evil.test", gem)
            self.assertIn("Crafts => https://evil.test/ fake 1Fake menu / evil.test 70", gem)   # one line, the text kept
            self.assertNotIn("\n=> https://evil.test", self.gemini("/n/MOC/Crafts") + self.gemini("/stream"))
            menu = self.gopher("/")
            self.assertNotIn("\r\n1Fake", menu)
            self.assertEqual([l for l in menu.split("\r\n") if "evil.test" in l and l.startswith("1")], [])
            self.assertTrue(all(len(l.split("\t")) <= 4 for l in menu.split("\r\n")))     # no row grew a tab-separated field
        finally:
            crafts.title = title
        echoed = self.gemini("/t/x%0A=> https://evil.test/")
        self.assertNotIn("\n=> https://evil.test", echoed)
        self.assertNotIn("\r\n1", self.gopher("/t/x\t1evil"))      # a tab in the selector doesn't add a row either

    # -- NIWA-5

    def test_the_link_checker_only_connects_to_public_addresses(self):
        import links
        hits = {"a": [], "b": []}

        def serve(bind, name, redirect_to=None):
            class H(http.server.BaseHTTPRequestHandler):
                def do_HEAD(self):
                    hits[name].append(self.path)
                    if redirect_to and self.path == "/go":
                        self.send_response(302)
                        self.send_header("Location", redirect_to)
                    else:
                        self.send_response(404 if self.path == "/missing" else 200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                do_GET = do_HEAD

                def log_message(self, *a):
                    pass
            server = http.server.ThreadingHTTPServer((bind, 0), H)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            return server.server_address[1]
        pb = serve("127.0.0.2", "b")                                   # another loopback address: "inside"
        pa = serve("127.0.0.1", "a", "http://127.0.0.2:%d/secret" % pb)
        saved = links._OPENER
        try:
            # nothing is public: every spelling of an inside address is refused before a connection
            for url in ("http://127.0.0.1:%d/" % pa, "http://127.1:%d/" % pa, "http://0x7f.0.0.1:%d/" % pa,
                        "http://localhost:%d/" % pa, "http://user@127.0.0.1:%d/" % pa, "http://10.0.0.1/",
                        "http://[::1]:%d/" % pa):
                with self.assertRaises((links.NotPublic, OSError), msg=url):   # or a userinfo URL, refused outright
                    links.fetch_status(url)
            self.assertEqual(hits, {"a": [], "b": []})
            self.assertFalse(links.public_url("http://127.0.0.1:%d/" % pa))
            self.assertFalse(links.public_url("ftp://example.com/"))
            self.assertFalse(links.public_url("http://[64:ff9b::7f00:1]/"))           # NAT64 form of 127.0.0.1
            self.assertFalse(links.public_url("http://[::ffff:10.0.0.1]/"))           # IPv4-mapped form of a private one
            # with 127.0.0.1 allowed (a stand-in for a public host), a redirect to 127.0.0.2 is still refused on its hop
            links._OPENER = niwa.websafe.public_opener(allow=("127.0.0.1",))   # a stand-in for a public host
            self.assertEqual(links.fetch_status("http://127.0.0.1:%d/" % pa), (200, "http://127.0.0.1:%d/" % pa))
            self.assertEqual(links.fetch_status("http://127.0.0.1:%d/missing" % pa)[0], 404)
            with self.assertRaises(links.NotPublic):
                links.fetch_status("http://127.0.0.1:%d/go" % pa)
            self.assertEqual(hits["b"], [])                             # the redirect target never saw a request
            self.assertEqual(hits["a"], ["/", "/missing", "/go"])
        finally:
            links._OPENER = saved

    def test_a_link_cut_short_with_an_ellipsis_or_on_an_idn_host_is_checked_not_raised(self):
        import links
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                seen.append((self.headers["Host"], self.path))
                self.send_response(404 if "gone" in self.path else 200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        idn = "xn--bcher-kva.example"
        resolve = niwa.websafe.resolve
        saved = links._OPENER

        def fake_resolve(host, *a, **kw):
            self.assertEqual(host, idn)                      # the resolver only ever sees the IDNA form
            return resolve("127.0.0.1", *a, **kw)
        try:
            niwa.websafe.resolve = fake_resolve
            links._OPENER = niwa.websafe.public_opener(allow=(idn,))
            url = "http://bücher.example:%d/notes/a-long-ti…" % port
            self.assertEqual(links.fetch_status(url), (200, url))     # the note's own spelling comes back
            self.assertEqual(links.fetch_status("http://bücher.example:%d/gone/é…" % port)[0], 404)   # dead, not an error
            self.assertEqual(seen, [(idn + ":%d" % port, "/notes/a-long-ti%E2%80%A6"),
                                    (idn + ":%d" % port, "/gone/%C3%A9%E2%80%A6")])
        finally:
            niwa.websafe.resolve, links._OPENER = resolve, saved
        self.assertEqual(links.wire_url("https://example.com/a%E2%80%A6?q=é#x"), "https://example.com/a%E2%80%A6?q=%C3%A9#x")
        self.assertEqual(links.wire_url("https://example.com/a?b=c&d=e"), "https://example.com/a?b=c&d=e")
        with self.assertRaises(OSError):                                    # a host IDNA refuses: a failed check
            links.fetch_status("https://a..bücher.example/")
        sent = []

        class Response:
            headers, status = {"Content-Location": "/web/20261015000000/x"}, 200
            geturl = lambda self: ""
            __enter__ = lambda self: self
            __exit__ = lambda self, *a: None
        with mock.patch("urllib.request.urlopen", lambda req, timeout: sent.append(req.full_url) or Response()):
            links.WaybackBackend().save("https://bücher.example/a…")
        self.assertEqual(sent, ["https://web.archive.org/save/https://xn--bcher-kva.example/a%E2%80%A6"])

    def test_a_link_to_an_inside_address_is_never_probed_and_never_dead(self):
        import links
        calls = []
        checker = links.Links.__new__(links.Links)
        checker.store = type("S", (), {"link_set": lambda self, url, **f: calls.append((url, f))})()
        self.assertEqual(checker.check({"url": "http://127.0.0.1:9/", "fails": 5, "status": "live"}), "unknown")
        self.assertEqual(calls[0][1]["status"], "unknown")
        self.assertNotIn("fails", calls[0][1])

    # -- NIWA-6

    def test_the_nogon_client_never_follows_a_redirect_with_its_token(self):
        import nogon
        seen = []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(dict(self.headers))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass
        target = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Target)
        threading.Thread(target=target.serve_forever, daemon=True).start()
        self.addCleanup(target.shutdown)

        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d/steal" % target.server_address[1])
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        redirect = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=redirect.serve_forever, daemon=True).start()
        self.addCleanup(redirect.shutdown)
        tokenfile = os.path.join(TMP, "sweep-token")
        with open(tokenfile, "w") as f:
            f.write("sweep-secret-token\n")
        h = nogon.Nogon("http://127.0.0.1:%d" % redirect.server_address[1], "", token_file=tokenfile)
        status, _ = h.call("GET", "/search?q=x")
        self.assertEqual(status, 302)                                   # the redirect is the answer, not followed
        self.assertEqual(seen, [])                                      # the token never reached the other server

    # -- NIWA-8

    def test_garden_writes_hold_the_git_sync_lock(self):
        self.assertIs(niwa.writer.lock, niwa.sync.lock)

    # -- NIWA-10

    def test_a_listener_caps_its_connections_and_their_lifetime(self):
        import socket
        import socketserver
        import capped

        buffers = []

        class Hold(socketserver.BaseRequestHandler):
            def handle(self):
                buffers.append(self.request.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF))
                try:
                    self.request.recv(1)             # waits for a byte that never comes
                except OSError:
                    pass

        class Server(capped.Capped, socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True
            max_connections = 2
            lifetime = 1
        server = Server(("127.0.0.1", 0), Hold)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]
        held = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(2)]
        self.addCleanup(lambda: [c.close() for c in held])
        time.sleep(0.2)
        self.assertEqual([b for b in buffers if b > 256 << 10], [])     # a slow reader costs the system this much, not megabytes
        third = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(third.close)
        third.settimeout(3)
        self.assertEqual(third.recv(1), b"")                            # over the cap: closed at once
        held[0].settimeout(4)
        self.assertEqual(held[0].recv(1), b"")                          # still open after `lifetime`: shut down
        time.sleep(0.3)
        again = socket.create_connection(("127.0.0.1", port), timeout=5)    # the slots came back
        self.addCleanup(again.close)
        again.settimeout(0.5)
        with self.assertRaises(socket.timeout):
            again.recv(1)                                               # accepted and held, not refused


class NogonTokenTest(unittest.TestCase):
    """NIWA_NOGON_TOKEN_FILE: the owner's Nogon token goes out as X-Access-Token on every call, and to the nogon CLI
    in its environment only; unset, nothing is sent; it is never logged."""
    TOKEN = "tok-owner-1234567890"

    def setUp(self):
        import nogon
        self.nogon = nogon
        self.dir = tempfile.mkdtemp(prefix="nogon-token-", dir=TMP)
        self.seen = []
        seen = self.seen

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(dict(self.headers))
                body = b'{"documents": []}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_POST = do_GET

            def log_message(self, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.addCleanup(self.server.shutdown)

    def tokenfile(self, text=None):
        path = os.path.join(self.dir, "token")
        with open(path, "w") as f:
            f.write(self.TOKEN + "\n" if text is None else text)
        return path

    def test_header_present_on_every_call_when_set_and_absent_when_unset(self):
        h = self.nogon.Nogon(self.api, "", token_file=self.tokenfile())
        h.call("GET", "/search?q=x")
        h.add({"url": "https://a.example/", "title": "a"})
        h.delete("https://a.example/")
        self.assertEqual(len(self.seen), 3)
        for headers in self.seen:
            self.assertEqual(headers.get("X-Access-Token"), self.TOKEN)
            self.assertEqual(headers.get("Origin"), "nogon://")
        self.seen.clear()
        for h in (self.nogon.Nogon(self.api, ""), self.nogon.Nogon(self.api, "", token_file="")):
            h.call("GET", "/search?q=x")
        self.assertEqual(len(self.seen), 2)
        for headers in self.seen:
            self.assertNotIn("X-Access-Token", headers)
            self.assertEqual(headers.get("Origin"), "nogon://")

    def test_a_rotated_token_is_read_again_and_an_unreadable_file_sends_none(self):
        path = self.tokenfile()
        h = self.nogon.Nogon(self.api, "", token_file=path)
        h.call("GET", "/search?q=x")
        with open(path, "w") as f:
            f.write("rotated-token-0987654321\n")
        os.utime(path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))     # a changed mtime, however fast the test
        h.call("GET", "/search?q=x")
        os.remove(path)
        h.call("GET", "/search?q=x")
        self.assertEqual([x.get("X-Access-Token") for x in self.seen], [self.TOKEN, "rotated-token-0987654321", None])

    def test_the_cli_gets_the_token_in_its_environment_never_its_arguments(self):
        out = os.path.join(self.dir, "cli.out")
        fake = os.path.join(self.dir, "nogon")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\nprintf "%%s\\n" "$*" > "%s"\nprintf "%%s\\n" "$NOGON__APP__ACCESS_TOKEN" >> "%s"\n'
                    'echo "failed with $NOGON__APP__ACCESS_TOKEN" >&2\nexit 1\n' % (out, out))
        os.chmod(fake, 0o755)
        h = self.nogon.Nogon(self.api, "", cli=fake, token_file=self.tokenfile())
        self.assertFalse(h.index("https://a.example/"))
        with open(out) as f:
            args, env_token = f.read().splitlines()
        self.assertEqual(env_token, self.TOKEN)
        self.assertNotIn(self.TOKEN, args)
        self.assertIn("index --label konbini https://a.example/", args)
        self.assertEqual(self.nogon.TOKEN_ENV, "NOGON__APP__ACCESS_TOKEN")      # 0.20.0: the CLI is Nogon v0.22
        self.assertIn("failed with ***", h.error)                       # the CLI echoed it: it never reaches the error
        self.assertNotIn(self.TOKEN, h.error)
        unset = self.nogon.Nogon(self.api, "", cli=fake)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(self.nogon.TOKEN_ENV, None)
            unset.index("https://a.example/")
        with open(out) as f:
            self.assertEqual(f.read().splitlines()[1], "")              # unset: the CLI gets no token

    def test_the_token_is_never_logged(self):
        h = self.nogon.Nogon(self.api, "", token_file=self.tokenfile())
        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            h.search("x")
            h.add({"url": "https://a.example/", "title": "a"})
            self.server.shutdown()
            self.server.server_close()
            h.call("GET", "/search?q=x")                                # now unreachable: its error text
        self.assertIn("unreachable", h.error)
        self.assertNotIn(self.TOKEN, err.getvalue() + out.getvalue() + h.error)

    def test_a_set_token_file_with_no_token_stops_startup(self):
        code = "import niwa; print(niwa.nogon.token())"
        env = dict(os.environ, NIWA_BIND="127.0.0.1", NIWA_NOGON_URL=self.api,
                   NIWA_DB=os.path.join(self.dir, "data", "niwa.sqlite3"))
        app = os.path.join(HERE, "..", "app")

        def run(path):
            return subprocess.run([sys.executable, "-c", code], cwd=app, env=dict(env, NIWA_NOGON_TOKEN_FILE=path),
                                  capture_output=True, text=True, timeout=60)
        r = run(self.tokenfile(""))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_NOGON_TOKEN_FILE: no token", r.stderr)
        r = run(self.tokenfile())
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1]), (0, self.TOKEN), r.stderr)
        self.assertNotIn(self.TOKEN, r.stderr)                          # not in the start-up log either


class ArchiveAndNogonSaveTest(unittest.TestCase):
    """Niwa never contacts archive.org, and never indexes into Nogon, unless the settings say so."""

    def test_archive_mode(self):
        for value, want in ((None, "wayback"), ("", "wayback"), ("none", "none"), (" None ", "none"), ("wayback", "wayback"),
                            (" Wayback ", "wayback"), ("archive.org", "none")):      # wayback by default since 0.8.0
            self.assertEqual(niwa.archive_mode(value), want, value)
        self.assertEqual(niwa.ARCHIVE, "none")                       # the suite runs with NIWA_ARCHIVE=none
        self.assertEqual(niwa.links.backends, [])

    def test_flag(self):
        for value in ("1", "on", "True", " ON "):
            self.assertTrue(niwa.flag(value), value)
        for value in (None, "", "0", "off", "false", "yes"):
            self.assertFalse(niwa.flag(value), value)
        self.assertFalse(niwa.NOGON_SAVE)

    def test_nogon_is_only_looked_up_unless_save_is_on(self):
        import links

        class Store:
            def __init__(self):
                self.sets = []

            def link_set(self, url, **fields):
                self.sets.append((url, fields))

        class FakeNogon:
            def __init__(self):
                self.saved = []

            def lookup(self, url):
                return ("http://nogon/preview?id=1", "2026-09-01") if "known" in url else None

            def save(self, url):
                self.saved.append(url)
                return ("http://nogon/preview?id=2", "2026-09-30")

        def run(save, url):
            store, fake = Store(), FakeNogon()
            got = links.Links(store, None, nogon=fake, nogon_save=save).private_copy({"url": url, "status": "live"})
            return got, fake.saved, store.sets[0][1]

        got, saved, fields = run(False, "https://new.example/a")
        self.assertEqual((got, saved), (None, []))                    # off: no index call, no copy
        self.assertNotIn("private_url", fields)
        got, saved, fields = run(False, "https://known.example/a")    # a copy Nogon already has still shows
        self.assertEqual((got, saved, fields["private_backend"]), ("http://nogon/preview?id=1", [], "hister"))  # stored names stay
        got, saved, _ = run(True, "https://new.example/a")            # on: the link is indexed
        self.assertEqual((got, saved), ("http://nogon/preview?id=2", ["https://new.example/a"]))
        self.assertFalse(links.Links(Store(), None).nogon_save)      # the default is off


class EnvFileTest(unittest.TestCase):
    def test_settings_from_an_env_file(self):
        """A native install: rc.d passes --env-file and nothing else; the file sets the port,
        the bind address and the rest."""
        d = tempfile.mkdtemp()
        port = 18000 + os.getpid() % 1000
        with open(os.path.join(d, "niwa.env"), "w") as f:
            f.write("# niwa on a BSD\nNIWA_BIND=127.0.0.1\nNIWA_PORT=%d\nNIWA_AUTH=open\nNIWA_ARCHIVE=none\n"
                    "NIWA_REPO_URL=file://%s\nNIWA_REPO_DIR=%s/repo\nNIWA_DB=%s/niwa.sqlite3  # data\n" % (port, REMOTE, d, d))
        env = {"PATH": os.environ["PATH"], "HOME": d}                   # a clean environment, as under rc.d
        p = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "..", "app", "niwa.py"), "--env-file",
                              os.path.join(d, "niwa.env")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            status = None
            for _ in range(100):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port, timeout=1) as r:
                        status = json.loads(r.read())
                    break
                except OSError:
                    time.sleep(0.2)
            self.assertIsNotNone(status, "niwa didn't answer on the env file's port")
            self.assertEqual(status["auth"], "open")
            with urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=5) as r:   # open: no header needed
                self.assertEqual(r.status, 200)
        finally:
            p.terminate()
            out = p.communicate(timeout=10)[0].decode()
            shutil.rmtree(d, ignore_errors=True)
        self.assertIn("listening on 127.0.0.1: web %d" % port, out)
        self.assertIn("settings from " + os.path.join(d, "niwa.env"), out)


class HardeningTest(unittest.TestCase):
    def test_public_stream_never_names_a_login(self):
        import smallweb
        path = write_note("Notes/Sown.md", "---\ntitle: Sown\npublish: true\n---\nSown.\n")
        try:
            niwa.state.add_event("suggest", "owner@test", "api", path="Notes/Sown.md")  # no X-Agent: only the login
            text = "\n".join(t for t, _ in smallweb.stream_lines(niwa.garden, None))
            self.assertIn("suggested: Sown", text)
            self.assertNotIn("owner@test", text)                                     # gemini and gopher: never a login
            self.assertIn("owner@test", json.dumps(niwa.stream.build(niwa.garden), default=str))   # the owner's page may
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_gemini_and_gopher_serve_only_images_published_notes_show(self):
        import socket
        import smallweb
        server = smallweb.GopherServer(("127.0.0.1", 0), smallweb.gopher_handler(niwa.garden, None, "garden.test", 70))
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def gopher(selector):
            with socket.create_connection(server.server_address, timeout=5) as c:
                c.sendall(selector.encode() + b"\r\n")
                return c.recv(64)

        try:
            self.assertIsNotNone(niwa.garden.asset_path("Archive/old.png"))           # the owner's web pages still have it
            for rel in ("Archive/old.png", "Notes/lantern.png"):                       # in the vault, in no published note
                self.assertIsNone(niwa.garden.public_asset_path(rel))
                self.assertNotIn(b"PNG", gopher("/a/" + rel))
            path = write_note("Notes/Lit.md", "---\npublish: true\n---\n![[lantern.png]]\n")
            try:
                self.assertTrue(niwa.garden.public_asset_path("Notes/lantern.png"))
                self.assertIn(b"PNG", gopher("/a/Notes/lantern.png"))
                self.assertNotIn(b"PNG", gopher("/a/Archive/old.png"))
            finally:
                os.remove(path)
                niwa.garden.revision += "x"
        finally:
            server.shutdown()
            server.server_close()

    def test_gemini_and_gopher_open_with_the_webs_intro(self):
        import smallweb
        self.assertEqual(smallweb.intro_gemtext(niwa.garden), "Welcome to the garden.")      # the published Garden.md
        rows = smallweb.intro_rows(niwa.garden)
        self.assertEqual(rows, [("i", "Welcome to the garden.", "")])
        saved = niwa.garden.notes.pop("Garden.md")
        try:
            self.assertEqual(smallweb.intro_gemtext(niwa.garden), niwa.gmodern.INTRO)       # else NIWA_INTRO
            self.assertEqual(smallweb.intro_gemtext(niwa.garden), "Notes, shared as they grow.")
        finally:
            niwa.garden.notes["Garden.md"] = saved
        import socket
        server = smallweb.GopherServer(("127.0.0.1", 0), smallweb.gopher_handler(niwa.garden, None, "garden.test", 70))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(server.server_address, timeout=5) as c:
                c.sendall(b"/\r\n")
                menu = b""
                while not menu.endswith(b".\r\n"):
                    chunk = c.recv(65536)
                    if not chunk:
                        break
                    menu += chunk
            self.assertIn(b"iWelcome to the garden.\tfake", menu)
            self.assertNotIn(b"notes from the vault", menu)
        finally:
            server.shutdown()
            server.server_close()

    def test_a_note_is_data_never_code(self):
        """Raw HTML in a note never runs on its page (vaultkit's clean rendering), and every page carries the CSP."""
        path = write_note("Notes/Hostile.md", "---\ntitle: Hostile\npublish: true\n---\nHi <script>alert(1)</script>\n\n"
                          '<img src="x.png" onerror="alert(2)"> <a href="javascript:alert(3)">click</a> '
                          "[md](javascript:alert(4)) <iframe src=\"https://evil.test/\"></iframe>\n")
        try:
            status, headers, body = call("GET", "/n/Notes/Hostile", {"Tailscale-User-Login": "owner@test"})
            self.assertEqual(status, 200)
            note = body[body.index('<div class="nbody'):body.index("</article>")]
            for bad in ("<script", "onerror", "javascript:", "<iframe", "alert("):
                self.assertNotIn(bad, note.replace("alert(1)", ""), bad)
            self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
            self.assertEqual((headers["X-Content-Type-Options"], headers["Referrer-Policy"]), ("nosniff", "same-origin"))
            for page in ("/", "/stream", "/queue", "/settings", "/offline", "/search?q=x", "/nope"):
                self.assertIn("script-src 'self'", call("GET", page, {"Tailscale-User-Login": "owner@test"})[1]
                              .get("Content-Security-Policy", ""), page)
            self.assertNotIn("Content-Security-Policy", call("GET", "/api/status", {})[1])
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_task_lists(self):
        """vaultkit renders "- [ ]" / "- [x]" as disabled checkboxes; gemini and gopher say [ ] and [x] in text."""
        import smallweb
        path = write_note("Notes/Tasks.md", "---\ntitle: Tasks\npublish: true\n---\n- [ ] sand the frame\n- [x] cut paper\n")
        try:
            body = req("/n/Notes/Tasks")[1]
            self.assertIn('<li class="task"><input type="checkbox" disabled> sand the frame', body)
            self.assertIn('<li class="task"><input type="checkbox" checked disabled> cut paper', body)
            text = smallweb.to_gemtext(niwa.garden, niwa.garden.get("Notes/Tasks"))
            self.assertIn("* [ ] sand the frame\n* [x] cut paper", text)
            self.assertNotIn("<input", smallweb.to_gopher_text(text, "garden.test", 70))
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_only_web_addresses_become_copy_links(self):
        from links import web_url
        self.assertEqual(web_url("https://web.archive.org/web/1/x"), "https://web.archive.org/web/1/x")
        for bad in ("javascript:alert(1)", "data:text/html,x", "//evil.test/", "", None, "https://a b"):
            self.assertEqual(web_url(bad), "", bad)

    def test_no_inline_script_in_niwa_markup(self):
        for page in ("/", "/n/Projects/Lantern", "/stream", "/queue", "/tags", "/settings", "/offline", "/search?q=a"):
            body = req(page)[1]
            self.assertNotRegex(body, r"<script(?![^>]*\bsrc=)", page)
            self.assertNotRegex(body, r"<[^>]+\son[a-z]+=", page)

    def test_a_silent_gemini_client_holds_up_nobody(self):
        import socket
        import ssl
        import smallweb
        tmp = tempfile.mkdtemp()
        try:
            crt, key = smallweb.ensure_cert(tmp, "garden.test")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(crt, key)
            server = smallweb.TLSServer(("127.0.0.1", 0), smallweb.GeminiHandler, ctx)
            smallweb.GeminiHandler.garden = niwa.garden
            threading.Thread(target=server.serve_forever, daemon=True).start()
            client = ssl.create_default_context()
            client.check_hostname, client.verify_mode = False, ssl.CERT_NONE
            with socket.create_connection(server.server_address):                    # connects and never says hello
                time.sleep(0.2)
                with client.wrap_socket(socket.create_connection(server.server_address, timeout=5)) as c:
                    c.sendall(b"gemini://garden.test/\r\n")
                    self.assertTrue(c.recv(64).startswith(b"20 "))
            server.shutdown()
            server.server_close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        import smallweb as sw
        self.assertEqual(sw.GeminiHandler.timeout, 30)                                 # every listener lets a stalled client go
        self.assertEqual(sw.gopher_handler(niwa.garden, None, "h", 70).timeout, 30)
        self.assertEqual(niwa.make_handler("tailnet").timeout, 30)

    def test_open_mode_serves_only_known_host_names(self):
        allowed = {"localhost", "niwa.test"}
        for host in ("127.0.0.1:8080", "[::1]:8080", "192.168.1.5", "localhost:8080", "niwa.test", "NIWA.test:80"):
            self.assertTrue(niwa.host_allowed(host, allowed), host)
        for host in ("evil.test", "evil.test:8080", "localhost.evil.test", "", None, "[::1"):
            self.assertFalse(niwa.host_allowed(host, allowed), host)
        self.assertEqual(niwa.ALLOWED_HOSTS, {"localhost", "niwa.test"})               # NIWA_HOST is one of them
        self.assertEqual(niwa.allowed_hosts("Niwa.Test.:8080", " Box.LAN:8080, box.lan., [FE80::1]:80,lan.test ,"),
                         {"localhost", "niwa.test", "box.lan", "fe80::1", "lan.test"})    # case, a trailing dot, a port
        listed = niwa.allowed_hosts("", "box.lan:8080")
        for host in ("box.lan", "BOX.lan.:8080", "box.lan:9"):
            self.assertTrue(niwa.host_allowed(host, listed), host)
        self.assertFalse(niwa.host_allowed("box.lan.evil.test", listed))
        port = SERVER.server_address[1]
        niwa.AUTH = "open"
        try:
            self.assertEqual(raw("GET", "/", [("Host", "localhost:%d" % port)])[0], 200)
            self.assertEqual(raw("GET", "/")[0], 403)                                     # HTTP/1.0, no Host: as documented
            status, _, body = raw("GET", "/", [("Host", "evil.test:%d" % port)])         # a rebound name: refused
            self.assertEqual(status, 403)
            self.assertIn("NIWA_ALLOWED_HOSTS", body)
            form = b"rel=Notes%2FPaper+lanterns.md&on=1&confirm=1"
            status, _, _ = raw("POST", "/publish", [("Host", "evil.test:%d" % port), ("Origin", "http://evil.test:%d" % port),
                                                    ("Content-Length", str(len(form)))], form)
            self.assertEqual(status, 403)
        finally:
            niwa.AUTH = "tailscale"

    def test_bad_request_bodies_get_an_answer(self):
        path = write_note("Notes/Bare.md", "No frontmatter here.\n")
        try:
            status, body = req("/publish", {"rel": "Notes/Bare.md", "on": "1", "confirm": "1"})
            self.assertEqual(status, 422)                                                # vaultkit's EditError, not a dropped connection
            self.assertIn("no frontmatter", body)
        finally:
            os.remove(path)
            niwa.garden.revision += "x"
        owner = [("Tailscale-User-Login", "owner@test"), ("Content-Type", "application/json")]
        self.assertEqual(raw("POST", "/api/suggest", owner + [("Content-Length", "x")])[0], 400)
        self.assertEqual(raw("POST", "/api/suggest", owner + [("Content-Length", "-1")])[0], 400)
        big = b"x" * (2 << 20)
        self.assertEqual(raw("POST", "/api/suggest", owner + [("Content-Length", str(len(big)))], big)[0], 413)

    def test_an_oversized_body_gets_its_413(self):
        import socket
        body = b"x" * (12 << 20)         # over MAX_BODY: unread, closing would reset the connection before the 413
        head = ("POST /api/suggest HTTP/1.0\r\nTailscale-User-Login: owner@test\r\nContent-Type: application/json\r\n"
                "Content-Length: %d\r\n\r\n" % len(body)).encode()
        with socket.create_connection(("127.0.0.1", SERVER.server_address[1]), timeout=10) as c:
            sent = []

            def upload():
                try:
                    c.sendall(head + body)
                    sent.append(True)
                except OSError:          # reset: the server closed with the body unread
                    sent.append(False)
            sender = threading.Thread(target=upload)
            sender.start()
            sender.join(10)
            data = b""
            while True:
                chunk = c.recv(65536)    # ConnectionResetError here without the drain
                if not chunk:
                    break
                data += chunk
        self.assertEqual(sent, [True])
        self.assertTrue(data.startswith(b"HTTP/1.0 413"), data[:40])
        self.assertIn(b"Connection: close", data)

    def test_theme_goes_back_only_within_the_site(self):
        user = ("Tailscale-User-Login", "owner@test")
        for referer, back in (("http://h/tags", "/tags"), ("http://evil.test//evil.test/x", "/"),
                              ("http://evil.test/\\evil.test/x", "/"), ("", "/")):
            status, headers, _ = raw("GET", "/theme?set=day", [user, ("Referer", referer)])
            self.assertEqual((status, headers.get("Location")), (302, back), referer)

    def head_of(self, path, headers):
        """The raw response head as lines (a dict would hide a second Set-Cookie)."""
        import socket
        head = "".join("%s: %s\r\n" % kv for kv in headers)
        with socket.create_connection(("127.0.0.1", SERVER.server_address[1]), timeout=10) as c:
            c.sendall(("GET %s HTTP/1.0\r\n%s\r\n" % (path, head)).encode("utf-8"))
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
        return data.partition(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")

    def test_a_folded_referer_cannot_split_the_theme_redirect(self):
        user = ("Tailscale-User-Login", "owner@test")
        lines = self.head_of("/theme?set=day", [user, ("Referer", "http://h/a\r\n Set-Cookie: evil=1")])
        self.assertTrue(lines[0].startswith("HTTP/1.0 302"), lines[0])
        self.assertEqual([l for l in lines if l.lower().startswith("set-cookie:")],
                         ["Set-Cookie: theme=day; path=/; max-age=31536000"])        # one cookie, and it's ours
        location = [l for l in lines if l.startswith("Location:")]
        self.assertEqual(location, ["Location: /a%20Set-Cookie:%20evil=1"])          # a path: spaces percent-encoded, no line break, no header
        self.assertFalse([l for l in lines if l.lower().startswith("evil")])
        self.assertFalse([l for l in lines[1:] if l.startswith(" ")])                # no folded continuation line either

    def test_a_referer_with_a_space_or_non_ascii_is_percent_encoded(self):
        user = ("Tailscale-User-Login", "owner@test")
        for referer, back in (("http://h/a b/c", "/a%20b/c"), ("http://h/\u00fc/x", "/%C3%83%C2%BC/x"),
                              ("http://h/tags?q=1", "/tags")):     # the query goes, as before; the header bytes read as latin-1
            lines = self.head_of("/theme?set=night", [user, ("Referer", referer)])
            self.assertEqual([l for l in lines if l.startswith("Location:")], ["Location: " + back], referer)

    def test_a_header_value_with_a_line_break_never_reaches_the_wire(self):
        user = {"Tailscale-User-Login": "owner@test"}
        for name, value in (("X-Test", "a\r\nInjected: 1"), ("Set-Cookie", "a=b\r\nInjected: 1"), ("X-Test", "a\nInjected: 1"),
                            ("X-Test", "a\x00b")):
            with mock.patch.object(niwa, "static_file", lambda n, q: (200, "body", "text/css", [(name, value)])):
                status, headers, body = raw("GET", "/static/niwa.css", list(user.items()))
            self.assertEqual(status, 500, (name, value))
            self.assertNotIn("Injected", headers)
            self.assertNotIn("Set-Cookie", headers)
            self.assertNotIn("X-Test", headers)
            self.assertEqual(body, "internal error\n")
        status, headers, _ = raw("GET", "/static/niwa.css", list(user.items()))        # and a normal answer is as before
        self.assertEqual(status, 200)

    def test_status_keeps_addresses_and_credentials_to_the_owner(self):
        from konbini import Konbini
        self.assertEqual(niwa.redact("fatal: https://user:tok@git.test/v.git and git@git.test:v.git"),
                         "fatal: https://***@git.test/v.git and git@git.test:v.git")
        self.assertEqual(niwa.redact("https://u:p@ss@git.test/v.git"), "https://***@git.test/v.git")  # @ in the password
        self.assertEqual(niwa.redact("https://git.test/a@b and https://git.test?x=a@b"),
                         "https://git.test/a@b and https://git.test?x=a@b")                     # no userinfo: untouched
        old_board, old_error = niwa.garden.konbini, niwa.sync.error
        try:
            niwa.garden.konbini = Konbini("http://konbini.internal:8081")
            niwa.sync.error = "push failed: https://user:tok@git.test/v.git"
            anyone = json.loads(req("/api/status", user=None)[1])
            self.assertNotIn("konbini.internal", json.dumps(anyone))
            self.assertEqual(anyone["konbini"], {"on": True, "ok": True})
            self.assertEqual(anyone["nogon"], "off")
            self.assertNotIn("hister", anyone)                     # 0.20.0: no "hister" twin
            owner = json.loads(req("/api/status")[1])
            self.assertEqual(owner["konbini"]["url"], "http://konbini.internal:8081")
            for data in (anyone, owner):
                self.assertNotIn("tok", json.dumps(data))
                self.assertIn("https://***@git.test", data["error"])
        finally:
            niwa.garden.konbini, niwa.sync.error = old_board, old_error

    def test_links_follow_the_published_notes(self):
        import types
        import links as linkrot
        from state import State
        tmp = tempfile.mkdtemp()
        try:
            note = types.SimpleNamespace(rel="A.md", published=True,
                                         text="https://a.example/x?p=1&q=2 and https://b.example/y")
            garden = types.SimpleNamespace(index=lambda: None, notes={"A.md": note})
            store = State(os.path.join(tmp, "db.sqlite3"), tmp)
            links = linkrot.Links(store, garden)
            self.assertEqual(links.collect(), 2)
            store.link_set("https://a.example/x?p=1&q=2", status="dead",
                           archive_url='https://web.archive.org/web/1/x"onmouseover="x', archived_at="2026-01-01")
            html = links.annotate('<a href="https://a.example/x?p=1&amp;q=2">a</a>')   # the href as Markdown renders it
            self.assertIn('class="dead"', html)
            self.assertIn("x&quot;onmouseover=&quot;x", html)                           # escaped, never a new attribute
            note.text = "https://a.example/x?p=1&q=2"                                    # the b link left the note
            links.collect()
            self.assertEqual([r["url"] for r in links.for_note("A.md")], ["https://a.example/x?p=1&q=2"])
            self.assertEqual([r["url"] for r in store.links(linkrot.IN_USE)], ["https://a.example/x?p=1&q=2"])
            self.assertTrue(store.link("https://b.example/y"))                          # the record and its copies stay
            note.published = False                                                       # unpublished: nothing is checked
            links.collect()
            self.assertEqual(store.links(linkrot.IN_USE), [])
            self.assertEqual(links.for_note("A.md"), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def write_identity(folder, signin_owner=False):
    """An identity file (vaultkit.identity) for the tests: the owner, an agent with a token that may read and suggest,
    a person who may only read, a person with nothing, and Niwa's own service token (a konbini grant only).
    -> {name: token}."""
    from vaultkit import identity
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "session.key"), "w") as f:
        f.write("k" * 43)
    data = {"version": 1, "session_key_file": "session.key", "principals": {
        "owner": {"id": "ownerid000000001", "kind": "person", "owner": True, "tailscale": ["owner@test"],
                  "proxy": ["owner"]},
        "mcp": {"kind": "agent", "grants": {"niwa": ["read", "suggest"]}},
        "reader": {"id": "readerid00000001", "kind": "person", "tailscale": ["reader@test"],
                   "grants": {"niwa": ["read"]}},
        "nobody": {"id": "nobodyid00000001", "kind": "person", "tailscale": ["nobody@test"]},
        "niwa": {"kind": "service", "grants": {"konbini": ["read"]}}}}
    tokens = {n: identity.new_token(data, n, "test") for n in ("mcp", "niwa")}
    identity.write_file(os.path.join(folder, "identity.toml"), data)
    return tokens


def as_(path, headers, data=None, json_body=None):
    """A request with these headers only (no owner login added): (status, headers, body)."""
    body = None
    headers = dict(headers)
    if json_body is not None:
        body, headers["Content-Type"] = json.dumps(json_body).encode(), "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    r = urllib.request.Request(BASE + path, data=body, headers=headers)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(r, timeout=20) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8", "replace")


def as_raw(path, body):
    """The owner's post of these bytes as JSON: (status, headers, body)."""
    r = urllib.request.Request(BASE + path, data=body, headers={
        "Tailscale-User-Login": "owner@test", "Origin": BASE, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, dict(resp.headers), resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode()


def last_event():
    d = os.path.join(niwa.REPO, ".garden", "events")
    with open(os.path.join(d, sorted(os.listdir(d))[-1])) as f:
        return json.loads(f.read().splitlines()[-1])


class IdentityTest(unittest.TestCase):
    """Machiya's identity file (MACHIYA_IDENTITY_FILE, vaultkit.identity): who may read the garden, suggest, and tend
    it. The owner powers come from the `niwa` `publish` grant, never from Origin or a missing X-Agent."""

    @classmethod
    def setUpClass(cls):
        from vaultkit import identity
        cls.folder = os.path.join(TMP, "identity")
        cls.tokens = write_identity(cls.folder)
        cls.saved = niwa.IDENTITY
        niwa.IDENTITY = identity.Identity(os.path.join(cls.folder, "identity.toml"), "niwa")

    @classmethod
    def tearDownClass(cls):
        niwa.IDENTITY = cls.saved

    def setUp(self):
        self.note = write_note("Notes/Identity.md", "---\ntitle: Identity\n---\nA note for the identity tests.\n")

    def tearDown(self):
        os.remove(self.note)
        niwa.garden.revision += "x"

    OWNER = {"Tailscale-User-Login": "owner@test"}
    READER = {"Tailscale-User-Login": "reader@test"}

    def agent(self):
        return {"Authorization": "Bearer " + self.tokens["mcp"]}

    def origin(self, headers):
        return dict(headers, Origin="http://" + HOST)

    def test_who_gets_in(self):
        self.assertEqual(as_("/", self.OWNER)[0], 200)
        self.assertEqual(as_("/queue", self.agent())[0], 200)
        self.assertEqual(as_("/api/suggestions", self.agent())[0], 200)
        self.assertEqual(as_("/n/Notes/Identity", self.READER)[0], 200)
        st, _, body = as_("/", {"Tailscale-User-Login": "stranger@test"})
        self.assertEqual((st, body.strip()), (403, "this login has no access"))
        self.assertEqual(as_("/", {"Tailscale-User-Login": "nobody@test"})[0], 403)         # in the file, granted nothing
        self.assertEqual(as_("/", {"Authorization": "Bearer " + self.tokens["niwa"]})[0], 403)   # no niwa grant
        self.assertEqual(as_("/", {"Authorization": "Bearer mch_zzzzzz_nope"})[0], 401)
        self.assertEqual(as_("/", {"Authorization": "Bearer mch_zzzzzz_nope", **self.OWNER})[0], 401)   # never falls through
        self.assertEqual(as_("/", {})[0], 401)                                                    # no proof at all
        self.assertEqual(as_("/publish", {}, {"rel": "Notes/Identity.md", "on": "1", "confirm": "1"})[0], 401)
        self.assertEqual(as_("/api/status", {})[0], 200)                                          # still open

    def test_the_owner_publishes_and_tends(self):
        st, _, body = as_("/publish", self.origin(self.OWNER), {"rel": "Notes/Identity.md", "on": "1", "confirm": "1"})
        self.assertEqual(st, 302, body)
        self.assertTrue(niwa.garden.get("Notes/Identity").published)
        self.assertEqual((last_event()["actor"], last_event()["agent"]), ("owner", "web"))     # actor: the principal
        st, _, _ = as_("/meta", self.origin(self.OWNER), {"rel": "Notes/Identity.md", "growth": "budding"})
        self.assertEqual(st, 302)
        self.assertEqual(last_event()["type"], "garden")
        st, _, _ = as_("/dismiss", self.origin(dict(self.OWNER, **{"X-Agent": "laptop"})), {"rel": "Notes/Identity.md"})
        self.assertEqual(st, 302)
        self.assertEqual((last_event()["actor"], last_event()["agent"]), ("owner", "laptop"))  # X-Agent: a label only
        st, _, _ = as_("/publish", self.OWNER, {"rel": "Notes/Identity.md", "on": "0"})
        self.assertEqual(st, 403)                                                  # still a same-origin form post only

    def test_an_agent_suggests_but_never_tends(self):
        """The hole this closes: an admitted agent that forges a same-origin Origin and leaves out X-Agent."""
        st, _, body = as_("/api/suggest", self.agent(), json_body={"path": "Notes/Identity.md", "reason": "ready"})
        self.assertEqual(st, 201, body)
        self.assertEqual((json.loads(body)["actor"], json.loads(body)["agent"]), ("mcp", "api"))
        forged = self.origin(self.agent())
        for path, form in (("/publish", {"rel": "Notes/Identity.md", "on": "1", "confirm": "1"}),
                           ("/dismiss", {"rel": "Notes/Identity.md"}),
                           ("/meta", {"rel": "Notes/Identity.md", "growth": "evergreen"})):
            st, _, body = as_(path, forged, form)
            self.assertEqual(st, 403, path)
            self.assertIn("only the owner", body, path)
        self.assertFalse(niwa.garden.get("Notes/Identity").published)
        with open(self.note) as f:
            self.assertNotIn("growth", f.read())

    def test_a_token_is_never_recorded_as_the_web(self):
        """0.25.1: an owner's token may tend with an identity file (its grant says so), but its event never says "web"."""
        from vaultkit import identity
        niwa.IDENTITY.resolve = lambda headers, client="": identity.Result(
            identity.Principal("owner", "person", owner=True, via="token:abc"))
        self.addCleanup(delattr, niwa.IDENTITY, "resolve")
        for extra, name in (({}, "api"), ({"X-Agent": " Web"}, "api"), ({"X-Agent": "laptop"}, "laptop")):
            st, _, body = as_("/api/suggest", self.origin(extra), json_body={"path": "Notes/Identity.md"})
            self.assertEqual((st, last_event()["type"], last_event()["agent"]), (201, "suggest", name), body)
            st, _, body = as_("/dismiss", self.origin(extra), {"rel": "Notes/Identity.md"})
            self.assertEqual((st, last_event()["type"], last_event()["agent"]), (302, "unsuggest", name), body)

    def test_a_reader_only_reads(self):
        self.assertEqual(as_("/stream", self.READER)[0], 200)
        st, _, _ = as_("/api/suggest", self.origin(self.READER), json_body={"path": "Notes/Identity.md"})
        self.assertEqual(st, 403)
        st, _, _ = as_("/publish", self.origin(self.READER), {"rel": "Notes/Identity.md", "on": "1", "confirm": "1"})
        self.assertEqual(st, 403)
        self.assertFalse(niwa.garden.get("Notes/Identity").published)

    def test_the_writer_follows_the_grant(self):
        with self.assertRaises(niwa.WriteError):
            niwa.writer.set_publish("Notes/Identity.md", True, "mcp", "web", power=False)     # "web" is only a label
        with self.assertRaises(niwa.WriteError):
            niwa.writer.dismiss("Notes/Identity.md", "mcp", "web", power=False)
        with self.assertRaises(niwa.WriteError):
            niwa.writer.set_garden_meta("Notes/Identity.md", {"growth": "budding"}, "mcp", "web", power=False)
        with self.assertRaises(niwa.WriteError):
            niwa.writer.set_publish("Notes/Identity.md", True, "x", "bot")                       # no file: the label
        self.assertFalse(niwa.garden.get("Notes/Identity").published)

    def test_the_full_status_is_the_owners(self):
        from konbini import Konbini
        old = niwa.garden.konbini
        try:
            niwa.garden.konbini = Konbini("http://konbini.internal:8081")
            self.assertIn("url", json.loads(as_("/api/status", self.OWNER)[2])["konbini"])
            for headers in (self.agent(), self.READER, {}, {"Authorization": "Bearer mch_zzzzzz_nope"}):
                st, _, body = as_("/api/status", headers)
                self.assertEqual(st, 200)
                self.assertNotIn("konbini.internal", body)
        finally:
            niwa.garden.konbini = old

    def test_sessions_renewed_cleared_and_same_origin(self):
        from vaultkit import identity
        ident = identity.Identity(os.path.join(self.folder, "identity.toml"), "niwa", signin=True, secure=False)
        saved, niwa.IDENTITY = niwa.IDENTITY, ident
        real = identity.now
        try:
            config, key = ident.current()
            identity.now = lambda: real() - 2 * 86400                    # a session from two days ago: renewed on use
            cookie = ident.issue(config, key, "owner").split(";")[0]
            identity.now = real
            st, headers, _ = as_("/", {"Cookie": cookie})
            self.assertEqual(st, 200)
            self.assertIn("machiya_session=", headers["Set-Cookie"])
            self.assertNotEqual(headers["Set-Cookie"].split(";")[0], cookie)
            st, headers, _ = as_("/", {"Cookie": "machiya_session=bogus"})
            self.assertEqual(st, 401)
            self.assertIn("Max-Age=0", headers["Set-Cookie"])                    # a bad one cleared
            st, headers, _ = as_("/api/status", {"Cookie": "machiya_session=bogus"})
            self.assertEqual(st, 200)
            self.assertIn("Max-Age=0", headers["Set-Cookie"])                    # on every response
            st, _, _ = as_("/api/suggest", {"Cookie": cookie, "Origin": "http://evil.test"},
                           json_body={"path": "Notes/Identity.md"})
            self.assertEqual(st, 403)                                             # a cookie needs a same-origin post
            st, _, body = as_("/api/suggest", {"Cookie": cookie, "Origin": "http://" + HOST},
                              json_body={"path": "Notes/Identity.md"})
            self.assertEqual(st, 201, body)
        finally:
            identity.now = real
            niwa.IDENTITY = saved

    def test_header_mode_needs_the_identity_file(self):
        with self.assertRaises(SystemExit):
            niwa.auth_mode("header")
        self.assertEqual(niwa.auth_mode("header", "/etc/machiya/identity.toml"), "header")

    def test_proxy_header(self):
        from vaultkit import identity
        saved = niwa.IDENTITY
        niwa.IDENTITY = identity.Identity(os.path.join(self.folder, "identity.toml"), "niwa", auth="header",
                                          header="Remote-User")
        try:
            self.assertEqual(as_("/", {"Remote-User": "owner"})[0], 200)
            self.assertEqual(as_("/", {"Remote-User": "mallory"})[0], 403)
            self.assertEqual(as_("/", self.OWNER)[0], 401)                     # Tailscale's header means nothing here
            with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("192.0.2.10")):
                self.assertEqual(as_("/", {"Remote-User": "owner"})[0], 401)   # not from the proxy: anonymous
            with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("192.0.2.10,127.0.0.1")):
                self.assertEqual(as_("/", {"Remote-User": "owner"})[0], 200)
        finally:
            niwa.IDENTITY = saved

    def test_identity_settings_at_start(self):
        """With an identity file a header mode refuses a public bind unless NIWA_TRUSTED_PROXIES names the proxy."""
        code = "import niwa; print(niwa.IDENTITY.auth, niwa.IDENTITY.room)"
        env = dict(os.environ, MACHIYA_IDENTITY_FILE=os.path.join(self.folder, "identity.toml"),
                   NIWA_DB=os.path.join(TMP, "identity-start", "niwa.sqlite3"))
        app = os.path.join(HERE, "..", "app")

        def run(**extra):
            return subprocess.run([sys.executable, "-c", code], cwd=app, env=dict(env, **extra), capture_output=True,
                                  text=True, timeout=60)
        r = run(NIWA_BIND="0.0.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)
        self.assertIn("127.0.0.1", r.stderr)
        r = run(NIWA_BIND="127.0.0.1")
        self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, "tailscale niwa"), r.stderr)
        r = run(NIWA_BIND="0.0.0.0", NIWA_BIND_BEHIND_PROXY="1")              # the flag can't tell the proxy from a neighbor
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)
        r = run(NIWA_BIND="0.0.0.0", NIWA_TRUSTED_PROXIES="192.0.2.10/32")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(NIWA_BIND="127.0.0.1", NIWA_AUTH="header")                     # header mode names its header
        self.assertNotEqual(r.returncode, 0)
        r = run(NIWA_BIND="127.0.0.1", NIWA_AUTH="header", NIWA_AUTH_HEADER="Remote-User")
        self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, "header niwa"), r.stderr)
        r = run(NIWA_BIND="127.0.0.1", MACHIYA_IDENTITY_FILE=os.path.join(TMP, "no-such.toml"))
        self.assertNotEqual(r.returncode, 0)                                  # a missing file refuses to start

    def test_without_the_file_the_old_gate(self):
        self.assertIsNone(self.saved)                                          # the suite runs without one
        current, niwa.IDENTITY = niwa.IDENTITY, None
        try:
            self.assertEqual(req("/")[0], 200)
            self.assertEqual(req("/", user="guest@test")[0], 403)
            bogus = {"Tailscale-User-Login": "owner@test", "Authorization": "Bearer mch_zzzzzz_nope"}
            self.assertEqual(as_("/", bogus)[0], 200)                         # a token means nothing without the file
            self.assertNotIn("Set-Cookie", as_("/", bogus)[1])
        finally:
            niwa.IDENTITY = current


def prefs_rows(uid):
    """What prefs.sqlite3 holds for one principal id."""
    import sqlite3
    with sqlite3.connect(niwa.PREFS_DB) as db:
        return dict(db.execute("SELECT key, value FROM prefs WHERE principal = ?", (uid,)).fetchall())


def call(method, path, headers, body=None, ctype=None):
    """Any method with exactly these headers (plus urllib's Host): (status, headers, body)."""
    headers = dict(headers)
    if ctype:
        headers["Content-Type"] = ctype
    r = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(r, timeout=20) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8", "replace")


class SigninTest(unittest.TestCase):
    """The built-in sign-in, Shiori pairing and per-user preferences (vaultkit.signin, NIWA_SIGNIN=1), over plain
    http as the tests serve it: NIWA_PUBLIC_URL (niwa.ORIGINS) names the test server's origin."""

    @classmethod
    def setUpClass(cls):
        import tomllib
        from vaultkit import identity
        cls.folder = os.path.join(TMP, "signin")
        cls.tokens = write_identity(cls.folder)
        cls.file = os.path.join(cls.folder, "identity.toml")
        with open(cls.file, "rb") as f:
            data = tomllib.load(f)
        data["principals"]["owner"]["password"] = identity.hash_password("owner pass")
        data["principals"]["reader"]["password"] = identity.hash_password("reader pass")
        cls.code, cls.device = identity.new_pairing(data, "reader", "iPhone")
        identity.write_file(cls.file, data)
        cls.saved = (niwa.IDENTITY, niwa.ORIGINS)

    def setUp(self):
        from vaultkit import identity
        niwa.IDENTITY = identity.Identity(self.file, "niwa", signin=True, secure=False)   # a fresh throttle each test
        niwa.ORIGINS = ("http://" + HOST,)

    def tearDown(self):
        niwa.IDENTITY, niwa.ORIGINS = self.saved

    ME = "http://" + HOST

    def sign_in(self, name="owner", password="owner pass", origin=ME, nxt="/stream"):
        form = urllib.parse.urlencode({"name": name, "password": password, "next": nxt}).encode()
        return call("POST", "/signin", {"Origin": origin} if origin else {}, form,
                    "application/x-www-form-urlencoded")

    def cookie(self):
        st, headers, body = self.sign_in()
        self.assertEqual(st, 303, body)
        return headers["Set-Cookie"].split(";")[0]

    def test_the_full_flow(self):
        st, headers, body = call("GET", "/", {"Accept": "text/html"})                 # a browser with no session
        self.assertEqual(st, 401)
        self.assertIn('href="/signin?next=%2F"', body)
        self.assertNotIn("published", body)                                          # nothing of the garden on it
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Frame-Options"], "DENY")                         # signin.PAGE_HEADERS
        self.assertIn("script-src 'self'", ";".join(headers.get_all("Content-Security-Policy")))
        self.assertIn("<title>Sign In - Niwa</title>", body)
        self.assertNotIn('class="rooms"', body)                                      # no Rooms switcher
        self.assertNotIn("/settings", body)
        self.assertEqual(call("GET", "/", {})[0], 401)                               # an API client: plain 401
        self.assertNotIn("/signin", call("GET", "/api/suggestions", {"Accept": "text/html"})[2])
        st, headers, body = call("GET", "/signin?next=/stream", {})
        self.assertEqual(st, 200)
        self.assertIn('name="password"', body)
        self.assertIn('value="/stream"', body)
        self.assertEqual((headers["Cache-Control"], headers["X-Frame-Options"]), ("no-store", "DENY"))
        st, headers, body = self.sign_in(password="wrong")
        self.assertEqual(st, 401)
        self.assertIn("Wrong name or password.", body)
        self.assertNotIn("Set-Cookie", headers)
        st, headers, _ = self.sign_in()
        self.assertEqual((st, headers["Location"]), (303, "/stream"))
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertTrue(cookie.startswith("machiya_session="))
        self.assertNotIn("Secure", headers["Set-Cookie"])                            # plain http: a Secure cookie is lost
        self.assertEqual(call("GET", "/stream", {"Cookie": cookie})[0], 200)
        st, headers, body = call("GET", "/settings", {"Cookie": cookie})
        self.assertIn("Signed in as owner", body)
        self.assertIn('action="/signout"', body)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("/signout", call("GET", "/settings", {"Tailscale-User-Login": "owner@test"})[2])
        st, headers, _ = call("POST", "/signout", {"Cookie": cookie, "Origin": self.ME}, b"",
                              "application/x-www-form-urlencoded")
        self.assertEqual((st, headers["Location"]), (303, "/"))
        self.assertIn("Max-Age=0", headers["Set-Cookie"])

    def test_cross_site_posts_are_refused(self):
        self.assertEqual(self.sign_in(origin="http://evil.test")[0], 403)
        self.assertEqual(self.sign_in(origin=None)[0], 403)                         # neither Origin nor Referer
        self.assertEqual(self.sign_in(nxt="//evil.test/")[1]["Location"], "/")       # next stays on the site
        cookie = self.cookie()
        st, _, _ = call("POST", "/signout", {"Cookie": cookie, "Origin": "http://evil.test"}, b"",
                        "application/x-www-form-urlencoded")
        self.assertEqual(st, 403)

    def test_plain_http_needs_the_public_url(self):
        niwa.ORIGINS = ()               # NIWA_PUBLIC_URL unset over plain http: Host and Origin prove nothing
        st, headers, body = self.sign_in()
        self.assertEqual(st, 403, body)
        self.assertNotIn("Set-Cookie", headers)
        niwa.ORIGINS = ("http://" + HOST,)
        self.assertEqual(self.sign_in()[0], 303)

    def test_bodies_and_hosts(self):
        big = urllib.parse.urlencode({"name": "owner", "password": "x" * 5000}).encode()
        st, headers, _ = call("POST", "/signin", {"Origin": self.ME}, big, "application/x-www-form-urlencoded")
        self.assertEqual(st, 413)
        self.assertEqual(headers["Connection"], "close")
        st, _, body = call("POST", "/api/pair", {}, b"{" + b" " * 2000 + b"}", "application/json")
        self.assertEqual((st, json.loads(body)), (413, {"error": "request body too large"}))
        niwa.AUTH = "open"
        try:            # the open-mode Host check comes first
            port = SERVER.server_address[1]
            form = b"name=owner&password=owner+pass"
            st, _, _ = raw("POST", "/signin", [("Host", "evil.test:%d" % port), ("Origin", "http://evil.test:%d" % port),
                                               ("Content-Type", "application/x-www-form-urlencoded"),
                                               ("Content-Length", str(len(form)))], form)
            self.assertEqual(st, 403)
            self.assertEqual(raw("GET", "/signin", [("Host", "evil.test:%d" % port)])[0], 403)
        finally:
            niwa.AUTH = "tailscale"

    def test_pairing_gives_a_working_token(self):
        st, _, body = call("POST", "/api/pair", {}, json.dumps({"code": "AAAA-BBBB", "device": "iPhone"}).encode(),
                           "application/json")
        self.assertEqual(st, 401, body)
        st, _, body = call("POST", "/api/pair", {}, json.dumps({"code": self.code, "device": "iPhone"}).encode(),
                           "application/json")
        self.assertEqual(st, 200, body)
        answer = json.loads(body)
        self.assertEqual(answer["principal"], "reader")
        self.assertTrue(answer["token"].startswith("mcd_"))
        device = {"Authorization": "Bearer " + answer["token"]}
        self.assertEqual(call("GET", "/stream", device)[0], 200)
        st, _, _ = call("POST", "/publish", dict(device, Origin=self.ME), b"rel=Notes%2FPaper+lanterns.md&on=1",
                        "application/x-www-form-urlencoded")
        self.assertEqual(st, 403)                                                    # a reader's device only reads

    def test_prefs(self):
        cookie = self.cookie()
        put = json.dumps({"prefs": {"theme": "night", "niwa.link_previews": "off"}}).encode()
        st, _, _ = call("PUT", "/api/prefs", {"Cookie": cookie}, put, "application/json")
        self.assertEqual(st, 403)                                                    # a cookie needs same-origin
        st, _, _ = call("PUT", "/api/prefs", {"Cookie": cookie, "Origin": "http://evil.test"}, put, "application/json")
        self.assertEqual(st, 403)
        st, headers, body = call("PUT", "/api/prefs", {"Cookie": cookie, "Origin": self.ME}, put, "application/json")
        data = json.loads(body)                           # the contract's answer: v, rev, prefs, updated (prefs.md)
        self.assertEqual((st, data["prefs"]), (200, {"niwa.link_previews": "off", "theme": "night"}))
        self.assertEqual((data["v"], type(data["rev"]), sorted(data["updated"])), (1, int, ["niwa.link_previews", "theme"]))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["ETag"], '"%d"' % data["rev"])
        self.assertEqual(json.loads(call("GET", "/api/prefs", {"Cookie": cookie})[2])["prefs"],
                         {"niwa.link_previews": "off", "theme": "night"})
        st, _, _ = call("GET", "/api/prefs", {"Cookie": cookie, "If-None-Match": headers["ETag"]})
        self.assertEqual(st, 304)
        agent = {"Authorization": "Bearer " + self.tokens["mcp"]}
        self.assertEqual(json.loads(call("GET", "/api/prefs", agent)[2])["prefs"], {})   # each principal its own
        st, _, body = call("PUT", "/api/prefs", agent, json.dumps({"prefs": {"theme": "day"}}).encode(),
                           "application/json")
        self.assertEqual((st, json.loads(body)["prefs"]), (200, {"theme": "day"}))       # a token: no Origin needed
        self.assertEqual(json.loads(call("GET", "/api/prefs", {"Cookie": cookie})[2])["prefs"]["theme"], "night")
        st, _, _ = call("PUT", "/api/prefs", {"Tailscale-User-Login": "reader@test"},
                        json.dumps({"prefs": {"theme": "day"}}).encode(), "application/json")
        self.assertEqual(st, 403)                       # a Tailscale login rides along like a cookie: same-origin
        st, _, body = call("PUT", "/api/prefs", {"Cookie": cookie, "Origin": self.ME},
                           json.dumps({"prefs": {"theme": None}}).encode(), "application/json")
        self.assertEqual(json.loads(body)["prefs"], {"niwa.link_previews": "off"})          # null removes
        st, _, body = call("PUT", "/api/prefs", {"Cookie": cookie, "Origin": self.ME},
                           json.dumps({"prefs": {"garden.view": "list"}}).encode(), "application/json")
        self.assertEqual(st, 400)                                                            # only the schema's keys
        self.assertEqual(call("GET", "/api/prefs", {})[0], 401)
        self.assertEqual(call("GET", "/api/prefs", {"Tailscale-User-Login": "nobody@test"})[0], 403)   # no niwa read
        self.assertEqual(call("GET", "/api/prefs", {"Authorization": "Bearer " + self.tokens["niwa"]})[0], 403)
        self.assertEqual(niwa.PREFS_DB, os.path.join(os.path.dirname(niwa.DB), "prefs.sqlite3"))
        self.assertEqual(os.stat(niwa.PREFS_DB).st_mode & 0o777, 0o600)

    def test_prefs_without_an_identity_file(self):
        """No identity file: the old gate decides who gets in, identity.ambient whose preferences these are (the
        Tailscale login, hashed), and every page asks machiya.js to sync with /api/prefs."""
        from vaultkit import identity
        niwa.IDENTITY = None
        self.addCleanup(setattr, niwa, "SECURE", niwa.SECURE)
        niwa.SECURE = False                                     # NIWA_PUBLIC_URL=http://…, as the tests serve it
        owner = {"Tailscale-User-Login": "owner@test"}
        put = json.dumps({"prefs": {"theme": "day"}}).encode()
        self.assertEqual(call("PUT", "/api/prefs", owner, put, "application/json")[0], 403)          # same-origin
        st, headers, body = call("PUT", "/api/prefs", dict(owner, Origin=self.ME), put, "application/json")
        self.assertEqual((st, json.loads(body)["prefs"]), (200, {"theme": "day"}))
        self.assertEqual(json.loads(call("GET", "/api/prefs", owner)[2])["prefs"], {"theme": "day"})
        self.assertEqual(call("GET", "/api/prefs", {"Tailscale-User-Login": "guest@test"})[0], 403)   # the old gate
        self.assertEqual(prefs_rows(identity.tailscale_uid("owner@test")), {"theme": "day"})
        for page in ("/", "/n/MOC/Crafts", "/settings", "/nope"):
            self.assertIn('<meta name="machiya-prefs" content="/api/prefs">', call("GET", page, owner)[2], page)
        self.assertIn("Saved for you in Niwa", call("GET", "/settings", owner)[2])      # Niwa's own store: state "room"
        self.assertNotIn('class="iconbtn who"', call("GET", "/", owner)[2])         # nobody signed in by name

    def test_open_mode_over_plain_http(self):
        """NIWA_AUTH=open on localhost without NIWA_PUBLIC_URL: the request's own (allowed) Host is the origin, so a
        prefs PUT from the settings page works over http; a page on another name never gets past the Host check."""
        saved = (niwa.AUTH, niwa.ORIGINS, niwa.IDENTITY)
        niwa.AUTH, niwa.ORIGINS, niwa.IDENTITY = "open", (), None
        port = SERVER.server_address[1]
        put = json.dumps({"prefs": {"theme": "night"}}).encode()

        def put_as(host, origin):
            return raw("PUT", "/api/prefs", [("Host", host), ("Origin", origin), ("Content-Type", "application/json"),
                                             ("Content-Length", str(len(put)))], put)
        try:
            st, _, body = put_as("localhost:%d" % port, "http://localhost:%d" % port)
            self.assertEqual((st, json.loads(body)["prefs"]), (200, {"theme": "night"}))
            self.assertEqual(put_as("localhost:%d" % port, "http://evil.test")[0], 403)
            self.assertEqual(put_as("evil.test:%d" % port, "http://evil.test:%d" % port)[0], 403)
            niwa.AUTH = "tailscale"                     # only open mode borrows the Host
            self.assertEqual(niwa.make_handler("t").origins(type("H", (), {"headers": {"Host": "localhost"}})()), ())
        finally:
            niwa.AUTH, niwa.ORIGINS, niwa.IDENTITY = saved

    def test_signed_in_pages_name_the_person(self):
        cookie = self.cookie()
        body = call("GET", "/", {"Cookie": cookie})[2]
        self.assertIn('<meta name="machiya-prefs" content="/api/prefs">', body)
        self.assertIn('class="iconbtn who" href="/settings" title="Signed in as owner"', body)   # vaultkit 0.42.1: Settings at its top
        settings = call("GET", "/settings", {"Cookie": cookie})[2]
        self.assertIn('<h2 id="account">Account</h2>', settings)
        st, headers, body = call("GET", "/", {"Accept": "text/html"})              # the 401 page: nobody to sync
        self.assertEqual(st, 401)
        self.assertNotIn("machiya-prefs", body)

    def test_the_sign_in_page_has_its_stylesheet(self):
        """A signed-out browser loads the shared UI the sign-in page needs, and nothing of Niwa's own."""
        self.assertEqual(call("GET", "/static/machiya.css", {})[0], 200)
        for path in ("/static/niwa.css", "/static/niwa.js", "/"):
            self.assertEqual(call("GET", path, {})[0], 401, path)

    def test_signin_off_and_no_identity_file(self):
        from vaultkit import identity
        niwa.IDENTITY = identity.Identity(self.file, "niwa")                         # NIWA_SIGNIN unset
        self.assertEqual(call("GET", "/signin", {})[0], 404)
        self.assertEqual(self.sign_in()[0], 404)
        st, _, body = call("GET", "/", {"Accept": "text/html"})
        self.assertEqual(st, 401)
        self.assertNotIn("/signin", body)                                            # no link to a sign-in that's off
        self.assertIn("Who Are You?", body)
        niwa.IDENTITY = None                                                          # no identity file: no new routes
        owner = {"Tailscale-User-Login": "owner@test", "Origin": self.ME}
        self.assertEqual(call("GET", "/signin", owner)[0], 404)
        for path in ("/signin", "/signout"):
            self.assertEqual(call("POST", path, owner, b"name=owner", "application/x-www-form-urlencoded")[0], 404, path)
        self.assertEqual(call("POST", "/api/pair", owner, b"{}", "application/json")[0], 404)
        self.assertEqual(call("GET", "/signin", {})[0], 403)                          # the old gate first, as before
        self.assertNotIn("/signout", call("GET", "/settings", owner)[2])


class PublicUrlTest(unittest.TestCase):
    """NIWA_PUBLIC_URL: Niwa's web address, an origin with no path (Kura's KURA_PUBLIC_URL rules)."""

    def test_an_origin_only(self):
        self.assertEqual(niwa.public_url(None), "")
        self.assertEqual(niwa.public_url(" "), "")
        for good, want in (("https://niwa.example", "https://niwa.example"),
                           ("https://niwa.example/", "https://niwa.example"),
                           ("http://192.168.1.5:8080", "http://192.168.1.5:8080"),
                           ("http://[::1]:8080", "http://[::1]:8080")):
            self.assertEqual(niwa.public_url(good), want, good)
        for bad in ("niwa.example", "https://niwa.example/garden", "https://niwa.example?x=1", "https://niwa.example#a",
                    "ftp://niwa.example", "https://user:pw@niwa.example", "https://niwa.example:99999",
                    "https://niwa.example:x", "https://"):
            with self.assertRaises(SystemExit, msg=bad):
                niwa.public_url(bad)

    def test_its_host_is_served_in_open_mode(self):
        self.assertEqual(niwa.allowed_hosts("", "", "http://Box.LAN:8080"), {"localhost", "box.lan"})
        self.assertEqual(niwa.allowed_hosts("niwa.test", "", ""), {"localhost", "niwa.test"})

    def test_plain_http_turns_secure_off(self):
        folder = os.path.join(TMP, "public-url")
        write_identity(folder)
        code = "import niwa; print('|'.join(map(str, (niwa.PUBLIC_URL, niwa.IDENTITY.secure, sorted(niwa.ALLOWED_HOSTS)))))"
        env = dict(os.environ, MACHIYA_IDENTITY_FILE=os.path.join(folder, "identity.toml"), NIWA_BIND="127.0.0.1",
                   NIWA_DB=os.path.join(folder, "data", "niwa.sqlite3"))
        app = os.path.join(HERE, "..", "app")

        def run(value):
            return subprocess.run([sys.executable, "-c", code], cwd=app, env=dict(env, NIWA_PUBLIC_URL=value),
                                  capture_output=True, text=True, timeout=60)
        for value, want in (("", "|True|['localhost', 'niwa.test']"),           # unset: https, as before
                            ("https://garden.example", "https://garden.example|True|"
                                                       "['garden.example', 'localhost', 'niwa.test']"),
                            ("HTTP://box.lan:8080", "HTTP://box.lan:8080|False|['box.lan', 'localhost', 'niwa.test']")):
            r = run(value)
            self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, want), r.stderr)
        r = run("https://garden.example/niwa")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_PUBLIC_URL must be an origin", r.stderr)


class KonbiniTokenTest(unittest.TestCase):
    """Niwa -> Konbini with Niwa's service token (NIWA_KONBINI_TOKEN_FILE), so Konbini knows the caller is Niwa."""

    def capture(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        seen = []

        class Board(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                if self.path == "/elsewhere":
                    self.send_response(302)
                    self.send_header("Location", "/api/cards")
                    self.end_headers()
                    return
                body = json.dumps({"cards": [{"path": "Projects/Lantern.md", "slug": "lantern"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Board)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d" % server.server_address[1], seen

    def test_the_token_is_sent(self):
        from konbini import Konbini
        url, seen = self.capture()
        self.assertIn("Projects/Lantern.md", Konbini(url, token="mch_abcd_secret").cards_by_path())
        headers = {k.lower(): v for k, v in seen[-1][1].items()}
        self.assertEqual((headers["authorization"], headers["x-agent"]), ("Bearer mch_abcd_secret", "niwa"))
        Konbini(url).cards_by_path()                                           # without it, as before
        self.assertNotIn("authorization", {k.lower() for k in seen[-1][1]})

    def test_the_token_never_follows_a_redirect_or_shows(self):
        from konbini import Konbini
        url, seen = self.capture()
        board = Konbini(url, token="mch_abcd_secret")
        self.assertIsNone(board.get("/elsewhere"))
        self.assertEqual([p for p, _ in seen], ["/elsewhere"])
        self.assertNotIn("secret", json.dumps(board.status()) + board.error)

    def test_the_token_file(self):
        self.assertEqual(niwa.konbini_token(""), "")
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "konbini.token")
            with open(path, "w") as f:
                f.write("mch_abcd_secret\n")
            self.assertEqual(niwa.konbini_token(path), "mch_abcd_secret")
            with open(path, "w") as f:
                f.write("")
            with self.assertRaises(SystemExit):
                niwa.konbini_token(path)                                       # set but empty: refuse to start
            with self.assertRaises(SystemExit):
                niwa.konbini_token(os.path.join(d, "missing"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class WriteTest(unittest.TestCase):
    def sync(self):
        niwa.sync.commit()
        self.assertTrue(niwa.sync.pull())
        niwa.sync.push()
        self.assertEqual(niwa.sync.ahead(), 0)

    def put_back(self):
        """Paper lanterns as the desk and landing tests expect it (unpublished, the default stage), pushed: the garden is
        shared, and pytest runs this class before theirs, unittest after."""
        req("/meta", {"rel": "Notes/Paper lanterns.md", "growth": "", "confidence": ""})
        req("/publish", {"rel": "Notes/Paper lanterns.md", "on": "0"})
        self.sync()
        niwa.garden.index()                                                # the pulled revision, as a page would see it
        self.assertFalse(niwa.garden.get("Notes/Paper lanterns").published)

    def test_publish_meta_and_push(self):
        self.addCleanup(self.put_back)
        status, _ = req("/publish", {"rel": "Notes/Paper lanterns.md", "on": "1", "confirm": "1"})
        self.assertEqual(status, 302)
        self.assertTrue(niwa.garden.get("Notes/Paper lanterns").published)       # visible before the commit
        status, _ = req("/meta", {"rel": "Notes/Paper lanterns.md", "growth": "evergreen", "confidence": "likely",
                                  "garden_pin": ""})
        self.assertEqual(status, 302)
        self.sync()
        text = remote_file("personal/Notes/Paper lanterns.md")
        self.assertIn("publish: true", text)
        self.assertIn("growth: evergreen", text)
        self.assertTrue(text.endswith("Bamboo frames.\n"))                        # body untouched
        log = subprocess.run(["git", "--git-dir", REMOTE, "log", "-1", "--format=%an|%s"], capture_output=True, text=True).stdout
        self.assertTrue(log.startswith("garden|garden: ") and "publish Paper lanterns" in log and "garden Paper lanterns" in log, log)
        events = [json.loads(l) for l in remote_file(".garden/events/" + sorted(
            os.listdir(os.path.join(niwa.REPO, ".garden", "events")))[-1]).splitlines()]
        self.assertEqual([e["type"] for e in events][-2:], ["publish", "garden"])
        self.assertIn(".garden/events/*.jsonl merge=union", remote_file(".gitattributes"))
        _, body = req("/stream")
        self.assertIn("Paper lanterns", body)                                      # planted shows in the stream

    def edited(self, data, path="/publish", **form):
        """A note with these bytes after one owner write: (status, page, the bytes)."""
        full = os.path.join(niwa.garden.root, "Notes", "Bytes.md")
        with open(full, "wb") as f:
            f.write(data)
        niwa.garden.revision += "x"
        try:
            status, body = req(path, dict(form, rel="Notes/Bytes.md"))
            with open(full, "rb") as f:
                return status, body, f.read()
        finally:
            os.remove(full)
            niwa.garden.revision += "x"
            niwa.sync.commit()

    def test_an_edit_keeps_every_other_byte(self):
        """0.25.1: line ends too, whatever they are; the new line takes those of the line it replaces, or the first."""
        on, meta = dict(on="1", confirm="1"), dict(path="/meta", growth="budding")
        for before, form, after in (
                (b"---\r\ntitle: A\r\n---\r\none\r\ntwo\r\n", on, b"---\r\ntitle: A\r\npublish: true\r\n---\r\none\r\ntwo\r\n"),
                (b"---\r\npublish: false\r\ntitle: A\r\n---\r\none\ntwo\r\n", on,
                 b"---\r\npublish: true\r\ntitle: A\r\n---\r\none\ntwo\r\n"),
                (b"---\ntitle: A\ngrowth:\n  seedling\r\n---  \n\r\nmixed\r\n\n  no end", meta,
                 b"---\ntitle: A\ngrowth: budding\n---  \n\r\nmixed\r\n\n  no end"),
                (b"---\r\ntitle: A\r\ngrowth: seedling\r\n---\r\nx\x0b\xc2\x85\xe2\x80\xa8y", dict(path="/meta", growth=""),
                 b"---\r\ntitle: A\r\n---\r\nx\x0b\xc2\x85\xe2\x80\xa8y"),
                (b"---\n\n---\nx\n", on, b"---\n\npublish: true\n---\nx\n"),
                (b"---\ngrowth: budding\n---\nx\n", dict(path="/meta", growth=""), b"---\n\n---\nx\n"),
                (b"---\ntitle: A\n---", on, b"---\ntitle: A\npublish: true\n---"),
                ("---\ntitle: \u753a\u5bb6\n---\n\u5ead\n".encode(), on, "---\ntitle: \u753a\u5bb6\npublish: true\n---\n\u5ead\n".encode())):
            status, _, now = self.edited(before, **form)
            self.assertEqual((status, now), (302, after))

    def test_an_edit_that_doesnt_take_writes_nothing_and_says_what_to_fix(self):
        """0.25.1: what is written is read back first; a key given twice, or written in a way the edit can't follow, is
        the owner's to fix, never a "done" with the note still public."""
        events = len(niwa.state.load_events())
        off, on = dict(on="0"), dict(on="1", confirm="1")
        for front, form, why in (
                (b"title: A\npublish: true\npublish: true\n", off, "has 2 publish lines (line 3, line 4)"),
                (b"publish: true\ntitle: A\n\"publish\": true\n", off, "has 2 publish lines (line 2, line 4)"),
                (b"title: A\ngrowth: budding\ngrowth: seedling\n", dict(path="/meta", growth="evergreen"), "has 2 growth lines"),
                (b"{title: A, publish: true}\n", off, "keys to edit|it isn&#x27;t one key a line|can&#x27;t set publish"),
                (b"title: A\npublish: &a true\nx: *a\n", on, "aliases")):
            data = b"---\r\n" + front + b"---\nBody.\n"
            status, body, now = self.edited(data, **form)
            self.assertIn(status, (409, 422), front)
            self.assertIn("Not Saved", body)
            self.assertTrue(any(w in body for w in why.split("|")), body)
            self.assertEqual(now, data)
        self.assertEqual(len(niwa.state.load_events()), events)
        for line in (b'"publish": true', b"publish : true"):                      # vaultkit 0.44 finds these as YAML does
            status, _, now = self.edited(b"---\r\ntitle: A\r\n" + line + b"\r\n---\r\nBody.\n", **off)
            self.assertEqual((status, now), (302, b"---\r\ntitle: A\r\npublish: false\r\n---\r\nBody.\n"))
        text = b"---\ntitle: \"A\n  publish: false\n  b\"\n"                           # and never one inside a title
        status, _, now = self.edited(text + b"---\nBody.\n", **on)
        self.assertEqual((status, now), (302, text + b"publish: true\n---\nBody.\n"))
        # an acknowledgement isn't kept either
        data = b"---\ntitle: A\npublish: true\npublish: true\n---\nAt 192.168.1.20.\n"
        full = os.path.join(niwa.garden.root, "Notes", "Bytes.md")
        with open(full, "wb") as f:
            f.write(data)
        self.addCleanup(lambda: (os.remove(full), setattr(niwa.garden, "revision", niwa.garden.revision + "x")))
        niwa.garden.revision += "x"
        ack = niwa.garden.hold_digest(niwa.garden.get("Notes/Bytes"))
        self.assertEqual(req("/publish", dict(on, rel="Notes/Bytes.md", ack=ack))[0], 409)
        self.assertNotIn("Notes/Bytes.md", niwa.state.acks())

    def test_a_note_that_isnt_utf_8_gets_an_answer_and_can_be_unpublished(self):
        latin = b"---\ntitle: Cafe\npublish: true\n---\ncaf\xe9\r\n"
        for form in (dict(on="1", confirm="1"), dict(path="/meta", growth="budding")):
            status, body, now = self.edited(latin, **form)
            self.assertEqual((status, now), (422, latin))
            self.assertIn("isn&#x27;t saved as UTF-8", body)
        odd = b"---\ntitle: caf\xe9\npublish: true\n---\nx\n"
        status, body, now = self.edited(odd, on="0")
        self.assertEqual((status, now), (422, odd))
        self.assertIn("front matter isn&#x27;t saved as UTF-8", body)
        # unpublished, committed and pushed, its other bytes as they were
        work = tempfile.mkdtemp(dir=TMP)
        git(work, "clone", "-q", REMOTE, "w")
        work = os.path.join(work, "w")
        with open(os.path.join(work, "personal", "Notes", "Latin.md"), "wb") as f:
            f.write(latin)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "latin")
        git(work, "push", "-q", "origin", "HEAD")
        self.sync()
        self.assertTrue(niwa.garden.get("Notes/Latin").published)
        self.assertEqual(req("/publish", {"rel": "Notes/Latin.md", "on": "0"})[0], 302)
        self.assertFalse(niwa.garden.get("Notes/Latin").published)
        self.sync()
        show = lambda: subprocess.run(["git", "--git-dir", REMOTE, "show", "HEAD:personal/Notes/Latin.md"],
                                      capture_output=True).stdout
        self.assertEqual(show(), latin.replace(b"true", b"false"))
        # an edit upstream to the same lines: both are merged, the odd byte and the line end as they were
        self.assertEqual(req("/publish", {"rel": "Notes/Latin.md", "on": "0"})[0], 302)
        git(work, "pull", "-q", "origin", "HEAD")
        path = os.path.join(niwa.garden.root, "Notes", "Latin.md")
        with open(path, "wb") as f:
            f.write(latin.replace(b"true\n", b"false\nsummary: Ours\n"))
        with open(os.path.join(work, "personal", "Notes", "Latin.md"), "wb") as f:
            f.write(latin.replace(b"true\n", b"false\nx: 1\n"))
        git(work, "commit", "-q", "-am", "upstream")
        git(work, "push", "-q", "origin", "HEAD")
        self.sync()
        self.assertEqual(show(), latin.replace(b"true\n", b"false\nx: 1\nsummary: Ours\n"))
        git(work, "pull", "-q", "origin", "HEAD")
        git(work, "rm", "-q", "personal/Notes/Latin.md")
        git(work, "commit", "-q", "-m", "gone")
        git(work, "push", "-q", "origin", "HEAD")
        self.sync()

    def upstream(self, rel, data=None):
        """Someone else's commit of these bytes at `rel` (None: removed) on the vault's remote."""
        if not hasattr(self, "work"):
            self.work = os.path.join(tempfile.mkdtemp(dir=TMP), "w")
            git(TMP, "clone", "-q", REMOTE, self.work)
        git(self.work, "pull", "-q", "origin", "HEAD")
        for name, body in ({rel: data} if isinstance(rel, str) else rel).items():
            path = os.path.join(self.work, "personal", name)
            if body is None:
                os.remove(path)
                continue
            with open(path, "wb") as f:
                f.write(body)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "upstream")
        git(self.work, "push", "-q", "origin", "HEAD")

    def on_remote(self, rel):
        return subprocess.run(["git", "--git-dir", REMOTE, "show", "HEAD:personal/" + rel], capture_output=True).stdout

    def test_an_unpublish_a_conflict_undid_is_made_again(self):
        """0.26.0: the pull keeps upstream's copy of a note it can't merge, still public. Niwa unpublishes it again before
        the garden reads it, on top of upstream's change, and forgets it only once the remote has it."""
        rel, note = "Notes/Undone.md", b"---\rtitle: Undone\rpublish: true\r---\rcaf\xe9\r"
        self.addCleanup(lambda: (self.upstream(rel, None), self.sync()))
        self.upstream(rel, note)
        self.sync()
        self.assertEqual(req("/publish", {"rel": rel, "on": "0"})[0], 302)
        self.assertIn(rel, niwa.state.unpublishing())
        theirs = note.replace(b"publish: true\r", b"publish: true\rsummary: Theirs\r")
        self.upstream(rel, theirs)
        seen, index = [], niwa.garden.index

        def watch(*args, **kw):
            out = index(*args, **kw)
            seen.append(niwa.garden.notes["Notes/Undone.md"].published)
            return out
        with mock.patch.object(niwa.garden, "index", watch):
            self.sync()
            self.assertEqual(self.on_remote(rel), theirs)                        # lost there, for now
            self.assertFalse(niwa.garden.get("Notes/Undone").published)
        self.assertTrue(seen)
        self.assertNotIn(True, seen)                                             # never public here, not for a moment
        self.assertIn(rel, niwa.state.unpublishing())
        self.sync()
        self.assertEqual(self.on_remote(rel), theirs.replace(b"true", b"false"))
        self.sync()
        self.assertNotIn(rel, niwa.state.unpublishing())
        self.upstream(rel, note)                                                 # published again later: the owner's word
        self.sync()
        self.assertTrue(niwa.garden.get("Notes/Undone").published)

    def test_an_unpublish_follows_a_note_that_moved(self):
        rel, new = "Notes/Moves.md", "Notes/Moved \u753a.md"
        body = "".join("Line %d of a long enough note.\n" % i for i in range(40)).encode()
        note = b"---\ntitle: Moves\npublish: true\n---\n" + body
        self.addCleanup(lambda: (self.upstream(new, None), self.sync()))
        self.upstream(rel, note)
        self.sync()
        self.assertEqual(req("/publish", {"rel": rel, "on": "0"})[0], 302)
        self.upstream({rel: None, new: note.replace(b"title: Moves\npublish: true", b"title: Moved\npublish: true\nx: 1")})
        self.sync()
        self.assertFalse(niwa.garden.get(new[:-3]).published)
        self.assertEqual(list(niwa.state.unpublishing()), [new])
        self.sync()
        self.assertIn(b"publish: false", self.on_remote(new))
        self.sync()
        self.assertEqual(niwa.state.unpublishing(), {})

    def test_a_note_niwa_cant_unpublish_again_says_it_is_still_public(self):
        rel, note = "Notes/Stuck.md", b"---\ntitle: Stuck\npublish: true\n---\nx\n"
        self.addCleanup(lambda: (self.upstream(rel, None), self.sync()))
        self.upstream(rel, note)
        self.sync()
        self.assertEqual(req("/publish", {"rel": rel, "on": "0"})[0], 302)
        self.assertNotIn("still public", req("/")[1])
        self.upstream(rel, b"---\n{title: Stuck, publish: true}\n---\nx\n")
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.sync()
            self.sync()
        self.assertEqual(out.getvalue().count("Notes/Stuck.md is still public"), 1)          # logged once, not each pull
        self.assertTrue(niwa.garden.get("Notes/Stuck").published)
        self.assertIn("still public: your Unpublish was undone", req("/")[1])
        page = req("/n/Notes/Stuck")[1]
        self.assertIn("<b>Still public</b>: you unpublished this note", page)
        self.assertIn("it isn&#x27;t one key a line", page)
        self.assertIn(">Unpublish</button>", page)
        self.upstream(rel, note)                                                 # one line again: Niwa finishes the job
        for _ in range(3):
            self.sync()
        self.assertEqual(self.on_remote(rel), note.replace(b"true", b"false"))
        self.assertEqual(niwa.state.unpublishing(), {})
        self.assertNotIn("still public", req("/")[1])

    def test_a_file_name_stays_on_one_log_line(self):
        rel, note = "Notes/Two\nniwa: lines.md", b"---\rtitle: Two\rpublish: true\r---\rcaf\xe9\r"
        self.addCleanup(lambda: (self.upstream(rel, None), self.sync()))
        self.upstream(rel, note)
        self.sync()
        self.assertEqual(req("/publish", {"rel": rel, "on": "0"})[0], 302)
        self.upstream(rel, note.replace(b"publish: true\r", b"publish: true\rsummary: Theirs\r"))
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            self.sync()
            self.sync()
        self.assertIn("niwa: unpublished Notes/Two\\nniwa: lines.md again", out.getvalue())
        self.assertIn("(unpublish Two\\nniwa: lines again)", out.getvalue())
        self.assertNotIn("\nniwa: lines", out.getvalue())

    def test_publishing_again_and_a_deleted_note_forget_the_unpublish(self):
        rel, note = "Notes/Twice.md", b"---\ntitle: Twice\npublish: true\n---\nx\n"
        self.upstream(rel, note)
        self.sync()
        for on, want in (("0", True), ("1", False), ("0", True)):
            self.assertEqual(req("/publish", {"rel": rel, "on": on, "confirm": "1"})[0], 302)
            self.assertEqual(rel in niwa.state.unpublishing(), want)
        self.sync()
        self.upstream(rel, None)
        self.sync()
        self.assertEqual(niwa.state.unpublishing(), {})

    def test_a_json_body_that_isnt_an_object_of_plain_values_gets_an_answer(self):
        """0.26.0: a list, or a list inside, used to drop the connection."""
        for body in ([], ["rel"], "x", 5, None, {"rel": ["Notes/Paper lanterns.md"]}, {"path": {"a": 1}}):
            for path in ("/publish", "/meta", "/dismiss", "/api/suggest"):
                status, text = req(path, json_body=body) if body is not None else self.raw_json(path, b"null")
                self.assertEqual(status, 400, (path, body))
                self.assertIn("expected", text)
        self.assertEqual(self.raw_json("/api/suggest", b"[" * 200000)[0], 400)
        self.assertEqual(req("/publish", json_body={"rel": 5, "on": 1})[0], 404)          # a number is its text

    def raw_json(self, path, body):
        status, _, text = as_raw(path, body)
        return status, text

    def test_a_bad_line_in_an_events_file_is_skipped(self):
        good = {"ts": "2026-09-21T10:00:00Z", "card": "x", "type": "suggest", "actor": "a", "agent": "agent-z", "path": "x.md"}
        lines = [b"[1]", b"5", b"null", b"[" * 100000, b"\xff\xfe"] + [json.dumps(dict(good, **bad)).encode() for bad in (
            {"ts": 5}, {"ts": "yesterday"}, {"path": ["x"]}, {"type": ["suggest"]}, {"agent": {}},
            {"type": "garden", "changes": [1]}, {"type": "garden", "changes": {"growth": "x"}},
            {"type": "garden", "changes": {"growth": [None, {}]}})]
        path = os.path.join(niwa.REPO, ".garden", "events", "2026-08.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        before = len(niwa.state.load_events())
        with open(path, "wb") as f:
            f.write(b"\n".join(lines + [json.dumps(good).encode(), b""]))
        try:
            events = niwa.state.load_events()
            self.assertEqual([e for e in events if e["agent"] == "agent-z"], [good])
            self.assertEqual(len(events), before + 1)
            for page in ("/", "/stream", "/queue", "/api/suggestions"):
                self.assertEqual(req(page)[0], 200, page)
        finally:
            os.remove(path)

    def test_agents_suggest_but_never_publish(self):
        status, body = req("/api/suggest", json_body={"path": "Projects/Lantern.md", "reason": "ready"}, origin=False,
                           agent="agent-a")
        self.assertEqual(status, 201, body)
        self.assertEqual(req("/api/suggest", json_body={"path": "MOC/Crafts.md"}, origin=False, agent="agent-a")[0], 409)
        status, _ = req("/publish", {"rel": "Projects/Lantern.md", "on": "1", "confirm": "1"}, origin=False)
        self.assertEqual(status, 403)                                              # cross-site form post refused
        self.assertFalse(niwa.garden.get("Projects/Lantern").published)

    def test_open_suggestions_are_listed(self):
        status, body = req("/api/suggestions")
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        self.assertEqual(data["days"], 60)
        self.assertEqual(set(data), {"suggestions", "days"})
        old = [e for e in niwa.state.events(since="2026-09-01", until="2026-10-01", etype="suggest")
               if e.get("path") == "Notes/Paper lanterns.md"]
        self.assertEqual([e["agent"] for e in old], ["agent-a"])          # the pre-split history is read; it's older
        self.assertEqual(req("/api/suggest", json_body={"path": "Notes/Paper lanterns.md", "reason": "nice"},   # than the
                             origin=False, agent="agent-a")[0], 201)      # 60 days listed, so suggest it again here
        by_path = {s["path"]: s for s in json.loads(req("/api/suggestions")[1])["suggestions"]}
        self.assertEqual(by_path["Notes/Paper lanterns.md"]["agent"], "agent-a")
        self.assertEqual(set(by_path["Notes/Paper lanterns.md"]), {"path", "reason", "agent", "date"})
        self.assertEqual(req("/api/suggest", json_body={"path": "Projects/Lantern.md", "reason": "ready"},
                             origin=False, agent="agent-b")[0], 201)
        data = json.loads(req("/api/suggestions")[1])
        first = data["suggestions"][0]
        self.assertEqual((first["path"], first["agent"], first["reason"]), ("Projects/Lantern.md", "agent-b", "ready"))
        self.assertEqual(first["date"], time.strftime("%Y-%m-%d", time.gmtime()))    # newest first
        self.assertNotIn("MOC/Crafts.md", {s["path"] for s in data["suggestions"]})   # published notes never appear
        self.assertEqual(json.loads(req("/api/suggestions?days=9999")[1])["days"], 365)
        self.assertEqual(json.loads(req("/api/suggestions?days=0")[1])["days"], 1)
        self.assertEqual(req("/api/suggestions?days=x")[0], 400)
        self.assertEqual(req("/api/suggestions", user="stranger@test")[0], 403)       # same access as the other reads

    def test_prepublish_check_stops_a_risky_publish(self):
        path = os.path.join(niwa.garden.root, "Notes", "Risky.md")
        with open(path, "w") as f:
            f.write("---\ntitle: Risky\n---\nThe box is at 192.168.1.20.\n")
        niwa.garden.revision += "x"
        status, body = req("/publish", {"rel": "Notes/Risky.md", "on": "1"})
        self.assertEqual(status, 200)                                              # the check page, not a redirect
        self.assertIn("LAN or tailnet address", body)
        self.assertFalse(niwa.garden.get("Notes/Risky").published)
        os.remove(path)


class SimplerPagesTest(unittest.TestCase):
    """The owner review (2026-10-07): the landing page is one list, the Tend form is the stage, a note shows what
    publishing would accept."""

    def test_the_landing_page_lists_every_note_once(self):
        _, body = req("/visit")                         # the owner's copy of the public garden's home
        for gone in ("Recently tended", "Needs tending", "Start here", "Everything", "Projects in bloom"):
            self.assertNotIn(">%s" % gone, body, gone)
        self.assertEqual(body.count('href="/n/Notes/Paper%20lanterns"'), 0)               # unpublished: not listed
        slugs = re.findall(r'<li class="card"><a class="title" href="(/n/[^"]+)"', body)
        self.assertEqual(len(slugs), len(set(slugs)))                                       # no note twice
        self.assertEqual(len(slugs), len(niwa.garden.published()))                          # every published note, once
        self.assertIn(">Notes <span", body)
        status, typed = req("/visit?type=map")
        self.assertEqual(status, 200)
        self.assertNotIn("Topic Maps", typed)

    def test_the_tend_form_is_the_stage_and_leaves_confidence_and_pin_alone(self):
        path = write_note("Notes/Tended.md", "---\ntitle: Tended\npublish: true\nconfidence: likely\ngarden_pin: true\n---\nBody.\n")
        try:
            _, page = req("/n/Notes/Tended")
            form = page[page.index('class="metaform"'):]
            form = form[:form.index("</form>")]
            self.assertIn('name="growth"', form)
            self.assertNotIn("confidence", form)
            self.assertNotIn("garden_pin", form)
            status, _ = req("/meta", {"rel": "Notes/Tended.md", "growth": "evergreen"})   # what the form sends
            self.assertEqual(status, 302)
            text = open(path).read()
            self.assertIn("growth: evergreen", text)
            self.assertIn("confidence: likely", text)
            self.assertIn("garden_pin: true", text)
            self.assertNotIn("likely</span>", req("/n/Notes/Tended")[1])                 # no confidence badge
        finally:
            os.remove(path)
            niwa.sync.commit()

    def test_a_note_not_in_the_garden_shows_what_publishing_would_accept(self):
        path = write_note("Notes/Risky two.md", "---\ntitle: Risky two\n---\nThe NAS is at 10.0.0.12, mail me@example.com.\n")
        try:
            _, page = req("/n/Notes/Risky%20two")                       # opened, not yet asked to publish
            self.assertIn('<mark class="found found-error">10.0.0.12</mark>', page)      # in the text, in full
            self.assertIn('<mark class="found found-warn">me@example.com</mark>', page)
            self.assertIn("LAN or tailnet address: ", page)
            self.assertIn('<li class="chk-error"><b>Error</b>: LAN or tailnet address: ', page)    # sentence case, not CSS caps
            self.assertIn('<li class="chk-warn"><b>Warning</b>: email address: ', page)
            self.assertIn("Publish with 1 error and 1 warning", page)
            self.assertNotIn("Publish anyway", page)
            ack = re.search(r'name="ack" value="([0-9a-f]{64})"', page).group(1)
            self.assertEqual(req("/publish", {"rel": "Notes/Risky two.md", "on": "1", "confirm": "1", "ack": ack})[0], 302)
            self.assertTrue(niwa.garden.get("Notes/Risky two").published)                 # one click, informed
        finally:
            os.remove(path)
            niwa.garden.revision += "x"
            niwa.sync.commit()
        _, clean = req("/n/Notes/Chochin%20folding")
        self.assertNotIn('class="found', clean)
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "niwa.css")) as f:
            rule = re.search(r"ul\.checks b \{([^}]*)\}", f.read()).group(1)
        self.assertNotIn("uppercase", rule)                                 # the labels read as written

    def test_what_the_check_found_and_the_button_come_first(self):
        """0.26.4: above the note, once, whether you pressed Publish or opened it; what the button sends is as before."""
        path = write_note("Notes/Risky top.md", "---\ntitle: Risky top\n---\nMail me@example.com.\n")
        try:
            for status, page in (req("/publish", {"rel": "Notes/Risky top.md", "on": "1"}), req("/n/Notes/Risky%20top")):
                self.assertEqual(status, 200)
                self.assertFalse(niwa.garden.get("Notes/Risky top").published)
                block = page[page.index('id="findings"'):page.index("<h1")]                 # before the note's title
                self.assertIn("Not published yet: 1 warning", block)
                self.assertIn('<li class="chk-warn"><b>Warning</b>: email address: <mark class="found found-warn">me@example.com</mark>', block)
                self.assertIn('<input type="hidden" name="confirm" value="1">', block)
                self.assertIn('<button type="submit">Publish with 1 warning</button>', block)
                self.assertEqual(page.count('action="/publish"'), 1)                        # one way on, not two
                self.assertIn('<a href="#findings">1 warning</a>', page[page.index('id="tend"'):])
            with open(path, "w") as f:
                f.write("---\ntitle: Risky top\npublish: true\n---\nThe NAS is at 10.0.0.12.\n")
            niwa.garden.revision += "x"
            _, page = req("/n/Notes/Risky%20top")                                           # held back: the same block
            block = page[page.index('id="findings"'):page.index("<h1")]
            for want in ("Not published yet: 1 error", "Held back", 'name="ack" value="%s"' % niwa.garden.hold_digest(
                    niwa.garden.get("Notes/Risky top")), "Publish with 1 error"):
                self.assertIn(want, block)
            desk = req("/")[1]
            self.assertIn('<a class="button" href="/n/Notes/Risky%20top">Review</a>', desk)  # Review opens it at the top
        finally:
            os.remove(path)
            niwa.garden.revision += "x"
            niwa.sync.commit()
        for page in (req("/n/MOC/Crafts")[1], req("/n/Notes/Paper%20lanterns")[1]):           # published; clean
            self.assertNotIn('id="findings"', page)

    def test_the_queue_reviews_with_a_link_and_publishes_clean_notes_with_a_button(self):
        path = write_note("Notes/Risky three.md", "---\ntitle: Risky three\n---\nThe NAS is at 10.0.0.13.\n")
        try:
            _, queue = req("/queue")
            risky = queue[queue.index("Risky three"):]
            risky = risky[:risky.index("</li>")]
            self.assertIn('<a class="button" href="/n/Notes/Risky%20three">Review</a>', risky)
            self.assertNotIn("<form", risky)                          # no hidden post just to reopen the note
            clean = queue[queue.index("Paper lanterns"):]
            self.assertIn('<button type="submit">Publish</button>', clean[:clean.index("</li>")])
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_highlight_only_touches_text(self):
        import gmodern
        out = gmodern.highlight('<p class="10.0.0.1">at 10.0.0.1 &amp; a@b.example</p>',
                                [("error", "LAN", ["10.0.0.1"]), ("warn", "mail", ["a@b.example"])])
        self.assertEqual(out, '<p class="10.0.0.1">at <mark class="found found-error">10.0.0.1</mark> &amp; '
                              '<mark class="found found-warn">a@b.example</mark></p>')
        self.assertEqual(gmodern.publish_label([("error", "x"), ("warn", "y"), ("warn", "z"), ("info", "i")]),
                         "Publish with 1 error and 2 warnings")
        self.assertEqual(gmodern.publish_label([("info", "i")]), "Publish to garden")


class GardenPostsTest(unittest.TestCase):
    """Short focused posts (owner, 2026-10-07): the Queue's garden folder, word counts, a length warning, excerpts and
    dated updates."""

    def setUp(self):
        self.paths = []

    def tearDown(self):
        for path in set(self.paths):
            os.remove(path)
        for folder in ("Garden", "Empty"):
            path = os.path.join(niwa.garden.root, folder)
            if os.path.isdir(path) and not os.listdir(path):
                os.rmdir(path)
        niwa.garden.revision += "x"
        niwa.sync.commit()

    def note(self, rel, text):
        os.makedirs(os.path.dirname(os.path.join(niwa.garden.root, rel)), exist_ok=True)
        self.paths.append(write_note(rel, text))
        return niwa.garden.get(rel[:-3])

    def test_an_excerpt_publishes_only_the_garden_section_everywhere(self):
        n = self.note("Notes/Cut.md", "---\ntitle: Cut note\npublish: true\n---\nPrivate: the NAS is 192.168.1.50 and "
                      "zebrafish.\n## Garden\nThe short public part about lanterns.\n## Private notes\nMore private "
                      "zebrafish.\n")
        self.assertTrue(n.published)                                    # the secret sits outside the section: not held
        self.assertNotIn("Notes/Cut.md", niwa.garden.held)
        self.assertEqual(niwa.garden.errors(n), [])
        self.assertEqual(niwa.garden.word_count(n), 6)
        self.assertGreater(niwa.garden.full_words["Notes/Cut.md"], 12)
        _, page = req("/n/Notes/Cut")
        self.assertIn("The short public part about lanterns.", page)
        self.assertNotIn("192.168.1.50", page)
        self.assertNotIn("zebrafish", page)
        self.assertIn("excerpt, 6 of ", page)                           # the owner sees both lengths
        import gmodern
        self.assertEqual([h[0].title for h in gmodern.find(niwa.garden, "zebrafish")], [])      # search sees the excerpt only
        self.assertEqual([h[0].title for h in gmodern.find(niwa.garden, "lanterns")].count("Cut note"), 1)
        for channel in (SweepFixesTest.gemini("/n/Notes/Cut"), SweepFixesTest.gopher("/n/Notes/Cut"),
                        niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden))):
            self.assertNotIn("zebrafish", channel)
            self.assertNotIn("192.168.1.50", channel)

    def test_excerpt_rules(self):
        import garden as g
        self.assertIsNone(g.excerpt("---\na: 1\n---\nNo heading.\n## Garden notes\nx\n"))   # whole note; "Garden notes" isn't it
        self.assertEqual(g.excerpt("A\n## Garden\nB\n## Private\nC\n"), "B\n")
        self.assertEqual(g.excerpt("# Garden\nx\n## Sub\ny\n# Other\nz\n"), "x\n## Sub\ny\n")        # sub-sections come along
        self.assertEqual(g.excerpt("## Garden\nB\n## Private\nC\n## Updates\n- 2026-10-07: u\n## More\nm\n"),
                         "B\n\n## Updates\n- 2026-10-07: u\n")                                   # Updates is published too
        self.assertEqual(g.excerpt("## Garden\nB\n### Updates\n- 2026-10-07: u\n## Other\nz\n"),
                         "B\n### Updates\n- 2026-10-07: u\n")                                    # not twice when it sits inside
        self.assertEqual(g.excerpt("## Garden\n```\n# Garden\nx\n```\nB\n## Other\nC\n"), "```\n# Garden\nx\n```\nB\n")   # fences
        self.assertEqual(g.excerpt("text\n## GARDEN ##\nB\n"), "B\n")
        self.assertEqual(g.excerpt("---\ntitle: T\n---\nIntro\n## Garden\nB\n"), "---\ntitle: T\n---\nB\n")

    def test_a_code_block_ends_where_commonmark_ends_it(self):
        """0.25.1: a fence closes only with its own character, at least as many of them, and nothing after."""
        import garden as g
        for block in ("````\n```\nx\n````", "```\n~~~\n```", "~~~\n```\n~~~", "```sh\n``` x\n## Garden\n```",
                      "Not a fence: ```x```\n```\n# Garden\n```", "```inline``` text", "- item\n\n  ```\n  code\n  ```",
                      "- ```sh\n  code\n  ```", "1. one\n   - two\n\n     ```\n     # code\n     ```\n", "> ```\n> quoted",
                      "text\n\n    ```\n    an indented block\n", "```\ncode\n   ```````"):
            for note in ("Private one.\n\n%s\n\n## Garden\n\nPublic.\n\n## Notes\n\nPrivate two.\n" % block,
                         "Private one.\n\n## Garden\n\nPublic.\n\n%s\n\n## Notes\n\nPrivate two.\n" % block):
                part, why = g.sections.cut(note)
                self.assertEqual(why, "", block)
                self.assertIn("Public.", part, block)
                self.assertNotIn("Private", part, block)

    def test_a_section_ends_at_an_underlined_or_indented_heading_too(self):
        import garden as g
        self.assertEqual(g.excerpt("## Garden\nB\n\nPrivate\n-------\nC\n"), "B\n")
        self.assertEqual(g.excerpt("## Garden\nB\n\nPrivate\n===\nC\n"), "B\n")
        self.assertEqual(g.excerpt("## Garden\nB\n\n ## Private\nC\n"), "B\n")
        self.assertEqual(g.excerpt("# Garden\nB\n\nMore\n----\nC\n"), "B\n\nMore\n----\nC\n")       # a level below: inside
        for rule in ("B\n\n---\n\nC", "- B\n---\nC", "| B |\n|---|\n| C |", "> B\n---\nC", "<!-- B -->\n---\nC", "***\nC"):
            self.assertEqual(g.excerpt("## Garden\n%s\n" % rule), rule + "\n")                          # a line, not a heading

    def test_obsidian_comments_are_out_before_the_section_is_cut(self):
        import sections
        front = "---\ntitle: T\n---\n"
        cut = lambda body: sections.cut(front + body)
        for body, part in (("Mine.\n\n## Garden\nA %%x%% b\n\n## Mine\nzq\n", "A %%x%% b"),           # a comment in the section stays
                           ("%%zq\n%%\n## Garden\n%%x%%\nA\n%%y%%\n## Mine\n%%zq%%\n", "%%x%%\nA\n%%y%%"),     # for the scan to hold it
                           ("## Garden\nA\n\n%%\n## x\ny\n%%\n\nB\n\n## Mine\nzq\n", "A\n\n%%\n## x\ny\n%%\n\nB"),
                           ("## Garden\nA\n\n%% x\n\n## Mine %%\n\nB\n", "A\n\n%% x\n\n## Mine %%\n\nB"),       # that heading shows nowhere
                           ("## Garden\nA\n\n%% x\n## Mine\ny\n", "A\n\n%% x\n## Mine\ny"),        # never closed: all of the rest
                           ("%%zq%%\n## Garden %%zq\nzq%%\nA\n%%zq%%\n## Updates\nB\n", "A\n%%zq%%\n\n## Updates\nB"),
                           ("## Garden\n`%%A%%`\n\n## Mine\nzq\n", "`%%A%%`")):
            text, why = cut(body)
            self.assertEqual((text, why), (front + part + "\n", ""), body)
        for body, line in (("%%\n## Garden\n%%\nzq\n", 5), ("%% ## Garden %%\nzq\n", 4), ("A\n\n%%\nGarden\n---\n%%\nzq", 7),
                           ("%% zq\n\n## Garden\nA\n", 6), ("## Garden\nA\n%%\n## Garden\n%%\n", 7)):
            self.assertEqual(cut(body), (None, "the Garden heading on line %d is inside an Obsidian comment (%%%%)" % line), body)
        self.assertIn("run into each other", cut("## Garden\nA\n%%b%%%%\n\n## Mine\nzq\n")[1])
        text, why = cut("%%\none\ntwo\n%%\n\n## Garden\n\n```\nnever closed\n")        # the line as the file has it
        self.assertIsNone(text)
        self.assertIn("line 11 ", why)

    def test_a_section_ends_wherever_commonmark_sees_a_heading(self):
        """0.26.0: whatever the lines above the heading look like."""
        import garden as g
        note = "Private one.\n\n## Garden\n\nPublic.\n\n%s\n\nPrivate two.\n"
        for before in ("<b>Bold</b> text", "| a cell", "| a | b", "[x]: not a definition", "[x]: https://a.example/", "[x]:", "<br> x",
                       "Text", "Two\nlines", "#tag", "`code`", "&amp;", "\\# x"):
            for name in ("Private", "Private\n---", "Private\n==="):
                body = note % ("%s\n%s" % (before, "## " + name if "\n" not in name else name))
                part, why = g.sections.cut(body)
                self.assertEqual(why, "", body)
                self.assertIn("Public.", part)
                self.assertNotIn("Private", part, body)
        for block in ("<pre>\n```\n</pre>", "<!--\n```\n-->", "<!-- ``` -->", "<pre>\n# x\n~~~\n</pre>", "<div>\n```\n</div>", "- a\n\n  b\n- c",
                      "> a\n> - b", "| a | b |\n|---|---|\n| c | d |", "<style>\n```\n</style>", "1. a\n   - b\n\n         code", "> ```\n> x"):
            for heading in ("## Private", "Private\n---", " ## Private ##", "##"):
                body = note % (block + "\n\n" + heading)
                part, why = g.sections.cut(body)
                self.assertTrue(why or "Public." in part and "Private" not in part, body)
                if "<div>" not in block and "<style>" not in block:
                    self.assertEqual(why, "", body)

    def test_a_section_the_page_or_another_reader_would_end_elsewhere_is_held(self):
        import garden as g
        note = "Private one.\n\n## Garden\n\nPublic.\n\n%s\n\n## Notes\n\nPrivate two.\n"
        for block, why in (("- ```\n  code\nplain text", "the code block that starts on line 7 never closes, or closes outside its list"),
                           ("- a\n  ```\ntext\n  ```", "the code block that starts on line 8 never closes, or closes outside its list"),
                           ("1. <pre>\n   x\ntext", "the HTML that starts on line 7 never closes, or closes outside its list"),
                           ("<!-- never closed", "the HTML that starts on line 7 never closes"),
                           ("- [x]: https://a.example/\ntext", "the link definition in a list or quote on line 7 runs into the text below it"),
                           ("> a\n<b>\ntext", "the HTML on line 8 runs into the text above it"),
                           ("[x]: /u\n---\ntext", "the link definition on line 7 has a line of dashes right under it"),
                           ("[x]: /u\n<b>\ntext", "the HTML on line 8 runs into the text above it"),
                           ("> a\n     b\ntext", "the indented line 8 runs into the list or quote above it"),
                           ("| a | b |\n|---|---|\n| c | d |\n---", "the table that starts on line 7 runs into a line of dashes"),
                           ("##Private", "the page shows line 7 as a heading and Obsidian doesn't"),
                           ("<h2>Private</h2>", "the page shows line 7 as a heading and Obsidian doesn't")):
            part, reason = g.sections.cut(note % block)
            self.assertEqual(part, None, block)
            self.assertTrue(reason.startswith(why), (block, reason))
        for block in ("#tag and #more", "- item\n---", "> quote\n---", "### Below\n\n<h3>Below</h3>", "```sh\n# code\n```", "- a\n\n  ```\n  # code\n  ```"):
            self.assertEqual(g.sections.cut(note % block), ("Public.\n\n%s\n" % block, ""), block)
        with mock.patch.object(g.sections, "page_headings", lambda body: ({}, 7)):      # the page has no such heading
            self.assertIn("the page doesn't show the Garden heading on line 3", g.sections.cut(note % "x")[1])
        with mock.patch.object(g.sections, "page_headings", lambda body: ({2: 2}, 2)):
            self.assertIn("a heading Niwa can't find", g.sections.cut(note % "x")[1])

    def test_a_note_whose_garden_section_isnt_certain_is_held(self):
        """0.25.1: a heading that only looks like Garden, or a code block that never closes, holds the note, with the
        reason and no way to publish it anyway."""
        import garden as g
        front = "---\ntitle: Unsure\npublish: true\n---\n"
        for body, line, why in (
                ("Private.\n\nGarden\n------\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n\nGarden\n===\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n ## Garden\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n    ## Garden\n\nPublic.\n", 6, "looks like a Garden heading"),
                ("- Private.\n\n  ## Garden\n\n  Public.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n> ## Garden\n> Public.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n## **Garden**\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n##Garden\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n<h2>Garden</h2>\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("# Garden\n\nPrivate.\n\n ## Garden\n\nPublic.\n", 9, "looks like a Garden heading"),
                ("Private.\n\n```\ncode\n\n## Garden\n\nPublic.\n", 7, "never closes"),
                ("Private.\n\n````\ncode\n```\n\n## Garden\n\nPublic.\n", 7, "never closes"),
                ("## Garden\n\nPublic.\n\n```\ncode\n\n## Notes\n\nPrivate.\n", 9, "never closes"),
                ("- a\n\n  ```\n  x\n\n## Garden\n\nPublic.\n\n```\ny\n```\n", 7, "never closes"),
                ("Private.\n\n<div>\n## Garden\n\nPublic.\n", 8, "inside HTML, or right under it"),
                ("Private.\n\n<b>\n## Garden\n\nPublic.\n</b>\n", 8, "inside HTML, or right under it"),
                ("Private.\n\n<div>\nGarden\n---\n\nPublic.\n", 8, "looks like a Garden heading"),
                ("Private.\n\n<div><h2>Garden</h2></div>\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("- Private.\nGarden\n---\n\nPublic.\n", 6, "looks like a Garden heading"),
                ("Private.\n\n1. ## Garden\n\nPublic.\n", 7, "looks like a Garden heading"),
                ("Private.\n\n-\n\t\n  ```\n- \n## Garden\n\nPublic.\n```\n", 9, "may belong to the empty list item"),
                ("<!--\n## Garden\nPrivate.\n-->\nPrivate.\n", 6, "inside an HTML comment")):
            n = self.note("Notes/Unsure.md", front + body)
            self.assertFalse(n.published, body)
            reason = niwa.garden.unclear[n.rel]
            self.assertIn(why, reason, body)
            self.assertIn("line %d" % line, reason, body)
            self.assertIn(("error", "Garden section: " + reason), niwa.garden.check(n))
        page = req("/n/Notes/Unsure")[1]
        self.assertIn("where its Garden section is isn&rsquo;t certain", page)
        self.assertIn("is inside an HTML comment", page)
        status, body = req("/publish", {"rel": n.rel, "on": "1", "confirm": "1", "ack": niwa.garden.hold_digest(n)})
        self.assertEqual(status, 422)
        self.assertIn("Fix it in the note first", body)
        self.assertFalse(niwa.garden.get("Notes/Unsure").published)
        for channel in (SweepFixesTest.gemini("/n/Notes/Unsure"), SweepFixesTest.gopher("/n/Notes/Unsure"),
                        niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden))):
            self.assertNotIn("Private.", channel)
        # what isn't in doubt stays as it was
        for body in ("No heading.\n\n```\nnever closed\n", "#garden\n\nA tag, not a heading.\n", "The garden\n===\n\nx\n",
                     "# The Garden \U0001f331\n\n## Garden notes\n\nx\n", "# Garden \U0001f331\n\nIts title.\n",
                     "```\n## Garden\n```\n", "Text.\n\n    ## Garden\n", "~~~\nGarden\n---\n<h2>Garden</h2>\n~~~\n", "- Garden\n---\n",
                     "Use `<h2>Garden</h2>`.\n", "-\n\n  text\n"):
            self.assertEqual(g.sections.cut(front + body), (None, ""), body)
        self.assertEqual(g.sections.cut(front + "# Garden\n\nWelcome.\n"), (front + "Welcome.\n", ""))      # its own title

    def test_a_long_note_gets_a_warning_and_an_excerpt_clears_it(self):
        body = "word " * 1600
        n = self.note("Notes/Long.md", "---\ntitle: Long note\n---\n" + body + "\n")
        longs = [m for sev, m in niwa.garden.check(n) if sev == "warn" and m.startswith("long:")]
        self.assertEqual(len(longs), 1)
        self.assertIn("1,600 words, over 800", longs[0])
        _, queue = req("/queue")
        row = queue[queue.index("Long note"):]
        self.assertIn('<span class="words long">1,600 words</span>', row[:row.index("</li>")])
        _, page = req("/n/Notes/Long")
        self.assertIn("Publish with 1 warning", page)                   # a warning: it informs, it doesn't block
        with mock.patch.object(niwa.garden_mod, "LONG_WORDS", 0):
            self.assertFalse([m for _, m in niwa.garden.check(n) if m.startswith("long:")])
        n = self.note("Notes/Long.md", "---\ntitle: Long note\n---\n" + body + "\n## Garden\nShort.\n")
        self.assertFalse([m for _, m in niwa.garden.check(n) if m.startswith("long:")])

    def test_the_queue_lists_only_the_garden_folder_and_what_agents_suggest(self):
        self.note("Garden/Short post.md", "---\ntitle: Short post\n---\nA focused post.\n")
        self.note("Notes/Elsewhere.md", "---\ntitle: Elsewhere note\n---\nOutside the garden folder.\n")
        self.note("Notes/Sugg.md", "---\ntitle: Suggested outside\n---\nAn agent suggested this.\n")
        niwa.state.add_event("suggest", "a", "agent-a", path="Notes/Sugg.md", body="good")
        niwa.garden.revision += "x"
        _, everything = req("/queue")
        self.assertIn("Elsewhere note", everything)
        with mock.patch.object(niwa.garden, "queue_folders", ("Garden/",)):
            _, queue = req("/queue")
        self.assertIn("Short post", queue)
        self.assertIn("Suggested outside", queue)                          # a suggestion shows wherever it is
        self.assertNotIn("Elsewhere note", queue)
        self.assertIn("Unpublished notes in Garden/", queue)
        with mock.patch.object(niwa.garden, "queue_folders", ("Empty/",)):
            self.assertIn("in Empty/", req("/queue")[1])
        self.assertEqual(niwa.QUEUE_FOLDERS, ())                           # unset in the suite: everything, as before

    def test_dated_updates_reach_the_stream_on_every_channel(self):
        import datetime, garden as g
        today = datetime.date.today().isoformat()
        n = self.note("Notes/Journal post.md", "---\ntitle: Journal post\npublish: true\n---\nBody.\n## Updates\n"
                      "- %s: refolded the seam\n- 2020-01-01: too old to show\n- 2026-13-45: not a date\n## Next\n- %s: not an update\n"
                      % (today, today))
        self.assertEqual([t for _, t in niwa.garden.updates(n)], ["refolded the seam", "too old to show"])
        _, stream = req("/stream")
        self.assertIn("refolded the seam", stream)
        self.assertNotIn("too old to show", stream)
        self.assertNotIn("not an update", stream)
        import smallweb
        lines = [t for t, _ in smallweb.stream_lines(niwa.garden, None)]
        self.assertIn("* update: Journal post: refolded the seam", lines)
        public = niwa.ThreadingHTTPServer(("127.0.0.1", 0), niwa.make_public_handler())
        threading.Thread(target=public.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/stream" % public.server_address[1], timeout=10) as r:
                self.assertIn("refolded the seam", r.read().decode())
        finally:
            public.shutdown()


class VisibleTest(unittest.TestCase):
    """0.25.1: every channel shows what the note's web page shows (visible.read): a comment, a script, a form and a
    tag's unknown attributes stay off Gemini, Gopher, search, the feed and the Stream too. Code is shown as it is."""
    HID = "zqhidden"
    BODY = ("First words <!-- zqhidden --> of <span data-note=\"zqhidden\">the note</span>.\n\n"
            "<!--\n## zqhidden\n\n![[lantern.png]] https://zqhidden.example/\n-->\n\n"
            "<script>\nvar x = \"<b>zqhidden\";\n</script>\n\n"
            "Before <form>zqhidden <svg><title>zqhidden</title></svg> zqhidden</form> after.\n\n"
            "[//]: # (zqhidden)\n\n<?zqhidden ?>\n\n"
            "Mid %%%%zqhidden%%%% line.\n\n%%%%\n## zqhidden\n\n![[lantern.png]] [[zqhidden]] https://zqhidden.example/\n%%%%\n\n"
            "Code: `<!-- zqinline -->`.\n\n```html\n<!-- zqfenced -->\n<form>zqform</form>\n```\n\n"
            "A <a href=\"https://e.example/a\">zqlink</a>, <https://e.example/b> and a [ref][r].\n\n[r]: https://e.example/c\n\n"
            "## Updates\n\n- %s: zqupdate <!-- zqhidden -->\n<!--\n- %s: zqhidden\n-->\n")

    def setUp(self):
        import datetime
        today = datetime.date.today().isoformat()
        self.path = write_note("Notes/Veiled.md", "---\ntitle: Veiled\npublish: true\n---\n" + self.BODY % (today, today))
        self.assertTrue(niwa.garden.errors(niwa.garden.get("Notes/Veiled")))         # its Obsidian comments hold it
        self.n = published_anyway("Notes/Veiled")
        self.assertTrue(self.n.published)

    def tearDown(self):
        os.remove(self.path)
        niwa.garden.revision += "x"

    def channels(self):
        import blogpromote
        import smallweb
        return {"web": niwa.garden.render(self.n, ""), "gemini": SweepFixesTest.gemini("/n/Notes/Veiled"),
                "gopher": SweepFixesTest.gopher("/n/Notes/Veiled"),
                "search text": niwa.gmodern.plain(niwa.garden.visible(self.n).plain),
                "draft": blogpromote.build(self.n, niwa.garden, []).text.replace(' data-note="zqhidden"', "")}

    def test_every_channel_shows_what_the_page_shows(self):
        for name, text in self.channels().items():
            self.assertNotIn(self.HID, text, name)
            for word in ("First words", "the note", "Before", "after.", "zqinline", "zqfenced", "zqform", "zqlink", "ref",
                         "Updates", "zqupdate"):
                self.assertIn(word, text, (name, word))
        gem = self.channels()["gemini"]
        self.assertIn("=> https://e.example/a zqlink\n", gem)
        self.assertNotIn("<span", gem)
        self.assertNotIn("<a ", gem)

    def test_a_comment_that_never_closes_is_nowhere(self):
        import blogpromote
        import stream
        write_note("Notes/Veiled.md", "---\ntitle: Veiled\npublish: true\n---\nFirst words.\n\n%% " + self.HID + "\n\n## More\n\n"
                   + self.HID + " to the end.\n")
        niwa.garden.revision += "x"
        self.assertFalse(niwa.garden.get("Notes/Veiled").published)                 # held first
        self.n = published_anyway("Notes/Veiled")
        self.assertTrue(self.n.published)
        said = {**self.channels(), "feed": niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden)),
                "stream": repr(stream.build(niwa.garden, links=None)), "description": self.n.description}
        for name, text in said.items():
            self.assertNotIn(self.HID, text, name)
            self.assertNotIn("%%", text, name)
        for name in ("web", "gemini", "gopher", "search text", "draft"):
            self.assertIn("First words", said[name], name)
        self.assertEqual(niwa.gmodern.find(niwa.garden, self.HID), [])
        self.assertIn(("error", "obsidian-comment"), [f[1:3] for f in blogpromote.build(self.n, niwa.garden, []).found])

    def test_the_search_the_feed_the_stream_and_the_images_too(self):
        import stream
        self.assertEqual(niwa.gmodern.find(niwa.garden, self.HID), [])
        self.assertEqual([h[0].rel for h in niwa.gmodern.find(niwa.garden, "zqupdate")], [self.n.rel])
        self.assertEqual(self.n.description, "First words of the note.")
        self.assertNotIn(self.HID, niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden)))
        self.assertEqual([t for _, t in niwa.garden.updates(self.n)], ["zqupdate"])
        self.assertNotIn(self.HID, repr(stream.build(niwa.garden, links=None)))
        self.assertIsNone(niwa.garden.public_asset_path("Notes/lantern.png"))       # only a comment names it
        niwa.links.collect()
        self.assertEqual([r["url"] for r in niwa.links.for_note(self.n.rel)],
                         ["https://e.example/a", "https://e.example/b", "https://e.example/c"])

    def test_a_secret_nobody_sees_still_holds_the_note(self):
        with open(self.path, "a") as f:
            f.write("\n<!-- the box is 192.168.1.20 -->\n")
        niwa.garden.revision += "x"
        self.assertFalse(niwa.garden.get("Notes/Veiled").published)

    def test_reading_html_the_way_the_page_does(self):
        import visible
        for body in ("Plain *text*, a < b, `<b>` no.\n", "    <!-- indented code -->\n\nx", "An unclosed <!-- comment\n\nstays.",
                     "<https://a.example> <me@a.example>", "```\n<script>x</script>\n```\n", "[a]: https://a.example\n\n[x][a]\n"):
            v = visible.read(body)
            self.assertEqual((v.markdown, v.plain, v.hidden, v.exact), (body, body, [], True), body)
        for body, markdown, plain in (
                ("a <!-- x --> b", "a b", "a b"),
                ("one\n<!-- x -->\ntwo", "one\n\ntwo", "one\n\ntwo"),
                ("one\n\n<!-- x -->\n\ntwo", "one\n\ntwo", "one\n\ntwo"),
                ("`<form>` <form>x</form> y", "`<form>` y", "`<form>` y"),
                ("<form><form>x</form>x</form>y", "y", "y"),
                ("text <textarea>x\n\nx", "text ", "text "),                              # never closed: the rest, as there
                ("<b>Bold</b> <img src=\"https://a.example/i.png\" alt=\"I\">", None, "Bold ![I](https://a.example/i.png)"),
                ("one<br>two", None, "one two")):
            v = visible.read(body)
            self.assertEqual((v.markdown, v.plain, v.exact), (markdown if markdown is not None else body, plain, True), body)
        for body, plain in (("- [x]: zqhidden\n- b", "- \n- b"), ("> [x]: zqhidden\n> b", "> \n> b"),
                            ("1. a\n\n    [x]: https://zqhidden.example 'zqhidden'\n", None), ("> - [x]: zqhidden", None),
                            ("- a\n\n    > [x]: zqhidden\n", None), ("> [x]:\n> zqhidden\n", None), ("* [x y]: <zqhidden> (zqhidden)", None),
                            ("- [ ] `[x]` b\n\n[x]: zqhidden\n", None), ("[a\nb]: zqhidden\n\ntext", None), ("+ + [x]: zqhidden", None),
                            ("[x]: \n%%\n\nA%\n    b\n%%\n%%%\n>  c\n```\nd%%%%zqhidden`e\n> f", None),
                            ("<!--a[x]: \n```\n[x]: <b>--><!--\n    zqhidden-->g\n~~~\n", None),
                            ("\t[x]:\n[x]:\n    zqhidden\n# h", None)):
            v = visible.read(body)                                                      # 0.26.0: unused, in a list or a quote
            self.assertNotIn(self.HID, visible.page_html(body), body)
            self.assertNotIn(self.HID, v.plain + v.markdown if v.exact else v.plain, body)
            self.assertEqual(v.plain if plain else None, plain, body)
        for body in ("- [x]: https://a.example\n- [b][x]\n", "- [x] done\n- [ ]: to do later\n", "See [1]: this.\n", "- `[x]: y`\n",
                     "    [x]: y\n", "```\n[x]: y\n```\n", "[[Note]]: text\n"):
            v = visible.read(body)
            self.assertEqual((v.markdown, v.plain, v.exact), (body, body, True), body)
        with mock.patch.object(visible, "without", lambda body, hidden: body + "!"):    # should the two ever differ,
            v = visible.read("one <!-- x --> two **b**")                                  # the page's own text it is
            self.assertEqual((v.exact, v.plain.strip()), (False, "one  two b"))


class PublicBindTest(unittest.TestCase):
    """A mode that believes a login header refuses to start on a non-loopback bind without NIWA_TRUSTED_PROXIES: anyone
    who reaches the port (another container on the network, a LAN peer) could send the header, publish writes included."""
    APP = os.path.join(HERE, "..", "app")
    NOGON = dict(NIWA_AUTH="nogon", NIWA_AUTH_SIGNIN_URL="https://nogon.test/machiya/signin", NIWA_NOGON_USERS="owner",
                  NIWA_PUBLIC_URL="https://niwa.test", NIWA_USERS="owner@test")

    def run_niwa(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_AUTH", "NIWA_BIND", "NIWA_TRUSTED", "NIWA_USERS",
                                                                          "NIWA_HISTER", "NIWA_NOGON", "NIWA_PUBLIC_URL", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(TMP, "bind-start", "niwa.sqlite3"), **extra)
        return subprocess.run([sys.executable, "-c", "import niwa; print(niwa.AUTH, niwa.BIND)"], cwd=self.APP, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_the_tailscale_gate_refuses_a_public_bind(self):
        r = self.run_niwa(NIWA_USERS="owner@test")                                  # no NIWA_BIND: 0.0.0.0
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)
        r = self.run_niwa(NIWA_USERS="owner@test", NIWA_BIND="0.0.0.0", NIWA_BIND_BEHIND_PROXY="1")
        self.assertNotEqual(r.returncode, 0)                                        # the flag alone can't tell the proxy
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)
        r = self.run_niwa(NIWA_USERS="owner@test", NIWA_BIND="0.0.0.0", NIWA_TRUSTED_PROXIES="192.0.2.10/32")
        self.assertEqual((r.returncode, r.stdout.strip().splitlines()[-1]), (0, "tailscale 0.0.0.0"), r.stderr)
        for bind in ("127.0.0.1", "::1", "localhost"):
            r = self.run_niwa(NIWA_USERS="owner@test", NIWA_BIND=bind)
            self.assertEqual(r.returncode, 0, (bind, r.stderr))
        r = self.run_niwa(NIWA_AUTH="open", NIWA_BIND="0.0.0.0")                    # open mode has its own Host allow-list
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_nogon_with_the_tailscale_fallback_needs_the_proxy_too(self):
        r = self.run_niwa(NIWA_BIND="0.0.0.0", **self.NOGON)                       # the fallback defaults to tailscale
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_AUTH_FALLBACK=tailscale", r.stderr)
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)
        r = self.run_niwa(NIWA_BIND="0.0.0.0", NIWA_AUTH_FALLBACK="tailscale", NIWA_BIND_BEHIND_PROXY="1", **self.NOGON)
        self.assertNotEqual(r.returncode, 0)
        r = self.run_niwa(NIWA_BIND="0.0.0.0", NIWA_TRUSTED_PROXIES="192.0.2.10", **self.NOGON)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_niwa(NIWA_BIND="0.0.0.0", NIWA_AUTH_FALLBACK="none", NIWA_AUTH_URL="http://nogon-login:8081", **self.NOGON)
        self.assertEqual(r.returncode, 0, r.stderr)                                 # no header is believed
        r = self.run_niwa(NIWA_BIND="127.0.0.1", **self.NOGON)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_bad_trusted_proxy_refuses_to_start(self):
        r = self.run_niwa(NIWA_USERS="owner@test", NIWA_BIND="0.0.0.0", NIWA_TRUSTED_PROXIES="nonsense")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_TRUSTED_PROXIES", r.stderr)


class SpeedTest(unittest.TestCase):
    """The performance pass: what makes a page slow is done once, not on every request."""
    OWNER = {"Tailscale-User-Login": "owner@test"}

    def raw(self, path, **headers):
        r = urllib.request.Request(BASE + path, headers=dict(self.OWNER, **headers))
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, resp.headers, resp.read()

    def test_a_big_page_is_gzipped_for_a_client_that_accepts_it(self):
        import gzip
        _, plain_headers, plain = self.raw("/queue")
        self.assertGreater(len(plain), 1024)
        self.assertNotIn("Content-Encoding", plain_headers)                       # no Accept-Encoding: as before
        _, headers, packed = self.raw("/queue", **{"Accept-Encoding": "gzip, deflate, br"})
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertIn("Accept-Encoding", headers["Vary"])
        self.assertEqual(headers["Content-Length"], str(len(packed)))
        self.assertLess(len(packed), len(plain))
        self.assertEqual(gzip.decompress(packed), plain)
        for refuse in ("identity", "gzip;q=0", "br"):
            self.assertNotIn("Content-Encoding", self.raw("/queue", **{"Accept-Encoding": refuse})[1], refuse)
        _, headers, _ = self.raw("/static/niwa.css", **{"Accept-Encoding": "gzip"})        # versioned files too, cache headers kept
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertIn("max-age", headers["Cache-Control"])
        _, headers, body = self.raw("/manifest.webmanifest", **{"Accept-Encoding": "gzip"})
        self.assertIn("Sec-CH-Prefers-Color-Scheme", headers["Vary"])                       # one Vary, merged
        self.assertIn("Accept-Encoding", headers["Vary"])
        self.assertEqual(len(headers.get_all("Vary")), 1)

    def test_a_small_body_and_a_binary_are_left_alone(self):
        _, headers, _ = self.raw("/api/status", **{"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", headers)                              # under 1 KB: not worth it
        _, headers, _ = self.raw("/static/icons/niwa-192.png", **{"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", headers)

    def test_big_compressed_bodies_are_kept_not_recompressed(self):
        big = (b"x" * 100 + b"\n") * 4000
        niwa.GZ_CACHE.clear()
        first = niwa.gzip_cached(big)
        self.assertIs(niwa.gzip_cached(big), first)
        for i in range(niwa.GZ_KEEP + 3):
            niwa.gzip_cached(bytes([i]) * (niwa.GZ_BIG + 1))
        self.assertLessEqual(len(niwa.GZ_CACHE), niwa.GZ_KEEP)

    def test_the_scan_runs_once_per_text(self):
        g = niwa.garden
        g.index()
        n = next(x for x in g.notes.values() if not x.published)
        first = g.scan_hits(n)
        self.assertIs(g.scan_hits(n), first)                                       # the Queue scans every note, every view
        old = n.text
        try:
            n.text = old + "\nA stray address 192.168.4.5 in the text.\n"
            changed = g.scan_hits(n)
            self.assertIsNot(changed, first)
            self.assertTrue(any(label == "LAN or tailnet address" for _, label, _ in changed))
        finally:
            n.text = old
        self.assertEqual(g.scan_hits(n), first)

    def test_the_vault_is_indexed_once_for_everyone_who_asks_after_a_pull(self):
        from vaultkit.vault import Vault
        g, calls, real = niwa.garden, [], Vault.index
        g.index()
        revision = g.revision

        def slow_index(self):
            calls.append(threading.current_thread().name)
            time.sleep(0.3)                     # long enough for every thread below to be waiting on the lock
            return real(self)
        try:
            with mock.patch.object(Vault, "index", slow_index):
                g.revision = revision + "-pulled"
                threads = [threading.Thread(target=g.published) for _ in range(8)]
                [t.start() for t in threads]
                [t.join(30) for t in threads]
            self.assertEqual(len(calls), 1, calls)
            self.assertEqual(g._applied, revision + "-pulled")                     # holds worked out before anyone is let in
            with mock.patch.object(Vault, "index", slow_index):
                calls.clear()
                niwa.on_pull(revision + "-again")                                  # the sync thread indexes, not a request
                self.assertEqual((len(calls), g._applied), (1, revision + "-again"))
                g.published()
                self.assertEqual(len(calls), 1)
        finally:
            g.revision = revision
            g.index()


class LogTest(unittest.TestCase):
    """A log line names the request without its query: search terms and sign-in codes are the visitor's, not the log's."""
    def test_log_line_drops_the_query(self):
        line = niwa.log_line('"%s" %s %s', ("GET /search?q=zebra+secret&code=mhc_abc123 HTTP/1.1", "200", "-"))
        self.assertEqual(line, '"GET /search HTTP/1.1" 200 -')
        self.assertEqual(niwa.log_line("code %d, message %s", (400, "Bad request ('GET /x?code=mhc_zz HTTP/1.1')")),
                         "code 400, message Bad request ('GET /x HTTP/1.1')")
        self.assertEqual(niwa.log_line("no args %s %d", ("x",)), "no args %s %d")           # a mismatched call never raises
        self.assertLessEqual(len(niwa.log_line("%s", ("a" * 1000,))), 300)

    def test_the_owners_listener_logs_no_query(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(req("/search?q=zebracrossing&code=mhc_sentinel")[0], 200)
        out = err.getvalue()
        self.assertIn("GET /search HTTP/1.1", out)
        self.assertNotIn("zebracrossing", out)
        self.assertNotIn("mhc_sentinel", out)


class TrustedProxiesTest(unittest.TestCase):
    """NIWA_TRUSTED_PROXIES: identity headers count only from the listed peers; unset, from anyone as before."""

    def test_parse_and_match(self):
        self.assertEqual(niwa.trusted_proxies(None), ())
        self.assertEqual(niwa.trusted_proxies(" , "), ())
        nets = niwa.trusted_proxies("192.0.2.10/32, 10.220.0.0/24,fd00::1")
        self.assertEqual([str(n) for n in nets], ["192.0.2.10/32", "10.220.0.0/24", "fd00::1/128"])
        for bad in ("192.0.2.10/33", "proxy", "192.0.2.10 192.0.2.11"):
            with self.assertRaises(SystemExit):
                niwa.trusted_proxies(bad)
        self.assertTrue(niwa.peer_trusted("192.0.2.10", nets))
        self.assertTrue(niwa.peer_trusted("10.220.0.77", nets))
        self.assertTrue(niwa.peer_trusted("::ffff:192.0.2.10", nets))            # an IPv4-mapped peer
        self.assertTrue(niwa.peer_trusted("fd00::1", nets))
        self.assertFalse(niwa.peer_trusted("192.0.2.11", nets))
        self.assertFalse(niwa.peer_trusted("", nets))
        self.assertTrue(niwa.peer_trusted("203.0.113.9", ()))                    # unset: everyone, as before
        self.assertEqual(niwa.TRUSTED_PROXIES, ())                              # the suite runs without it
        self.assertIn("Remote-User", niwa.IDENTITY_HEADERS)

    def test_the_owner_gate_ignores_an_untrusted_peers_login(self):
        self.assertEqual(req("/")[0], 200)                                      # unset: the header counts
        with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("192.0.2.10/32")):
            self.assertEqual(req("/")[0], 403)                                  # 127.0.0.1 isn't the proxy
            self.assertEqual(req("/publish", {"rel": "Notes/Paper lanterns.md", "on": "1", "confirm": "1"})[0], 403)
            self.assertEqual(json.loads(req("/api/status")[1])["auth"], niwa.AUTH)   # open routes still answer
        with mock.patch.object(niwa, "TRUSTED_PROXIES", niwa.trusted_proxies("127.0.0.1/32")):
            self.assertEqual(req("/")[0], 200)


class PublicGardenTest(unittest.TestCase):
    """The public garden (NIWA_PUBLIC_PORT): published notes for anyone, and nothing that is the owner's."""
    SENTINELS = ("kura.sentinel", "konbini.sentinel", "nogon.sentinel", "shiori.sentinel", "machiya.sentinel",
                 "blog.sentinel")

    BLOG = ("Washi glue", "The first lantern", "A stand for the lantern", "Night market", "Folding a paper lantern",
            "Bamboo ribs", "Old workshop notes", "Choosing washi", 'href="/blog"', "_drafts", "_posts")  # the blog's, with one on

    @classmethod
    def setUpClass(cls):
        import blog
        cls.server = niwa.ThreadingHTTPServer(("127.0.0.1", 0), niwa.make_public_handler())
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.port = cls.server.server_address[1]
        _, url = demo_blog(tempfile.mkdtemp(dir=TMP))
        cls.blog = blog.BlogRepo(url, os.path.join(TMP, "public-blog.git"))
        assert cls.blog.sync(), cls.blog.error

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        import blogpublish
        root = niwa.garden.root
        self.made = [
            write_note("Notes/Public lantern.md", "---\ntitle: Public lantern\npublish: true\ntags: [topic/retro]\n---\n"
                       "Made with [[Lantern]] and [[Secret plan|a plan]]. ![[lantern.png]] See https://dead.example/x\n\n"
                       "Also [the live page](https://live.example/y).\n"),
            write_note("Notes/Secret plan.md", "---\ntitle: Secret plan\n---\nNot for anyone. ![[secret.png]]\n"),
            write_note("Notes/Held.md", "---\ntitle: Held note\npublish: true\n---\nThe box is at 192.168.1.20.\n"),
            # the demo blog's live "Choosing washi" cites it with a [[wikilink]]: "Cited in the Blog", the owner's only
            write_note("Notes/Glue and paste.md", "---\ntitle: Glue and paste\npublish: true\n---\nWheat paste.\n"),
        ]
        os.makedirs(os.path.join(root, "Private"), exist_ok=True)
        self.made.append(write_note("Private/Diary.md", "---\ntitle: Diary\npublish: true\n---\nDear diary.\n"))
        self.made.append(os.path.join(root, "Notes", "secret.png"))
        with open(self.made[-1], "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
        niwa.state.link_set("https://dead.example/x", status="dead", notes="Notes/Public lantern.md",
                            archive_url="https://web.archive.org/web/2026/https://dead.example/x",
                            private_url="https://nogon.sentinel.example/copy", private_at="2026-09-01")
        niwa.state.link_set("https://live.example/y", status="live", notes="Notes/Public lantern.md",
                            archive_url="https://web.archive.org/web/2026/https://live.example/y", archived_at="2026-09-02")
        self.private = niwa.garden.private
        niwa.garden.private = ("Private/",)
        niwa.garden.revision += "x"
        card = {"board": "wip", "slug": "public-lantern", "post_url": "https://blog.sentinel.example/p", "next": "x"}
        self.patches = [
            mock.patch.object(niwa, "GARDEN_URL", "https://garden.example"),
            mock.patch.object(niwa.shell, "GARDEN_URL", "https://garden.example"),      # the owner's "public page" link
            mock.patch.object(niwa.shell, "KURA_URL", "https://kura.sentinel.example"),
            mock.patch.object(niwa.shell, "BOARD_URL", "https://konbini.sentinel.example"),
            mock.patch.object(niwa.garden.konbini, "cards_by_path", lambda *a, **k: {"Notes/Public lantern.md": card}),
            mock.patch.dict(os.environ, MACHIYA_ROOMS="shiori=https://shiori.sentinel.example,"
                                                      "machiya=https://machiya.sentinel.example"),
            mock.patch.object(niwa, "blog", self.blog),                                   # a blog, with previews
            mock.patch.object(niwa.shell, "BLOG", True),
            mock.patch.object(niwa, "BLOG_PREVIEW", "https://blog.sentinel.example/preview"),
            mock.patch.object(niwa, "BLOG_PUBLIC", "https://blog.sentinel.example/public"),
            mock.patch.object(niwa, "blog_publisher", blogpublish.Publisher(self.blog, "/keys/blog.sentinel")),   # Publish on
            # a day when the demo blog has a live and a held post in the stream's 30 days (0.24.0)
            mock.patch.object(niwa.stream, "today", lambda: __import__("datetime").date(2026, 12, 20)),
            # Promote to post (0.25.0): Glue and paste became the draft Night market, so its owner page says so
            mock.patch.object(niwa.state, "promoted", lambda slug: {"draft": "_drafts/Night market.md", "sha": "a" * 40,
                                                                    "at": "2026-12-20T00:00:00Z"}
                              if slug == "Notes/Glue and paste" else None),
            mock.patch.object(self.blog, "follow", lambda since, draft: ("draft", draft)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        niwa.garden.private = self.private
        for path in self.made:
            os.remove(path)
        niwa.state.db.execute("DELETE FROM links WHERE url IN (?, ?)", ("https://dead.example/x", "https://live.example/y"))
        niwa.state.db.commit()
        niwa.state.links_version += 1
        niwa.garden.revision += "x"

    def get(self, path, method="GET", headers=(), raw=False):
        import socket
        head = "".join("%s: %s\r\n" % kv for kv in (("Host", "evil.example"),) + tuple(headers))
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as c:
            c.sendall(("%s %s HTTP/1.0\r\n%s\r\n" % (method, path, head)).encode())
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
        top, _, rest = data.partition(b"\r\n\r\n")
        lines = top.decode("latin-1").split("\r\n")
        hdrs = {}
        for line in lines[1:]:
            if ": " in line:
                k, v = line.split(": ", 1)
                hdrs.setdefault(k.lower(), []).append(v)
        return int(lines[0].split()[1]), hdrs, rest if raw else rest.decode("utf-8", "replace")

    def test_a_remote_image_in_a_note_waits_for_a_click_everywhere_but_gemini_and_gopher(self):
        """v0.29 (owner, 2026-10-08): opening a note must not tell another site; the image loads on "Load image". Images
        from the vault are unchanged; gemini and gopher never show an image."""
        note = write_note("Notes/Pictures.md", "---\ntitle: Pictures\npublish: true\n---\n"
                          "A remote ![the sea](https://img.example.org/sea.png) and a vault ![[lantern.png]] image.\n")
        self.made.append(note)
        for label, body in (("public", self.get("/n/Notes/Pictures")[2]), ("owner", req("/n/Notes/Pictures")[1])):
            self.assertIn('<span class="remote-img" data-src="https://img.example.org/sea.png" data-alt="the sea">', body, label)
            self.assertIn('class="remote-img-load">Load image</button>', body, label)
            self.assertNotIn('<img src="https://img.example.org', body, label)         # nothing is fetched until the click
            self.assertRegex(body, r'<img src="/a/Notes/lantern\.png\?v=[0-9a-f]{12}" alt="lantern\.png">', label)   # the vault's own
        import smallweb
        gem = smallweb.to_gemtext(niwa.garden, niwa.garden.get("Notes/Pictures"))
        self.assertNotIn("Load image", gem)                                           # gemini and gopher are text, as they were
        self.assertNotIn("remote-img", gem)

    def test_the_public_garden_is_gzipped_too(self):
        import gzip
        hdrs = (("Accept-Encoding", "gzip"),)
        _, h, plain = self.get("/")
        _, hz, packed = self.get("/", headers=hdrs, raw=True)
        self.assertEqual(hz["content-encoding"], ["gzip"])
        self.assertNotIn("content-encoding", h)
        self.assertNotIn("set-cookie", hz)
        self.assertEqual(gzip.decompress(packed).decode("utf-8", "replace"), plain)

    def test_a_header_value_with_a_line_break_never_reaches_the_wire_on_the_public_port_either(self):
        with mock.patch.object(niwa, "static_file", lambda n, q: (200, "body", "text/css", [("X-Test", "a\r\nInjected: 1")])):
            status, hdrs, body = self.get("/static/niwa.css")
        self.assertEqual((status, body), (500, "internal error\n"))
        self.assertNotIn("injected", hdrs)
        self.assertNotIn("x-test", hdrs)
        self.assertEqual(self.get("/static/niwa.css")[0], 200)

    def test_the_public_home_is_the_reading_page_never_the_desk(self):
        status, _, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn('<main class="garden landing">', body)
        for owner in ('id="plant"', "Ready to Go Public", "Visitor View", "Held note", "Secret plan"):
            self.assertNotIn(owner, body)
        for path in ("/visit", "/queue"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_the_first_phone_tab_is_niwa_itself_on_both_listeners(self):
        """vaultkit 0.35: the tab bar's first tab is the app, its icon and name, to its home; public_tabbar does the same."""
        mark = '<span class="seal icon" data-room="niwa"'
        for who, body in (("owner", req("/stream")[1]), ("public", self.get("/stream")[2])):
            tabbar = body[body.index('<nav class="tabbar"'):]
            tabbar = tabbar[:tabbar.index("</nav>")]
            self.assertEqual(re.findall(r"<span>([^<]*)</span></a>", tabbar)[:3], ["Niwa", "Stream", "Tags"], who)
            self.assertTrue(re.search(r'<a href="/">%s' % re.escape(mark), tabbar), who)
            self.assertIn('<a href="/stream" class="here" aria-current="page">', tabbar, who)
        self.assertNotIn("Rooms", tabbar)                                             # the public garden has no Rooms tab

    def test_the_public_listener_logs_no_query(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(self.get("/search?q=zebracrossing")[0], 200)
        self.assertIn("GET /search HTTP/1.0", err.getvalue())
        self.assertNotIn("zebracrossing", err.getvalue())

    def test_the_owner_page_would_show_the_sentinels(self):
        _, body = req("/n/Notes/Public%20lantern")      # the owner's own port: the proof the sweep below means something
        for want in ("kura.sentinel", "konbini.sentinel", "nogon.sentinel", "blog.sentinel", "Tend",
                     'href="https://garden.example/n/Notes/Public%20lantern">Public Page</a>', 'href="/blog"'):
            self.assertIn(want, body)
        _, blog = req("/blog")
        for want in self.BLOG[:8] + ('href="/blog" class="here"', "blog.sentinel.example/preview/blog/2026/washi-glue/"):
            self.assertIn(want, blog)
        _, cited = req("/n/Notes/Glue%20and%20paste")
        self.assertIn('Cited in the Blog</h3><ul class="garden-list plain blogcited"><li><a href="https://blog.sentinel.'
                      'example/public/blog/2026/choosing-washi/">Choosing washi</a></li></ul>', cited)
        self.assertIn('Draft in the blog: <a href="/blog#blog-draft">Night market</a>', cited)        # Promote to post's
        self.assertIn('action="/blog/promote"', body)
        self.assertIn(">Promote to post</button>", body)
        _, owner_stream = req("/stream")          # the blog's entries, which the public /stream and gemini/gopher never show
        for want in ("posted to the blog", "Choosing washi", "blog.sentinel.example/public/blog/2026/choosing-washi/",
                     "waiting for approval", "Washi glue", "blog.sentinel.example/preview/blog/2026/washi-glue/"):
            self.assertIn(want, owner_stream)

    def test_public_pages_carry_nothing_of_the_owners(self):
        owner = (("Tailscale-User-Login", "owner@test"), ("Cookie", "theme=night; machiya_session=x"),
                 ("Authorization", "Bearer mch_x"), ("Remote-User", "owner"))
        for path in ("/", "/?type=project", "/n/Notes/Public%20lantern", "/n/Notes/Public%20lantern?preview=1",
                     "/n/Notes/Glue%20and%20paste", "/n/Notes/Glue%20and%20paste?preview=1",
                     "/n/MOC/Crafts", "/t/topic/retro", "/tags", "/stream", "/search?q=lantern", "/search?q=secret",
                     "/search?q=washi", "/feed.xml", "/robots.txt", "/nowhere", "/blog", "/blog/2026/washi-glue/"):
            for headers in ((), owner):           # an identity header or cookie changes nothing here
                status, hdrs, body = self.get(path, headers=headers)
                self.assertIn(status, (200, 404), path)
                self.assertNotIn("set-cookie", hdrs, path)
                for bad in self.SENTINELS + self.BLOG + ("Secret plan", "Held note", "192.168", "Diary", 'method="post"', "/queue",
                                             "/settings", "Tend", "synced", "/sw.js", "manifest", "evil.example",
                                             "Publish with", "Publish to garden", "Unpublish", "Preview", 'class="found',
                                             "posted to the blog", "waiting for approval", "ev-blog",
                                             "Cited in the Blog", "blogcited", "Linked from the garden",
                                             "Promote to post", "/blog/promote", "bpromote", "Draft in the blog",
                                             "Became a blog post", "_attachments"):
                    self.assertNotIn(bad, body, (path, bad))
        status, _, body = self.get("/n/Notes/Glue%20and%20paste")                 # the cited note is public, its citation not
        self.assertEqual((status, "Wheat paste." in body), (200, True))
        _, hdrs, body = self.get("/n/Notes/Public%20lantern")
        self.assertIn("Public lantern", body)
        self.assertIn('href="https://web.archive.org/web/2026/https://dead.example/x"', body)   # Wayback, never Nogon
        self.assertIn('name="niwa-public"', body)
        self.assertIn('<span class="seed" title="not in the garden">Lantern</span>', body)     # unpublished: plain text
        self.assertIn("public", hdrs["cache-control"][0])
        st, h, _ = self.get("/favicon.ico")
        self.assertEqual((st, h["content-type"][0], "set-cookie" in h), (200, "image/x-icon", False))      # the same sprout, no cookies
        self.assertIn('href="/static/icons/niwa.ico"', body)
        _, _, rss = self.get("/feed.xml")
        self.assertIn("<link>https://garden.example/n/", rss)                    # NIWA_GARDEN_URL, never Host

    def test_the_public_garden_has_no_publish_route(self):
        for path in ("/blog/publish", "/publish", "/blog/promote"):
            status, _, body = self.raw_post(path)
            self.assertIn(status, (403, 404, 405, 501), path)
            self.assertNotIn("Publish", body)
            self.assertNotIn("Promote", body)

    def raw_post(self, path):
        import socket
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as c:
            body = b"path=_drafts%2FNight+market.md&blob=x&confirm=1&slug=Notes%2FPublic+lantern&digest=x"
            c.sendall(b"POST %s HTTP/1.0\r\nHost: garden.example\r\nTailscale-User-Login: owner@test\r\n"
                      b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: %d\r\n\r\n%s"
                      % (path.encode(), len(body), body))
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        return int(head.split()[1]), head, rest.decode("utf-8", "replace")

    def test_gemini_and_gopher_carry_nothing_of_the_blog(self):
        for sel in ("", "/", "/tags", "/stream", "/t/topic/retro", "/n/Notes/Public%20lantern", "/n/MOC/Crafts", "/random",
                    "/n/Notes/Glue%20and%20paste",
                    "/blog", "/blog/2026/washi-glue/", "/n/_drafts/Night%20market", "/a/_drafts/x.png"):
            for proto, text in (("gemini", SweepFixesTest.gemini(sel or "/")), ("gopher", SweepFixesTest.gopher(sel))):
                for bad in self.SENTINELS + self.BLOG + ("/blog", "posted to the blog", "waiting for approval", "blog post",
                                                         "Cited in the Blog", "Promote to post", "Draft in the blog",
                                                         "_attachments"):
                    self.assertNotIn(bad, text, (proto, sel, bad))

    def test_the_header_keeps_the_markup_machiya_css_lays_out_as_one_row(self):
        """From 1100px machiya.css makes .topbar's children the header's own items (display: contents) and seats the
        .searchrow between the tabs and the tools, and caps .topbar > .subtitle: the owner's header and the public one
        (empty tools) both need that shape, and the subtitle a tag page's tag (a note's h1 names it, so no subtitle)."""
        for path in ("/", "/n/Notes/Public%20lantern", "/search?q=lantern"):
            for who, body in (("owner", req(path)[1]), ("public", self.get(path)[2])):
                head = body[body.index('<header class="top">'):body.index("</header>")]
                self.assertTrue(head.startswith('<header class="top"><div class="topbar"><a class="brand" href="/">'), (who, path))
                self.assertIn('</nav><div class="tools">', head)
                self.assertEqual(head.count('<div class="searchrow"><form class="search searchbar"'), 1, (who, path))
                self.assertIn('</div></div><div class="searchrow">', head)      # tools close, the top bar closes, then the pill
                if "subtitle" in head:
                    self.assertLess(head.index('class="subtitle"'), head.index('<nav class="nav">'), (who, path))
        head = self.get("/")[2]
        head = head[head.index('<header class="top">'):head.index("</header>")]
        self.assertIn('<div class="tools"></div>', head)                        # nothing of the owner's tools
        for gone in ("rooms", "iconbtn", "/settings", "/queue"):
            self.assertNotIn(gone, head)
        owner = req("/")[1]
        self.assertIn('class="iconbtn gear"', owner[owner.index('<header class="top">'):owner.index("</header>")])
        for note in (req("/n/Notes/Public%20lantern")[1], self.get("/n/Notes/Public%20lantern")[2]):
            head = note[note.index('<header class="top">'):note.index("</header>")]
            self.assertNotIn('class="subtitle"', head)                          # the h1 names the note, once
            self.assertEqual(note.count(">Public lantern</"), 1)
            self.assertIn("<h1>Public lantern</h1>", note)
        self.assertIn('<span class="subtitle">topic/retro</span>', self.get("/t/topic/retro")[2])    # a tag page has no h1

    def test_a_notes_meta_line_names_its_type_only_when_it_says_something(self):
        for body in (req("/n/Notes/Public%20lantern")[1], self.get("/n/Notes/Public%20lantern")[2]):
            self.assertNotIn('class="ntype"', body)                            # a plain note: no "note" label
        self.assertIn('<span class="ntype">map</span>', self.get("/n/MOC/Crafts")[2])
        self.assertIn('<span class="ntype">project</span>', req("/n/Projects/Lantern")[1])

    def test_the_installed_apps_back_button_shortens_the_title_so_the_one_row_header_holds(self):
        """machiya.css caps .topbar > .subtitle at clamp(96px, 14vw, 320px) from 1100px; niwa.js prepends a 36px back
        button in an installed app (and it takes a 16px gap with a -8px margin), so niwa.css takes 44px off the cap there."""
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "niwa.css")) as f:
            css = f.read()
        self.assertIn("@media (min-width: 1100px) { .topbar > .back ~ .subtitle { max-width: calc(clamp(96px, 14vw, 320px) - 44px); } }",
                      css)
        shared = os.path.join(os.path.dirname(__file__), "..", "app", "vaultkit", "ui", "machiya.css")
        with open(shared) as f:
            shared_css = f.read()
        self.assertIn(".topbar > .subtitle { flex: 0 1 auto; max-width: clamp(96px, 14vw, 320px); }", shared_css)
        self.assertIn("width: clamp(180px, 75vw - 540px, 420px); min-width: 150px;", shared_css)     # the pill, v0.31.2
        self.assertIn("form.search.searchbar input:focus-visible { outline: 2px solid var(--room); outline-offset: -2px; }",
                      shared_css)                                                        # one ring on the edge, v0.31.3
        self.assertIn("form.search.searchbar input { width: 100%; max-width: none; height: 44px;", shared_css)   # annai's, v0.35
        self.assertIn("background: var(--card); color: var(--menu-fg, var(--fg)); font: inherit; font-size: 16px;", shared_css)
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "vaultkit", "ui", "machiya.js")) as f:
            self.assertIn('foot.style.marginTop = parseFloat(getComputedStyle(foot).marginTop) + gap + "px"', f.read())   # v0.31.3
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "niwa.css")) as f:
            self.assertNotIn(".foot", f.read())                                          # the footer's place is machiya.js's

    def test_the_installed_iphone_header_keeps_the_back_button_beside_the_search_box(self):
        """The installed app's phone header hides everything in .topbar but the tools and niwa.js's back button (vaultkit
        0.34.1; 0.34.0 hid the button too), which sits at the left of the box. Its look is machiya.css's (vaultkit 0.44.3), so
        niwa.css has no .back rule of its own to hide it."""
        shared = os.path.join(os.path.dirname(__file__), "..", "app", "vaultkit", "ui", "machiya.css")
        with open(shared) as f:
            css = f.read()
        self.assertIn("header.top:has(> .searchrow) > .topbar > :not(.tools, .back),", css)
        self.assertIn("header.top:has(> .searchrow) > .topbar > .back { order: 0; flex: none; margin-bottom: 8px; }", css)
        self.assertIn(".topbar > .back { display: inline-flex;", css)
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "niwa.css")) as f:
            self.assertNotRegex(f.read(), r"(?m)^\s*\.back\s*\{")

    def test_a_live_link_keeps_its_original_with_an_archive_link_beside_it(self):
        want = ('<a href="https://live.example/y">the live page</a> <a class="arch" title="Archived copy from 2026-09-02" '
                'href="https://web.archive.org/web/2026/https://live.example/y">archive.org</a>')
        self.assertIn(want, self.get("/n/Notes/Public%20lantern")[2])            # the public garden
        self.assertIn(want, req("/n/Notes/Public%20lantern")[1])                 # and the owner's page
        gem = SweepFixesTest.gemini("/n/Notes/Public%20lantern")
        self.assertIn("=> https://live.example/y the live page\n"
                      "=> https://web.archive.org/web/2026/https://live.example/y the live page (archive.org)\n", gem)
        self.assertIn("=> https://dead.example/x https://dead.example/x (dead link)\n"
                      "=> https://web.archive.org/web/2026/https://dead.example/x https://dead.example/x (archive.org)", gem)
        self.assertNotIn("nogon.sentinel", gem)
        gopher = SweepFixesTest.gopher("/n/Notes/Public lantern")
        self.assertIn("https://web.archive.org/web/2026/https://live.example/y", gopher)

    def test_only_published_notes_and_their_images(self):
        for path in ("/n/Notes/Secret%20plan", "/n/Notes/Held", "/n/Private/Diary", "/n/Projects/Lantern",
                     "/n/Notes/Secret%20plan?preview=1", "/a/Notes/secret.png", "/a/Archive/old.png"):
            self.assertEqual(self.get(path)[0], 404, path)
        status, hdrs, _ = self.get("/a/Notes/lantern.png")
        self.assertEqual(status, 200)
        self.assertIn("sandbox", hdrs["content-security-policy"][0])
        for path in ("/queue", "/settings", "/signin", "/signout", "/theme?set=night", "/api/status", "/api/prefs",
                     "/api/suggestions", "/api/offline", "/api/changelog", "/sw.js", "/manifest.webmanifest", "/offline",
                     "/blog", "/blog/2026/washi-glue/"):
            self.assertEqual(self.get(path)[0], 404, path)
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            for path in ("/publish", "/meta", "/dismiss", "/api/suggest", "/api/prefs", "/signin", "/"):
                status, hdrs, _ = self.get(path, method)
                self.assertEqual(status, 405, (method, path))
                self.assertEqual(hdrs["allow"], ["GET, HEAD"])
        status, hdrs, _ = self.get("/random")
        self.assertEqual(status, 302)
        self.assertTrue(hdrs["location"][0].startswith("/n/"))

    def test_search_is_rate_limited_per_address(self):
        with mock.patch.object(niwa, "SEARCH_LIMIT", niwa.RateLimit(2, 60)):
            self.assertEqual([self.get("/search?q=lantern")[0] for _ in range(3)], [200, 200, 429])
            self.assertEqual(self.get("/")[0], 200)                                 # only searches count
        limit = niwa.RateLimit(1, 60)
        self.assertTrue(limit.allow("a") and limit.allow("b"))
        self.assertFalse(limit.allow("a"))

    def test_indexing_is_on_unless_turned_off(self):
        status, hdrs, body = self.get("/robots.txt")
        self.assertEqual((status, body), (200, "User-agent: *\nAllow: /\n"))
        self.assertNotIn("x-robots-tag", hdrs)
        self.assertNotIn('name="robots"', self.get("/")[2])
        with mock.patch.object(niwa, "NOINDEX", True), mock.patch.object(niwa.shell, "NOINDEX", True):
            status, hdrs, body = self.get("/robots.txt")
            self.assertEqual(body, "User-agent: *\nDisallow: /\n")
            status, hdrs, body = self.get("/")
            self.assertEqual(hdrs["x-robots-tag"], ["noindex"])
            self.assertIn('<meta name="robots" content="noindex">', body)

    def test_garden_url_is_an_origin(self):
        self.assertEqual(niwa.public_url("https://garden.example/", "NIWA_GARDEN_URL"), "https://garden.example")
        with self.assertRaises(SystemExit) as cm:
            niwa.public_url("https://garden.example/notes", "NIWA_GARDEN_URL")
        self.assertIn("NIWA_GARDEN_URL", str(cm.exception))
        self.assertEqual(niwa.PUBLIC_PORT, 0)                                       # off unless set


class PublicCopyTest(unittest.TestCase):
    """What a visitor reads, rendered from the sample vault: the public pages' own words (the intro, headings, labels,
    the footer), the feed's description and the Gemini and Gopher front pages. A visitor has no vault and doesn't
    know the stack, so the copy never says "vault", credits itself ("Built with", "Powered by"), shows an emoji or
    uses the marketing words machiya's docs/voice.md bans. The notes' own text (a body, a summary) is the owner's
    writing and is left out. The desk and Settings are the owner's and aren't checked."""
    BANNED = re.compile(r"\bvault|\bbuilt with\b|\bpowered by\b|\b(?:seamless|effortless|powerful|empower|unlock|supercharge)",
                        re.I)
    EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️]")
    SKIP = {"nbody", "snippet"}           # a note's body and its summary: the owner's words
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        vault = os.path.join(cls.tmp, "vault")
        subprocess.run([os.path.join(HERE, "..", "tools", "demo-vault"), vault], check=True, capture_output=True)
        g = niwa.Garden(vault, "personal", niwa.state)
        g.deny, g.links, g.konbini, g.nogon = niwa.garden.deny, niwa.garden.links, niwa.garden.konbini, None
        g.revision = git(vault, "rev-parse", "HEAD").strip()
        g._apply_private()
        cls.sample = g
        cls.server = niwa.ThreadingHTTPServer(("127.0.0.1", 0), niwa.make_public_handler())
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.patches = [mock.patch.object(niwa, "garden", self.sample),
                        mock.patch.object(niwa, "GARDEN_URL", "https://garden.example")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def page(self, path):
        url = "http://127.0.0.1:%d%s" % (self.server.server_address[1], path)
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.read().decode("utf-8")

    def words(self, page):
        """The page's own visible words and labels (text, title, alt, aria-label, placeholder), without scripts,
        styles or the notes' own text."""
        from html.parser import HTMLParser
        skip, out = self.SKIP, []

        class Words(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []          # one flag per open element: is it hidden?

            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                hidden = bool(skip & set((a.get("class") or "").split())) or tag in ("script", "style")
                if not any(self.stack) and not hidden:
                    out.extend(a[k] for k in ("title", "alt", "aria-label", "placeholder") if a.get(k))
                if tag not in PublicCopyTest.VOID:
                    self.stack.append(hidden)

            def handle_endtag(self, tag):
                if tag not in PublicCopyTest.VOID and self.stack:
                    self.stack.pop()

            def handle_data(self, data):
                if not any(self.stack):
                    out.append(data)

        Words().feed(page)
        return " ".join(" ".join(out).split())

    def assertClean(self, text, where):
        self.assertIsNone(self.BANNED.search(text), (where, self.BANNED.findall(text), text[:300]))
        self.assertEqual(self.EMOJI.findall(text), [], where)

    def test_the_checks_catch_what_they_are_for(self):
        for bad in ("Notes from the vault", "Built with Niwa", "Powered by Machiya", "A seamless garden", "Unlock it",
                    "Grow \U0001F331", "Sun ☀️"):
            with self.assertRaises(AssertionError, msg=bad):
                self.assertClean(bad, bad)
        self.assertEqual(self.words('<p>Hi <div class="nbody"><p>my vault</p><img alt="x"></div> there</p>'), "Hi there")
        with mock.patch.object(niwa.gmodern, "INTRO", "Notes from the vault."):    # the intro is chrome, not a note
            self.assertIn("vault", self.words(self.page("/")))

    def test_the_public_pages_speak_to_a_visitor(self):
        notes = self.sample.published()
        self.assertGreater(len(notes), 5)                                   # the sample vault's garden, not an empty one
        paths = ["/", "/?type=map", "/?type=project", "/tags", "/stream", "/search", "/search?q=lantern",
                 "/search?q=zzzz", "/nowhere"]
        paths += ["/t/" + urllib.parse.quote(t) for t, _ in self.sample.tags()]
        paths += ["/n/" + urllib.parse.quote(n.slug) for n in notes]
        for path in paths:
            try:
                html = self.page(path)
            except urllib.error.HTTPError as err:                          # the 404 page is a page too
                html = err.read().decode("utf-8")
            self.assertClean(self.words(html), path)
        home = self.words(self.page("/"))
        self.assertIn("Notes, shared as they grow.", home)                  # no Garden.md in the sample: the default
        for label in ("RSS", "Gemini", "Gopher"):
            self.assertIn(label, home)                                      # the footer is checked too

    def test_the_feed_gemini_and_gopher_front_pages_speak_to_a_visitor(self):
        import xml.etree.ElementTree as ET
        channel = ET.fromstring(self.page("/feed.xml")).find("channel")
        self.assertEqual(channel.findtext("description"), "Notes, shared as they grow.")
        self.assertClean(" ".join([channel.findtext("title")] + [i.findtext("title") for i in channel.findall("item")]),
                         "feed")
        gemini = SweepFixesTest.gemini("/")
        self.assertIn("Notes, shared as they grow.", gemini)
        self.assertClean(gemini, "gemini /")
        gopher = SweepFixesTest.gopher("")
        self.assertIn("Notes, shared as they grow.", gopher)
        self.assertClean(gopher, "gopher menu")


class DeskTest(unittest.TestCase):
    """The owner's home is the desk: the notes to plant (the Queue's first few), the notes to tend, and what is left
    before the garden goes public. The garden's home as visitors see it is /visit."""

    def test_the_desk_plants_tends_and_readies_the_garden(self):
        status, headers, body = call("GET", "/", {"Tailscale-User-Login": "owner@test"})
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))       # unpublished notes: never on a device
        for part in ('id="plant"', 'id="tend"', 'id="ready"', ">Ready to Go Public <", 'href="/visit"'):
            self.assertIn(part, body)
        plant = body[body.index('id="plant"'):body.index('id="tend"')]
        self.assertIn('href="/n/Notes/Paper%20lanterns"', plant)                      # unpublished: to plant
        self.assertIn('<form class="qpub" method="post" action="/publish">', plant)
        self.assertNotIn('href="/n/MOC/Crafts"', plant)                                # in the garden: not planted again
        self.assertNotIn('class="pill"', body)                                         # the reading page's filter is /visit's
        self.assertIn("The public garden is off.", body)
        with mock.patch.object(niwa.shell, "GARDEN_URL", "https://garden.example"):
            self.assertIn('The public garden is on at <a href="https://garden.example/">', req("/")[1])

    def test_plant_lists_suggestions_first_and_links_the_queue_past_a_few(self):
        import gmodern
        g = niwa.garden
        g.index()                       # the notes as the desk sees them (it indexes first), not what a test left behind
        waiting = [n for ns in gmodern.queue_groups(g, {}, {}).values() for n in ns if n.rel not in g.held]
        last = sorted(waiting, key=lambda n: n.title.lower())[-1]
        order = gmodern.to_plant(g, {last.rel: {"who": "bot", "reason": "", "date": "2026-10-01"}}, {})
        self.assertEqual(order[0].rel, last.rel)
        with mock.patch.object(gmodern, "PLANT_ROWS", 1):
            body = req("/")[1]
        plant = body[body.index('id="plant"'):body.index('id="tend"')]
        self.assertEqual(plant.count('<li class="card qrow">'), 1)
        self.assertIn('<a class="seclink" href="/queue">All %d in the Queue</a>' % len(waiting), plant)

    def test_tend_names_why_a_note_asks_for_care(self):
        import datetime
        import gmodern
        path = write_note("Notes/Bare.md", "---\ntitle: Bare note\npublish: true\n---\nWrite to a@b.example.\n")
        try:
            n = niwa.garden.get("Notes/Bare")
            self.assertEqual(gmodern.care(niwa.garden, n), [("warn", "email address (1)"), ("info", "no summary")])
            body = req("/")[1]
            tend = body[body.index('id="tend"'):body.index('id="ready"')]
            self.assertIn('<a class="button" href="/n/Notes/Bare#tend">Tend</a>', tend)
            self.assertIn('<span class="chip chk-warn">email address (1)</span>', tend)
            ready = body[body.index('id="ready"'):]
            self.assertRegex(ready, r'<li class="todo">.*<b>No warnings on published notes</b>')
            self.assertIn('id="tend"', req("/n/Notes/Bare")[1])                       # where the Tend button lands
            seedling = next(x for x in niwa.garden.published() if niwa.garden.tended.get(x.rel))
            old = seedling.stage
            seedling.stage = "seedling"
            try:
                later = datetime.date.fromisoformat(niwa.garden.tended[seedling.rel]) + datetime.timedelta(days=90)
                self.assertIn(("info", "untended 90 days"), gmodern.care(niwa.garden, seedling, later))
                self.assertNotIn("untended", str(gmodern.care(niwa.garden, seedling, later - datetime.timedelta(days=31))))
            finally:
                seedling.stage = old
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_the_visitor_view_is_the_public_home_for_the_owner(self):
        body = req("/visit")[1]
        self.assertIn("<b>Visitor View</b>: the garden's home as visitors see it.", body)
        self.assertIn('<a class="pill" href="/visit" aria-current="page">', body)
        self.assertNotIn('id="plant"', body)
        self.assertNotIn('href="/n/Notes/Paper%20lanterns"', body)                    # published notes only
        self.assertIn('<b class="here">Garden</b>', body)


class HoldTest(unittest.TestCase):
    """A `publish: true` note whose scan finds errors is held back everywhere until the owner acknowledges them."""

    def setUp(self):
        self.path = write_note("Notes/Box.md", "---\ntitle: Box notes\npublish: true\n---\nThe box is at 192.168.1.20.\n")

    def tearDown(self):
        os.remove(self.path)
        niwa.garden.deny = None
        niwa.garden.revision += "x"
        niwa.sync.commit()          # its publish event in a batch of its own, not a later test's

    def publish(self, **extra):
        return req("/publish", dict({"rel": "Notes/Box.md", "on": "1"}, **extra))

    def test_held_until_acknowledged_then_held_again_by_a_new_finding(self):
        n = niwa.garden.get("Notes/Box")
        self.assertFalse(n.published)
        self.assertIn("Notes/Box.md", niwa.garden.held)
        self.assertNotIn("Box notes", niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden)))
        self.assertNotIn("Box", SweepFixesTest.gemini("/"))
        self.assertIn("51", SweepFixesTest.gemini("/n/Notes/Box")[:3])           # not found on gemini
        _, queue = req("/queue")
        self.assertIn("Held Back", queue)
        _, page = req("/n/Notes/Box")
        self.assertIn("Held back", page)
        self.assertIn("Publish with 1 error", page)                               # the button says what it accepts
        self.assertIn('<mark class="found found-error">192.168.1.20</mark>', page)   # the finding, in full, in the note
        ack = re.search(r'name="ack" value="([0-9a-f]{64})"', page).group(1)
        self.assertEqual(ack, niwa.garden.hold_digest(n))
        status, body = self.publish(confirm="1", ack="0" * 64)                   # not what was shown: shown again
        self.assertEqual(status, 200)
        self.assertFalse(niwa.garden.get("Notes/Box").published)
        desk = req("/")[1]
        tend = desk[desk.index('id="tend"'):desk.index('id="ready"')]
        self.assertIn('<a class="button" href="/n/Notes/Box">Review</a>', tend)      # held back: tended first
        self.assertLess(tend.index("Box notes"), tend.index('<li class="card qrow">', tend.index("Box notes")) if
                        tend.count('<li class="card qrow">') > 1 else len(tend))
        self.assertIn('<span class="chip chk-err">held back: 1 finding</span>', tend)
        self.assertNotIn("Box notes", desk[desk.index('id="plant"'):desk.index('id="tend"')])
        self.assertRegex(desk, r'<li class="todo">.*<b>Nothing held back by the scan</b>')
        status, _ = self.publish(confirm="1", ack=ack)
        self.assertEqual(status, 302)
        self.assertTrue(niwa.garden.get("Notes/Box").published)
        self.assertIn(ack, niwa.state.acks()["Notes/Box.md"])
        self.assertIn("Box notes", niwa.feed.rss("https://g.example", "Niwa", "", niwa.feed.notes(niwa.garden)))
        with open(self.path, "a") as f:
            f.write("Token: ghp_abcdefghijklmnop\n")                              # a new finding: held again
        niwa.garden.revision += "x"
        self.assertFalse(niwa.garden.get("Notes/Box").published)

    def test_an_acknowledgement_covers_the_secret_it_was_given_for(self):
        """0.25.1: the patterns stop at a token's first characters and a private key's first line, so the digest is of
        the whole lines (the whole key) and of how many there are."""
        front = "---\ntitle: Box notes\npublish: true\n---\n"
        key = "-----BEGIN OPENSSH PRIVATE KEY-----\n%s\n-----END OPENSSH PRIVATE KEY-----\n"

        def text(body):
            with open(self.path, "w") as f:
                f.write(front + body)
            niwa.garden.revision += "x"
            return niwa.garden.get("Notes/Box")
        shown = "Run it with tskey-auth-EXAMPLE.\n\n"
        n = text(shown + key % "example" + "\nThe end.\n")
        self.assertFalse(n.published)
        self.assertEqual(self.publish(confirm="1", ack=niwa.garden.hold_digest(n))[0], 302)
        self.assertTrue(niwa.garden.get("Notes/Box").published)
        self.assertTrue(text(key % "example" + "\nA new ending, and the lines moved.\n\n" + shown).published)
        for body in ("Run it with tskey-auth-k1REAL.\n\n" + key % "example",              # another token, the same match
                     shown + key % "cmVhbCBrZXk=",                                         # another key, the same first line
                     shown + shown + key % "example",                                      # one more of the same
                     shown + "-----BEGIN OPENSSH PRIVATE KEY-----\nexample\n\nThe end.\n"):   # no END: all that follows
            n = text(body)
            self.assertFalse(n.published, body)
            self.assertIn(n.rel, niwa.garden.held)
        old = niwa.garden_mod.hashlib.sha256("\n".join("%s\t%s" % f for f in niwa.garden.errors(n)).encode()).hexdigest()
        niwa.state.ack(n.rel, old, "owner")                                      # as 0.25.0 recorded it: lapsed
        niwa.garden.refresh_holds()
        self.assertFalse(niwa.garden.get("Notes/Box").published)

    def test_the_scan_reads_the_front_matter_the_garden_publishes(self):
        """0.25.1: the title, the summary (or the description that stands in for it) and the tags, as YAML gives them."""
        import garden as g
        niwa.garden.deny = g.deny_re(["workshop"])
        for front, label in (("title: Box at 192.168.1.20\n", "LAN or tailnet address"),
                             ('title: Box\nsummary: "Runs on 192.168.1.\\x320"\n', "LAN or tailnet address"),
                             ("title: Box\nsummary: >\n  Its key is\n  tskey-auth-EXAMPLE.\n", "token or private key"),
                             ("title: Box\ntags: [topic/box, topic/10.0.0.2]\n", "LAN or tailnet address"),
                             ("title: Box\ntags: workshop\n", g.DENY_LABEL)):
            with open(self.path, "w") as f:
                f.write("---\n%spublish: true\n---\nA plain box.\n" % front)
            niwa.garden.revision += "x"
            n = niwa.garden.get("Notes/Box")
            self.assertFalse(n.published, front)
            self.assertEqual([found for found, _ in niwa.garden.held[n.rel]], [label])
            self.assertEqual([(sev, found) for sev, found, _ in niwa.garden.scan_hits(n)], [("error", label)])
            self.assertIn("Publish with 1 error", req("/n/Notes/Box")[1])
        with open(self.path, "w") as f:                        # what isn't published (another key) doesn't count
            f.write("---\ntitle: Box\nhost: 192.168.1.20\npublish: true\n---\nMail a@b.example.\n")
        niwa.garden.revision += "x"
        n = niwa.garden.get("Notes/Box")
        self.assertTrue(n.published)
        self.assertEqual(niwa.garden.scan_hits(n), [("warn", "email address", ["a@b.example"])])

    def test_a_publish_without_errors_needs_no_acknowledgement(self):
        with open(self.path, "w") as f:
            f.write("---\ntitle: Box notes\npublish: true\n---\nA plain box.\n")
        niwa.garden.revision += "x"
        self.assertTrue(niwa.garden.get("Notes/Box").published)
        self.assertEqual(niwa.garden.hold_digest(niwa.garden.get("Notes/Box")), "")

    def test_deny_words_tailnet_names_and_emails(self):
        import garden as g
        with open(self.path, "w") as f:
            f.write("---\ntitle: Box notes\npublish: true\n---\nOn lantern-host.example-tail.ts.net, mail a@b.example. "
                    "The Workshop door.\n")
        niwa.garden.revision += "x"
        n = niwa.garden.get("Notes/Box")
        self.assertTrue(n.published)                                             # warnings never hold a note back
        labels = " ".join(m for _, m in niwa.garden.check(n))
        self.assertIn("tailnet name", labels)
        self.assertIn("email address", labels)
        niwa.garden.deny = g.deny_re(["workshop", " "])
        niwa.garden._apply_private()
        self.assertFalse(niwa.garden.get("Notes/Box").published)
        self.assertTrue(any(s == "error" and m.startswith(g.DENY_LABEL) for s, m in niwa.garden.check(n)))
        self.assertIsNone(g.deny_re(["", " "]))
        self.assertFalse(g.deny_re(["work"]).search("workshop"))                 # whole words only


def tearDownModule():
    SERVER.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class NogonNamesTest(unittest.TestCase):
    """0.20.0, the rename's stage 3 (Hister is now Nogon): only the NIWA_NOGON_* names and NIWA_AUTH=nogon are read. An
    old name on its own stops Niwa, naming the new one; beside its new name it is ignored and said once. /api/status
    and the link stats report "nogon" only."""

    CODE = ("import niwa; print(repr(niwa.nogon.api if niwa.nogon else None)); print(niwa.NOGON_SAVE); "
            "print(niwa.auth_mode('nogon'), niwa.auth_mode(' Nogon ')); s = niwa.status(); st = niwa.links.stats(); "
            "print('nogon' in s, 'hister' in s, 'nogon' in st, 'hister' in st)")

    def run_niwa(self, **extra):
        d = tempfile.mkdtemp(prefix="niwa-nogon-", dir=TMP)
        self.addCleanup(shutil.rmtree, d, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_HISTER_", "NIWA_NOGON_", "NIWA_AUTH"))}
        env.update(NIWA_BIND="127.0.0.1", NIWA_DB=os.path.join(d, "niwa.sqlite3"), **extra)
        app = os.path.join(HERE, "..", "app")
        return subprocess.run([sys.executable, "-c", self.CODE], cwd=app, env=env, capture_output=True, text=True,
                              timeout=60)

    def test_an_old_name_alone_stops_niwa_and_names_the_new_one(self):
        for old, value in (("NIWA_HISTER_URL", "http://h.example:4433"), ("NIWA_HISTER_PUBLIC", "https://h.example"),
                           ("NIWA_HISTER_SAVE", "1"), ("NIWA_HISTER_TOKEN_FILE", "/nonexistent/token")):
            r = self.run_niwa(**{old: value})
            self.assertNotEqual(r.returncode, 0, old)
            self.assertIn("niwa: %s is an old name and is no longer read: rename it %s" % (old, old.replace("HISTER", "NOGON")),
                          r.stderr)
            self.assertNotIn("Traceback", r.stderr)                     # a start-up refusal, not a crash
        r = self.run_niwa(NIWA_AUTH="hister")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("niwa: NIWA_AUTH=hister is an old name and is no longer read: use NIWA_AUTH=nogon", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        r = self.run_niwa(NIWA_AUTH="hister", NIWA_AUTH_SIGNIN_URL="https://nogon.test/machiya/signin",
                          NIWA_NOGON_USERS="owner", NIWA_PUBLIC_URL="https://niwa.test")
        self.assertIn("use NIWA_AUTH=nogon", r.stderr)
        r = self.run_niwa(NIWA_AUTH="nogon", NIWA_AUTH_SIGNIN_URL="https://nogon.test/machiya/signin",
                          NIWA_HISTER_USERS="owner", NIWA_PUBLIC_URL="https://niwa.test", NIWA_USERS="owner@test")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_HISTER_USERS is an old name and is no longer read: rename it NIWA_NOGON_USERS", r.stderr)

    def test_the_new_names_are_read_and_status_says_nogon_only(self):
        r = self.run_niwa(NIWA_NOGON_URL="http://n.example:4433", NIWA_NOGON_SAVE="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-4:], ["'http://n.example:4433'", "True", "nogon nogon", "True False True False"])
        self.assertNotIn("old name", r.stderr)
        r = self.run_niwa()
        self.assertEqual(r.stdout.splitlines()[-4:], ["None", "False", "nogon nogon", "True False True False"], r.stderr)

    def test_an_old_name_beside_its_new_one_is_ignored_and_said_once(self):
        r = self.run_niwa(NIWA_NOGON_URL="http://n.example:4433", NIWA_HISTER_URL="http://h.example:4433")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-4], "'http://n.example:4433'", r.stderr)
        self.assertEqual(r.stderr.count("NIWA_HISTER_URL: an old name, ignored (NIWA_NOGON_URL is set"), 1)
        r = self.run_niwa(NIWA_NOGON_URL="", NIWA_HISTER_URL="http://h.example:4433")     # set even empty, it wins
        self.assertEqual(r.stdout.splitlines()[-4], "None", r.stderr)

    def test_private_copy_says_nogon(self):
        sys.path.insert(0, os.path.join(HERE, "..", "app"))
        import gmodern
        with open(gmodern.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("Nogon copy", src)
        self.assertNotIn("Hister copy", src)


class ScanLinesTest(unittest.TestCase):
    """garden.scan_lines: the pre-publish scan by line and rule name, never holding the matched text (niwa check and
    the Blog tab show findings without the value)."""

    def test_every_check_has_a_rule_name_and_a_message(self):
        import garden as g
        self.assertEqual(sorted(g.RULES), sorted([label for _, label, _ in g.CHECKS] + [g.DENY_LABEL]))
        self.assertEqual(len({rule for rule, _ in g.RULES.values()}), len(g.RULES))        # one name each

    def test_an_obsidian_comment(self):
        """0.26.0: a pair of %%, or one that opens and never closes; not in code, a web address or after a number."""
        import check
        import garden as g
        want = "an Obsidian comment (%%): Obsidian hides this text"
        for body, lines in (("a %%b%% c", [4]), ("a\n\n%%\nb\n%%\nc %%d%%", [6, 9]), ("a\n%% b\nc", [5]), ("a %% b", [4]), ("> %%b", [4]),
                            ("`a` %%b%% `c`", [4]), ("https://e.example/%%20a %%b%%", [4]), ("https://e.example/%%b%%", [4]),
                            ("100%% and 50%%", [4]), ("```\n%%a%%\n```\n%%b%%", [7]),
                            ("`%%a%%`", []), ("```\n%%a%%\n```", []), ("a\n\n    %%b%%", []), ("https://e.example/a%%20b", []),
                            ("<https://e.example/a%%20b> [c](https://e.example/%%2Fd)", []), ("100%% done", []), ("50% and 5%", [])):
            text = "---\ntitle: T %%x%%\n---\n" + body
            self.assertEqual(g.scan_lines(text), [(n, "error", "obsidian-comment", want) for n in lines], body)
        self.assertEqual(g.scan_lines("%%a%%", markdown=False), [])
        self.assertEqual(check.scan("a\n%%b%%\n", None), [{"line": 2, "severity": "error", "rule": "obsidian-comment", "message": want}])
        path = write_note("Notes/Hidden.md", "")
        try:
            for body, held in (("A %%my plan%% b.", True), ("Mine %%x%%.\n\n## Garden\n\nA.\n\n## Mine\n%%x%%\n", False),
                               ("## Garden\n\nA.\n\n%%\nmy plan\n%%\n\n## Mine\n", True), ("Use `%%x%%`.", False)):
                write_note("Notes/Hidden.md", "---\ntitle: Hidden\npublish: true\nsummary: S\n---\n%s\n" % body)
                note = niwa.garden.get("Notes/Hidden")
                self.assertEqual(note.published, not held, body)
                self.assertEqual([label for label, _ in niwa.garden.held.get(note.rel, [])],
                                 ["Obsidian comment, text that Obsidian hides"] * held, body)
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_lines_rules_and_no_values(self):
        import garden as g
        text = ("---\ntitle: Lanterns\nhost: box.example-tail.ts.net\n---\nPaper and bamboo.\n\n"
                "The kiln is at 192.168.1.1 and 10.0.0.2.\nMail me at someone@example.org.\nThe workshop is open.\n")
        found = g.scan_lines(text, g.deny_re(["workshop"]))
        self.assertEqual(found, [(3, "warn", "tailnet-name", "a tailnet name"),
                                 (7, "error", "address", "a LAN or tailnet address"),
                                 (8, "warn", "email", "an email address"),
                                 (9, "error", "denied-word", "a word on the NIWA_SCAN_DENY list")])
        for value in ("box.example-tail", "192.168", "10.0.0.2", "someone@", "workshop"):
            self.assertNotIn(value, repr(found))
        self.assertEqual(g.scan_lines("Nothing here.\n"), [])

    def test_newer_tokens_and_the_other_private_ranges(self):
        """0.26.0. The values are made up, put together here so that no scanner takes this file for a leak."""
        import garden as g
        rules = lambda text: [f[1:3] for f in g.scan_lines(text)]
        a16, a36 = "A1b2" * 4, "a1B2" * 9
        for token in ("sk-" + "ant-api03-" + a36, "sk-" + "proj-" + a36, "gh" + "o_" + a36, "gl" + "pat-" + a16 + "abcd",
                      "xo" + "xe-1-" + a36, "xa" + "pp-1-" + a16, "AS" + "IA" + "A2" * 8, "mh" + "t_" + a36, "mc" + "h_" + a36,
                      "ey" + "J" + a36 + ".ey" + "J" + a36 + "." + a36):
            self.assertEqual(rules("Key: `%s`.\n" % token), [("error", "token")], token)
        for address in ("172.16.4.5", "172.31.0.1", "169.254.1.1"):
            self.assertEqual(rules("At %s." % address), [("error", "address")], address)
        for fine in ("172.15.4.5", "172.32.0.1", "mht_\u2026 and mch_ tokens", "sk-ant and sk-learn", "ghost_writers_unite", "eyJhbGci",
                     "http://localhost:8080/x", "https://example.com/", "http://192.0.2.1/", "deadbeef", "at " + "0a1b" * 10):
            self.assertEqual(rules(fine), [], fine)

    def test_a_name_on_a_local_network_warns(self):
        import garden as g
        import check
        for text, rule in (("See http://kiln/x.", "local-name"), ("See <https://kiln:8080>.", "local-name"), ("At http://kiln.", "local-name"),
                           ("http://kiln.home.arpa/", "local-name"), ("http://kiln.local", "local-name")):
            self.assertEqual([f[1:3] for f in g.scan_lines(text)], [("warn", rule)], text)
            self.assertEqual(check.scan(text, None)[0]["severity"], "warning")

    def test_a_value_split_by_what_a_reader_doesnt_see_counts(self):
        import garden as g
        for text in ("192.168.**1**.5", "192.168&#46;1.5", "192.168&#x2e;1.5", "192.168.1\u200b.5", "192.168.<b>1</b>.5", "192.168.1\\.5",
                     "192.168.<!-- x -->1.5", "192.168._1_.5", "`192.168`.1.5"):
            self.assertEqual(g.scan_lines("One.\n\n%s\n" % text), [(3, "error", "address", "a LAN or tailnet address")], text)
        self.assertEqual(g.scan_lines("One.\n\n**192.168.1.5**\n"), [(3, "error", "address", "a LAN or tailnet address")])     # once
        self.assertEqual(g.scan_lines("a &#10; b\n192.168.1.5"), [(2, "error", "address", "a LAN or tailnet address")])       # lines hold
        self.assertEqual(g.scan_lines("DEAD_BEEF_DEAD_BEEF and 10.0 * 3.1 and a*b_c*d"), [])
        with mock.patch.object(g, "as_seen", side_effect=g.as_seen) as seen:
            g.scan_lines("x\n")
        self.assertEqual(seen.call_count, 1)

    def test_a_split_value_holds_a_note_and_an_old_acknowledgement_stays(self):
        g = niwa.garden
        path = write_note("Notes/Split.md", "---\ntitle: Split\npublish: true\n---\nFirst.\n\nAt 192.168.**1**.5, and 10.0.0.5.\n")
        try:
            self.assertFalse(g.get("Notes/Split").published)
            self.assertEqual(g.held["Notes/Split.md"], [("LAN or tailnet address", "10.0.0.5"), ("LAN or tailnet address", "192.168.1.5")])
            write_note("Notes/Split.md", "---\ntitle: Split\npublish: true\n---\nAt **192.168.1.5**.\n")
            note = g.get("Notes/Split")                         # bold around it: found once, so the digest is 0.25.1's
            import garden as gm
            rx = gm.CHECKS[0][2]
            self.assertEqual(g.hold_digest(note), gm.digest([(gm.CHECKS[0][1], text, m) for text in ("At **192.168.1.5**.\n",)
                                                             for m in rx.finditer(text)]))
        finally:
            os.remove(path)
            niwa.garden.revision += "x"

    def test_the_link_probe_is_shared(self):
        import links
        with mock.patch.object(links, "fetch_status", side_effect=[(405, ""), (200, "")]):
            self.assertEqual(links.probe("https://example.com/x"), 200)          # HEAD refused, then GET
        with mock.patch.object(links, "fetch_status", side_effect=OSError("down")):
            self.assertIsNone(links.probe("https://example.com/x"))
        with mock.patch.object(links, "fetch_status", side_effect=links.NotPublic("inside")):
            self.assertRaises(links.NotPublic, links.probe, "https://example.com/x")


class CheckCommandTest(unittest.TestCase):
    """`niwa check FILE...` (app/check.py): the scan and the link check for a blog's prepare step, in the JSON and exit
    codes of Machiya's docs/contracts/blog.md, with no running Niwa."""

    POST = ("---\ntitle: \"Folding a lantern\"\ndescription: How the ribs go in\ncategory: crafts\ntags: paper lanterns\n---\n"
            "Fold the ribs first.\n\nThe kiln answers at kiln.example-tail.ts.net and 192.168.1.100.\n"
            "Ask the workshop about it, or write to maker@example.org.\n"
            "See https://dead.example/a and https://live.example/b and https://flaky.example/c.\n")

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def file(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def run_check(self, *args, env=None):
        import check
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}):
            code = check.main(list(args), out, err)
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    def test_the_contract_shape_rules_and_lines(self):
        post = self.file("lantern.md", self.POST)
        code, out, err = self.run_check("--no-network", post, env={"NIWA_SCAN_DENY": "workshop"})
        self.assertEqual(code, 1)
        self.assertEqual(out, [{"file": post, "findings": [
            {"line": 9, "severity": "error", "rule": "address", "message": "a LAN or tailnet address"},
            {"line": 9, "severity": "error", "rule": "tailnet-name", "message": "a tailnet name"},     # an error here
            {"line": 10, "severity": "error", "rule": "denied-word", "message": "a word on the NIWA_SCAN_DENY list"},
            {"line": 10, "severity": "warning", "rule": "email", "message": "an email address"}]}])
        self.assertEqual(list(out[0]), ["file", "findings"])
        self.assertEqual(list(out[0]["findings"][0]), ["line", "severity", "rule", "message"])

    def test_a_message_never_repeats_the_matched_value(self):
        secret = "ghp_" + "Q" * 36
        post = self.file("leaky.md", "---\ntitle: Leaky\n---\nkey %s at 10.0.0.1 on lamp.example-tail.ts.net, "
                                     "mac 00:00:00:00:00:00, mail lamp@example.org, the Hokusai plan.\n" % secret)
        code, out, _ = self.run_check("--no-network", post, env={"NIWA_SCAN_DENY": "Hokusai"})
        self.assertEqual(code, 1)
        printed = json.dumps(out)
        for value in (secret, "ghp_", "10.0.0.1", "lamp.example-tail", "00:00:00", "lamp@example.org", "Hokusai"):
            self.assertNotIn(value, printed)
        self.assertEqual({f["rule"] for f in out[0]["findings"]},
                         {"token", "address", "tailnet-name", "mac-address", "email", "denied-word"})

    def test_exit_codes(self):
        clean = self.file("clean.md", "---\ntitle: Clean\n---\nBamboo and paper.\n")
        warned = self.file("warned.md", "---\ntitle: Warned\n---\nWrite to maker@example.org.\n")
        old = self.file("2008-01-02-old-post.html", "---\ntitle: Old\n---\n<p>Served from 192.168.0.100</p>\n")
        self.assertEqual(self.run_check("--no-network", clean)[:2], (0, [{"file": clean, "findings": []}]))
        self.assertEqual(self.run_check("--no-network", clean, warned)[0], 0)          # warnings only
        code, out, _ = self.run_check("--no-network", clean, old)                       # an old post's .html is read too
        self.assertEqual((code, [o["file"] for o in out]), (1, [clean, old]))
        self.assertEqual(out[1]["findings"][0]["line"], 4)
        for args in ((), ("--no-network",), ("--bogus", clean), (os.path.join(self.dir, "missing.md"),),
                     (self.file("notes.txt", "x"),), ("--env-file",)):
            code, out, err = self.run_check(*args)
            self.assertEqual((code, out), (2, []), args)                                # nothing on stdout
            self.assertIn("usage: niwa check", err, args)

    def test_no_network_fetches_nothing(self):
        import links
        post = self.file("p.md", self.POST)
        with mock.patch.object(links, "probe", side_effect=AssertionError("fetched")), \
                mock.patch.object(links.WaybackBackend, "lookup", side_effect=AssertionError("archive.org")):
            self.assertEqual(self.run_check("--no-network", post)[0], 1)

    def test_the_link_check(self):
        import links
        codes = {"https://dead.example/a": 404, "https://live.example/b": 200, "https://flaky.example/c": None}
        post = self.file("p.md", self.POST)
        with mock.patch.object(links, "probe", side_effect=lambda u: codes[u]), \
                mock.patch.object(links.WaybackBackend, "lookup", side_effect=AssertionError("archive.org")):
            code, out, _ = self.run_check(post, env={"NIWA_ARCHIVE": ""})               # unset: nothing goes to archive.org
        found = [f for f in out[0]["findings"] if f["rule"] in ("dead-link", "link-failed")]
        self.assertEqual(found, [
            {"line": 11, "severity": "warning", "rule": "dead-link", "message": "a dead link (HTTP 404)"},
            {"line": 11, "severity": "warning", "rule": "link-failed", "message": "a link that failed (no answer)"}])
        self.assertNotIn("example/", json.dumps(out))                                   # no URL either
        with mock.patch.object(links, "probe", side_effect=links.NotPublic("inside")):
            self.assertEqual([f for f in self.run_check(post)[1][0]["findings"] if "link" in f["rule"]], [])

    def test_wayback_only_when_set(self):
        import links
        post = self.file("p.md", "---\ntitle: P\n---\nSee https://live.example/b and https://dead.example/a.\n")
        saved = []
        with mock.patch.object(links, "probe", side_effect=lambda u: 200 if "live" in u else 410), \
                mock.patch.object(links.WaybackBackend, "lookup", return_value=None), \
                mock.patch.object(links.WaybackBackend, "save", side_effect=lambda u: saved.append(u)):
            self.assertEqual(self.run_check(post, env={"NIWA_ARCHIVE": "wayback"})[0], 0)
            self.assertEqual(saved, ["https://live.example/b"])                         # live links only
            saved.clear()
            self.run_check(post, env={"NIWA_ARCHIVE": "none"})
            self.assertEqual(saved, [])

    def test_the_env_file_gives_the_deny_list(self):
        post = self.file("p.md", "---\ntitle: P\n---\nThe Hokusai plan.\n")
        envf = self.file("niwa.env", "NIWA_SCAN_DENY=Hokusai\n")
        with mock.patch.dict(os.environ):
            os.environ.pop("NIWA_SCAN_DENY", None)
            self.assertEqual(self.run_check("--no-network", post)[0], 0)
            self.assertEqual(self.run_check("--no-network", "--env-file", envf, post)[0], 1)
            os.environ.pop("NIWA_SCAN_DENY", None)
            self.assertEqual(self.run_check("--no-network", post, env={"NIWA_ENV_FILE": envf})[0], 1)

    def test_when_it_cannot_run_it_exits_3_with_one_line_and_no_stdout(self):
        """A broken install (vaultkit refusing an old Markdown, a missing package), an env file that can't be read or
        anything unexpected is exit 3, never 1: the blog's prepare must not read it as a failed check."""
        post = self.file("p.md", "---\ntitle: P\n---\nAt 192.168.1.1.\n")
        with mock.patch.dict(sys.modules, {"vaultkit": None}):                     # import vaultkit -> ImportError
            code, out, err = self.run_check("--no-network", post)
        self.assertEqual((code, out), (3, []))
        self.assertEqual(err.count("\n"), 1)
        self.assertRegex(err, r"^niwa check: can't run: (ModuleNotFound|Import)Error: .*vaultkit")
        code, out, err = self.run_check("--no-network", "--env-file", os.path.join(self.dir, "missing.env"), post)
        self.assertEqual((code, out, err.count("\n")), (3, [], 1))
        self.assertIn("env file", err)
        import garden
        with mock.patch.object(garden, "scan_lines", side_effect=RuntimeError("boom")):
            code, out, err = self.run_check("--no-network", self.file("clean.md", "Clean.\n"), post)
        self.assertEqual((code, out, err), (3, [], "niwa check: can't run: RuntimeError: boom\n"))   # not half the files
        locked = self.file("locked.md", "x")
        os.chmod(locked, 0)
        try:
            if not os.access(locked, os.R_OK):                                      # (root reads it anyway)
                code, out, err = self.run_check("--no-network", locked)
                self.assertEqual((code, out), (2, []))                              # a file it can't read: usage
                self.assertIn("usage: niwa check", err)
        finally:
            os.chmod(locked, 0o600)

    def test_an_old_markdown_exits_3_from_the_command_line(self):
        """The lead's repro: a python whose Markdown is too old for vaultkit. Here a stand-in markdown 3.7 first on the
        path."""
        fake = os.path.join(self.dir, "oldpkgs")
        os.makedirs(fake)
        with open(os.path.join(fake, "markdown.py"), "w") as f:
            f.write("__version__ = '3.7'\n")
        post = self.file("p.md", "---\ntitle: P\n---\nAt 192.168.1.1.\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_", "MACHIYA_"))}
        env["PYTHONPATH"] = fake
        r = subprocess.run([sys.executable, os.path.join(HERE, "..", "app", "niwa.py"), "check", "--no-network", post],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertEqual(r.stderr.count("\n"), 1, r.stderr)
        self.assertIn("Python-Markdown 3.11 or later, found 3.7", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_it_runs_from_a_plain_checkout_with_no_niwa_settings(self):
        post = self.file("p.md", "---\ntitle: P\n---\nAt 192.168.1.1.\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_", "MACHIYA_"))}
        env.update(NIWA_DB="/nonexistent/niwa.sqlite3", NIWA_REPO_DIR="/nonexistent/repo")    # never read
        r = subprocess.run([sys.executable, os.path.join(HERE, "..", "app", "niwa.py"), "check", "--no-network", post],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout)["findings"][0]["rule"], "address")
        self.assertEqual(r.stderr, "")
        r = subprocess.run([sys.executable, os.path.join(HERE, "..", "app", "check.py"), "--no-network", post],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)


def demo_blog(where):
    """tools/demo-blog's example blog under `where`: (working repo, bare remote URL)."""
    root = os.path.join(where, "blog")
    subprocess.run([sys.executable, os.path.join(HERE, "..", "tools", "demo-blog"), root, "--bare"], check=True,
                   capture_output=True)
    return root, "file://" + root + ".git"


class BlogSourceTest(unittest.TestCase):
    """blog.py: the blog repo as a second source (Machiya's docs/contracts/blog.md), fetched and read, never written."""

    @classmethod
    def setUpClass(cls):
        import blog
        cls.blog_mod = blog
        cls.dir = tempfile.mkdtemp(dir=TMP)
        cls.work, cls.url = demo_blog(cls.dir)

    def repo(self, name="clone.git", key=""):
        return self.blog_mod.BlogRepo(self.url, os.path.join(self.dir, name), key)

    def test_every_state_from_main_and_publish(self):
        import datetime
        b = self.repo()
        self.assertTrue(b.sync(), b.error)
        got = {s: [(p.path, p.title, p.date, p.url) for p in ps] for s, ps in b.listed(datetime.date(2026, 12, 21)).items()}
        self.assertEqual(got, {
            "held": [("_posts/2026/2026-12-18-washi-glue.md", "Washi glue", "2026-12-18", "/blog/2026/washi-glue/")],
            "unpublishing": [("_posts/2026/2026-09-30-the-first-lantern.md", "The first lantern", "2026-09-30",
                              "/blog/2026/the-first-lantern/")],
            "ready": [("_drafts/Lantern stand.md", "A stand for the lantern", "2026-12-20", "/blog/2026/lantern-stand/")],
            "draft": [("_drafts/Night market.md", "Night market", "2026-12-21", "/blog/2026/night-market/")],  # no date: today
            "live": [("_posts/2026/2026-12-16-choosing-washi.md", "Choosing washi", "2026-12-16", "/blog/2026/choosing-washi/"),
                     ("_posts/2026/2026-11-02-folding-a-paper-lantern.md", "Folding a paper lantern", "2026-11-02",
                      "/blog/2026/folding-a-paper-lantern/"),
                     ("_posts/2026/2026-10-14-bamboo-ribs.md", "Bamboo ribs", "2026-10-14", "/blog/2026/bamboo-ribs/"),
                     ("_posts/2025/2025-06-01-a-trip-to-kyoto.md", "A trip to Kyoto", "2025-06-01", "/blog/2025/a-trip-to-kyoto/"),
                     ("_posts/2008/2008-03-01-old-workshop-notes.html", "Old workshop notes", "2008-03-01",
                      "/blog/2008/old-workshop-notes/")]})
        paths = [p.path for p in b.posts()]
        for skipped in ("_templates/Post.md", "_drafts/Night market (phone conflict 2026-12-19).md", "index.md",
                        "_pages/about.md"):
            self.assertNotIn(skipped, paths)
        stand = next(p for p in b.posts() if p.state == "ready")
        self.assertEqual((stand.tags, stand.category, stand.description), (["cedar", "joinery"], "woodwork",
                                                                           "Cedar, two joints, no nails."))
        with mock.patch.object(self.blog_mod, "LIVE_ROWS", 2):
            self.assertEqual([p.slug for p in b.listed()["live"]], ["choosing-washi", "folding-a-paper-lantern"])

    def test_a_drafts_slug_is_the_one_prepare_would_make(self):
        import datetime
        c = lambda text, name="x.md": self.blog_mod.classify("_drafts/" + name, text, False, datetime.date(2026, 1, 2))
        self.assertEqual(c("---\ntitle: \"Hello, World: Part 2!\"\n---\n").url, "/blog/2026/hello-world-part-2/")
        self.assertEqual(c("---\ntitle: T\nslug: My Own  Slug\ndate: 2025-03-04\n---\n").url, "/blog/2025/my-own-slug/")
        self.assertEqual(c("no front matter\n", "Café — notes.md").url, "/blog/2026/café-notes/")    # the file name
        self.assertEqual(c("---\npublished: \"true\"\n---\n").state, "ready")
        self.assertEqual(c("---\npublished: false\n---\n").state, "draft")
        bad = c("---\ntitle: [unclosed\npublished: true\n---\n", "Broken.md")
        self.assertEqual((bad.parsed, bad.state, bad.title), (False, "ready", "Broken"))        # the raw line decides
        post = lambda text, on: self.blog_mod.classify("_posts/2026/2026-01-02-a-post.md", text, on)
        self.assertEqual([post("---\npublished: false\n---\n", False).state, post("---\npublished: false\n---\n", True).state,
                          post("---\ntitle: A\n---\n", False).state, post("---\npublished: true\n---\n", True).state],
                         ["held", "unpublishing", "live", "live"])
        self.assertIsNone(self.blog_mod.classify("_posts/2026/notes.md", "", False))            # not a dated post
        self.assertIsNone(self.blog_mod.classify("_drafts/old.html", "", False))

    def test_findings_are_the_scan_and_dead_links_and_live_posts_get_links_only(self):
        import garden as g
        p = self.blog_mod.classify("_drafts/a.md", "---\ntitle: A\n---\nAt 192.168.0.1, see https://gone.example/x\n", False)
        recs = [{"url": "https://gone.example/x", "status": "dead", "http": 404}, {"url": "https://ok.example", "status": "live"}]
        links = mock.Mock(for_note=lambda rel: recs)
        self.assertEqual(self.blog_mod.findings(p, None, links), [
            (4, "error", "address", "a LAN or tailnet address", ""),
            (4, "warn", "dead-link", "a dead link (HTTP 404)", "https://gone.example/x")])
        live = self.blog_mod.classify("_posts/2026/2026-01-02-a.md", p.text, False)
        self.assertEqual([f[2] for f in self.blog_mod.findings(live, g.deny_re(["lantern"]), links)], ["dead-link"])

    def test_a_tailnet_name_is_an_error_on_the_blog_as_niwa_check_says(self):
        import check
        text = "---\ntitle: A\n---\nSee lantern.tail1234.ts.net for it.\n"
        p = self.blog_mod.classify("_drafts/a.md", text, False)
        self.assertEqual(self.blog_mod.findings(p), [(4, "error", "tailnet-name", "a tailnet name", "")])
        self.assertEqual([f["severity"] for f in check.scan(text, None)], ["error"])           # the same as niwa check

    def test_fetches_only_when_a_head_moves_and_never_writes(self):
        b = self.repo("verbs.git")
        calls = []
        real = b.git

        def spy(*args, **kw):
            calls.append(args[0])
            return real(*args, **kw)
        b.git = spy
        before = git(self.work, "for-each-ref", "--format=%(refname) %(objectname)")
        self.assertTrue(b.sync(), b.error)
        self.assertIn("fetch", calls)
        b.posts()
        calls.clear()
        self.assertTrue(b.sync())
        self.assertNotIn("fetch", calls)                                   # nothing moved: ls-remote only
        self.assertLessEqual(set(calls), set(self.blog_mod.READ_ONLY_GIT))
        self.assertEqual(git(self.work, "for-each-ref", "--format=%(refname) %(objectname)"), before)
        bare = os.path.join(self.dir, "verbs.git")
        self.assertEqual(git(bare, "rev-parse", "--is-bare-repository").strip(), "true")    # no working tree to commit
        self.assertEqual(git(bare, "config", "remote.origin.pushurl").strip(), self.blog_mod.NO_PUSH)
        for verb in ("push", "commit", "add", "merge", "rebase", "checkout", "reset", "update-ref", "gc", ""):
            with self.assertRaises(self.blog_mod.BlogError, msg=verb):
                real(verb, "origin") if verb else real()

    def test_no_write_path_exists_for_the_blog_clone(self):
        """The source itself: one subprocess call, inside BlogRepo.git; no writer, no GitSync; and niwa.py hands the
        blog to nothing that writes."""
        with open(self.blog_mod.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count("subprocess.run("), 1)
        self.assertEqual(src.count("subprocess."), src.count("subprocess.run(") + 1)      # + SubprocessError
        for word in ("GitSync", "import writer", "from writer", "Writer(", "os.remove", "open(", ".write("):
            self.assertNotIn(word, src, word)
        self.assertEqual(set(self.blog_mod.READ_ONLY_GIT), {"init", "config", "ls-remote", "fetch", "rev-parse", "ls-tree",
                                                            "cat-file", "log"})
        with open(niwa.__file__, encoding="utf-8") as f:
            app = f.read()
        self.assertNotIn("blog", app[app.index("class NoteSync("):app.index("writer = Writer(")])

    def test_its_own_key_and_no_credentials(self):
        b = self.repo("keyed.git", key="/keys/blog key")
        with mock.patch.dict(os.environ, GIT_SSH_COMMAND="ssh -i /keys/vault"):
            self.assertNotIn("GIT_SSH_COMMAND", b.env())                   # git would let it win over core.sshCommand
            self.assertEqual(self.repo().env()["GIT_SSH_COMMAND"], "ssh -i /keys/vault")       # no key: as before
            b.sync()
        self.assertEqual(git(os.path.join(self.dir, "keyed.git"), "config", "core.sshCommand").strip(),
                         "ssh -i '/keys/blog key' -o IdentitiesOnly=yes -o BatchMode=yes")
        for url in ("https://user:s3cr3tvalue@github.example/o/blog.git", "https://x:s3cr3tvalue@h/r"):
            with self.assertRaises(SystemExit) as cm:
                self.blog_mod.BlogRepo(url, os.path.join(self.dir, "no.git"))
            self.assertNotIn("s3cr3tvalue", str(cm.exception))
        self.blog_mod.BlogRepo("ssh://git@github.example/o/blog.git", os.path.join(self.dir, "ok.git"))
        self.blog_mod.BlogRepo("git@github.example:o/blog.git", os.path.join(self.dir, "ok.git"))

    def test_the_clone_checks_host_keys_like_the_vault(self):
        bm, key = self.blog_mod, "ssh -i '/keys/blog key' -o IdentitiesOnly=yes -o BatchMode=yes"
        vault = ("ssh -i /keys/vault -o IdentitiesOnly=yes -o 'UserKnownHostsFile=/data/known hosts' -oStrictHostKeyChecking"
                 "=accept-new -o ProxyCommand=nc -o LogLevel=ERROR")
        cases = [
            ("/etc/niwa/blog_known_hosts", vault, key + " -o UserKnownHostsFile=/etc/niwa/blog_known_hosts"),   # the setting
            ("/keys/my hosts", "", key + " -o 'UserKnownHostsFile=/keys/my hosts'"),                          # quoted
            ("", vault, key + " -o 'UserKnownHostsFile=/data/known hosts' -o StrictHostKeyChecking=accept-new"),  # those two only
            ("", "ssh -o UserKnownHostsFile=/data/kh -o StrictHostKeyChecking=no", key + " -o UserKnownHostsFile=/data/kh"),
            ("", "ssh -o 'StrictHostKeyChecking off' -o 'UserKnownHostsFile /data/kh'", key + " -o UserKnownHostsFile=/data/kh"),
            ("", "ssh -i /keys/vault", key),                                                      # neither: ssh's defaults
            ("", "ssh -o 'UserKnownHostsFile=/unbalanced", key),                                   # doesn't parse: defaults
            ("", None, key)]
        for hosts, vault_cmd, want in cases:
            env = {k: v for k, v in os.environ.items() if k != "GIT_SSH_COMMAND"}
            if vault_cmd is not None:
                env["GIT_SSH_COMMAND"] = vault_cmd
            with mock.patch.dict(os.environ, env, clear=True):
                got = bm.BlogRepo(self.url, os.path.join(self.dir, "hosts.git"), "/keys/blog key", hosts).ssh_command()
            self.assertEqual(got, want, (hosts, vault_cmd))
            self.assertNotIn("StrictHostKeyChecking=no", got)
            self.assertNotIn("ProxyCommand", got)
        b = bm.BlogRepo(self.url, os.path.join(self.dir, "hosts.git"), "/keys/blog key", "/etc/niwa/blog_known_hosts")
        with mock.patch.dict(os.environ, GIT_SSH_COMMAND=vault):
            b.sync()
        self.assertEqual(git(os.path.join(self.dir, "hosts.git"), "config", "core.sshCommand").strip(),
                         key + " -o UserKnownHostsFile=/etc/niwa/blog_known_hosts")

    def test_the_status_keeps_the_line_that_says_what_went_wrong(self):
        tl = self.blog_mod.telling_line
        tail = "fatal: Could not read from remote repository.\n\nPlease make sure you have the correct access rights\nand the repository exists.\n"
        self.assertEqual(tl("Host key verification failed.\r\n" + tail, "x"), "Host key verification failed.")
        self.assertEqual(tl("git@github.example: Permission denied (publickey).\n" + tail, "x"),
                         "git@github.example: Permission denied (publickey).")
        self.assertEqual(tl("ssh: Could not resolve hostname blog.example: Name or service not known\n" + tail, "x"),
                         "ssh: Could not resolve hostname blog.example: Name or service not known")
        self.assertEqual(tl("ssh: connect to host blog.example port 22: Connection refused\n" + tail, "x"),
                         "ssh: connect to host blog.example port 22: Connection refused")
        self.assertEqual(tl("Warning: Permanently added 'blog.example' (ED25519) to the list of known hosts.\n"
                            "ERROR: Repository not found.\n" + tail, "x"), "ERROR: Repository not found.")
        self.assertEqual(tl("Warning: Permanently added 'blog.example' (ED25519) to the list of known hosts.\n"
                            "fatal: protocol error: bad line length\n", "x"), "fatal: protocol error: bad line length")
        self.assertEqual(tl("\n  \nfatal: something odd\nand more\n", "x"), "fatal: something odd")   # else the first line
        self.assertEqual((tl("", "git fetch failed"), tl(None, "git fetch failed")), ("git fetch failed",) * 2)
        self.assertEqual(tl("Permission denied " + "x" * 300, ""), ("Permission denied " + "x" * 300)[:200])
        b = self.blog_mod.BlogRepo("file://" + os.path.join(self.dir, "nowhere.git"), os.path.join(self.dir, "bad2.git"))
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertFalse(b.sync())
        self.assertNotIn("repository exists", b.error)
        self.assertRegex(b.error, r"(?i)does not appear to be a git repository|not found|no such")

    def test_a_blog_that_cannot_be_fetched_says_so(self):
        b = self.blog_mod.BlogRepo("file://" + os.path.join(self.dir, "nowhere.git"), os.path.join(self.dir, "bad.git"))
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertFalse(b.sync())
        self.assertTrue(b.error)
        self.assertEqual((b.posts(), b.status()), ([], {"on": True, "ok": False}))

    def test_no_publish_branch_yet(self):
        root = os.path.join(self.dir, "fresh")
        os.makedirs(os.path.join(root, "_posts"))
        with open(os.path.join(root, "_posts", "2026-01-02-hello.md"), "w") as f:
            f.write("---\ntitle: Hello\npublished: false\n---\n")
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "x")
        b = self.blog_mod.BlogRepo("file://" + root, os.path.join(self.dir, "fresh.git"))
        self.assertTrue(b.sync(), b.error)
        self.assertEqual([p.state for p in b.posts()], ["held"])

    def test_preview_prefix(self):
        pp = self.blog_mod.preview_prefix
        self.assertEqual((pp(""), pp("https://preview.example/"), pp("http://192.0.2.5:4000/drafts")),
                         ("", "https://preview.example", "http://192.0.2.5:4000/drafts"))
        for bad, why in (("preview.example", "http"), ("ftp://p.example", "http"), ("https://p.example/?a=1", "query"),
                         ("https://p.example/#top", "fragment"), ("https://u:s3cr3tvalue@p.example", "password"),
                         ("https:///nohost", "host name"), ("http://[p.example", "valid address")):
            with self.assertRaises(self.blog_mod.BlogError, msg=bad) as cm:
                pp(bad)
            self.assertIn(why, str(cm.exception))
            self.assertNotIn("p.example", str(cm.exception))                  # the reason, never the value

    def test_unset_it_is_off(self):
        self.assertIsNone(niwa.blog)
        self.assertEqual(niwa.status()["blog"], "off")
        self.assertEqual(req("/blog")[0], 404)

    def test_the_settings_at_start(self):
        d = tempfile.mkdtemp(prefix="niwa-blog-", dir=TMP)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_BLOG", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(d, "niwa.sqlite3"))
        code = "import niwa; b = niwa.blog; print(b and b.path, b and b.key_file, niwa.BLOG_PREVIEW, niwa.status()['blog'])"
        run = lambda **extra: subprocess.run([sys.executable, "-c", code], cwd=os.path.join(HERE, "..", "app"),
                                             env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_SSH_KEY_FILE="/keys/blog", NIWA_BLOG_PREVIEW_URL="https://p.example/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-1], "%s /keys/blog https://p.example {'on': True, 'ok': True}"
                         % os.path.join(d, "blog.git"))                    # beside NIWA_DB, like the link records
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_REPO_DIR=os.path.join(d, "elsewhere.git"))
        self.assertTrue(r.stdout.splitlines()[-1].startswith(os.path.join(d, "elsewhere.git") + " "), r.stderr)
        r = run(NIWA_BLOG_REPO_URL="https://me:s3cr3tvalue@github.example/o/b.git")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NIWA_BLOG_REPO_URL must not carry a password or token", r.stderr)
        self.assertNotIn("s3cr3tvalue", r.stderr + r.stdout)


    def test_a_mistyped_preview_url_never_stops_niwa(self):
        d = tempfile.mkdtemp(prefix="niwa-blog-", dir=TMP)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_BLOG", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(d, "niwa.sqlite3"))
        code = ("import niwa; print(repr(niwa.BLOG_PREVIEW), repr(niwa.BLOG_PREVIEW_ERROR)); "
                "print(niwa.blog_start_line())")
        run = lambda **extra: subprocess.run([sys.executable, "-c", code], cwd=os.path.join(HERE, "..", "app"),
                                             env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        bad = "https://me:s3cr3tvalue@preview.example/?x=1"
        r = run(NIWA_BLOG_PREVIEW_URL=bad)                                    # the blog off: not even read
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2:], [
            "'' ''", "niwa: NIWA_BLOG_SSH_KEY_FILE, NIWA_BLOG_SSH_KNOWN_HOSTS, NIWA_BLOG_PREVIEW_URL, "
                     "NIWA_BLOG_PUBLIC_URL, NIWA_BLOG_WRITE_KEY_FILE and NIWA_BLOG_PUBLISH_STATE_URL are used only with "
                     "NIWA_BLOG_REPO_URL"])
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_PREVIEW_URL=bad)       # the blog on: previews off, and why
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "'' 'it must not carry a user name or password'")
        self.assertTrue(r.stdout.splitlines()[-1].endswith(
            "; previews off: NIWA_BLOG_PREVIEW_URL ignored, it must not carry a user name or password"), r.stdout)
        self.assertNotIn("s3cr3tvalue", r.stdout + r.stderr)
        self.assertNotIn("preview.example", r.stdout + r.stderr)
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_PREVIEW_URL="preview.example")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.splitlines()[-1].endswith(
            "; previews off: NIWA_BLOG_PREVIEW_URL ignored, it must start with http:// or https://"), r.stdout)
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_PREVIEW_URL="https://preview.example/drafts/")   # a good one
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "'https://preview.example/drafts' ''")
        self.assertTrue(r.stdout.splitlines()[-1].endswith("; previews https://preview.example/drafts"), r.stdout)
        r = run(NIWA_BLOG_REPO_URL=self.url)
        self.assertTrue(r.stdout.splitlines()[-1].endswith("; previews off"), r.stdout)
        r = run()
        self.assertEqual(r.stdout.splitlines()[-1], "None")


class BlogTabTest(unittest.TestCase):
    """/blog: the blog's drafts and posts on the owner's pages, by state, with findings and preview links; never on the
    public garden, Gemini or Gopher."""
    TITLES = ("Washi glue", "The first lantern", "A stand for the lantern", "Night market", "Folding a paper lantern",
              "Bamboo ribs", "A trip to Kyoto", "Old workshop notes", "Choosing washi")

    @classmethod
    def setUpClass(cls):
        import blog
        import state as state_mod
        cls.dir = tempfile.mkdtemp(dir=TMP)
        _, url = demo_blog(cls.dir)
        cls.blog = blog.BlogRepo(url, os.path.join(cls.dir, "clone.git"))
        assert cls.blog.sync(), cls.blog.error
        cls.links = niwa.linkrot.Links(state_mod.State(os.path.join(cls.dir, "blog.sqlite3"), cls.dir),
                                       blog.LinkSource(cls.blog), [], enabled=False)
        cls.links.collect()
        cls.links.store.link_set("https://bamboo.example.org/split", status="dead", http=404)
        cls.links.store.link_set("https://market.example.net/stalls", status="dead", http=410)

    def setUp(self):
        self.patches = [mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa, "blog_links", self.links),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example"),
                        mock.patch.object(niwa.shell, "BLOG", True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def section(self, body, state):
        start = body.index('id="blog-%s"' % state)
        end = body.find('<section class="gsec"', start)
        return body[start:end if end > 0 else len(body)]

    def test_the_tab_lists_every_state_in_order(self):
        status, headers, body = call("GET", "/blog", {"Tailscale-User-Login": "owner@test"})
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))           # drafts never stay on a device
        order = [body.index('id="blog-%s"' % s) for s in ("held", "unpublishing", "ready", "draft", "live")]
        self.assertEqual(order, sorted(order))
        held = self.section(body, "held")
        self.assertIn("Waiting for Approval", held)
        self.assertIn('<span class="title">Washi glue</span>', held)
        self.assertIn('<p class="bstate">Waiting for its publish approval.</p>', held)
        self.assertIn('<a class="button" href="https://preview.example/blog/2026/washi-glue/">Preview</a>', held)
        self.assertIn('<time datetime="2026-12-18">2026-12-18</time><span class="chip">crafts</span>'
                      '<span class="tag">washi</span><span class="tag">glue</span>', held)
        self.assertIn('<span class="chip chk-warn">1 Warning</span>', held)
        self.assertIn("<li class=\"chk-warn\">Line 11: an email address</li>", held)
        self.assertNotIn("maker@example.org", body)                                    # never the matched value
        self.assertIn("The next publish removes it.", self.section(body, "unpublishing"))
        ready = self.section(body, "ready")
        self.assertIn('href="https://preview.example/blog/2026/lantern-stand/"', ready)  # its slug: override
        self.assertIn('<span class="tag">cedar</span><span class="tag">joinery</span>', ready)   # a YAML list, read
        draft = self.section(body, "draft")
        self.assertIn('href="https://preview.example/blog/%s/night-market/"' % datetime_today()[:4], draft)
        self.assertIn('Line 8: a dead link (HTTP 410) <span class="url">https://market.example.net/stalls</span>', draft)
        live = self.section(body, "live")
        for title in ("Choosing washi", "Folding a paper lantern", "Bamboo ribs", "A trip to Kyoto", "Old workshop notes"):
            self.assertIn(title, live)
        self.assertIn("a dead link (HTTP 404)", live)                                  # live posts: links only
        self.assertEqual(live.count("Clean"), 0)
        self.assertNotIn("(phone conflict", body)
        self.assertNotIn("{{title}}", body)

    def test_live_posts_get_the_link_check_only(self):
        import blog
        post = next(p for p in self.blog.posts() if p.slug == "bamboo-ribs")
        with mock.patch.object(post, "text", post.text + "\nAt 192.168.1.1.\n"):
            self.assertEqual([f[2] for f in blog.findings(post, None, self.links)], ["dead-link"])
        with mock.patch.object(blog, "LIVE_ROWS", 2):
            live = self.section(req("/blog")[1], "live")
        self.assertEqual(live.count('<li class="card qrow blogrow">'), 2)
        self.assertIn("the 2 most recent", live)

    def test_without_a_preview_url_there_are_no_preview_links(self):
        with mock.patch.object(niwa, "BLOG_PREVIEW", ""):
            body = req("/blog")[1]
        self.assertNotIn(">Preview</a>", body)
        self.assertIn("Washi glue", body)
        self.assertNotIn("NIWA_BLOG_PREVIEW_URL", body)                       # unset: no note

    def test_an_ignored_preview_url_says_why(self):
        with mock.patch.object(niwa, "BLOG_PREVIEW", ""), \
                mock.patch.object(niwa, "BLOG_PREVIEW_ERROR", "it must start with http:// or https://"):
            body = req("/blog")[1]
        self.assertNotIn(">Preview</a>", body)
        self.assertIn('<p class="none blogerr">No Preview buttons: <code>NIWA_BLOG_PREVIEW_URL</code> was ignored because '
                      'it must start with http:// or https://. Fix it and restart Niwa.</p>', body)
        self.assertIn("Washi glue", body)
        self.assertNotIn("was ignored", req("/blog")[1])                       # a good URL: no note, buttons as before

    def test_a_place_for_the_approval_and_nothing_in_it_yet(self):
        import gmodern
        post = next(p for p in self.blog.posts() if p.state == "held")
        self.assertEqual(gmodern.blog_approval(post), "")

    def test_the_blog_tab_is_the_fourth_and_only_the_owners(self):
        body = req("/blog")[1]
        tabbar = body[body.index('<nav class="tabbar"'):]
        tabbar = tabbar[:tabbar.index("</nav>")]
        self.assertEqual(re.findall(r"<span>([^<]*)</span></a>", tabbar)[:4], ["Niwa", "Stream", "Tags", "Blog"])
        self.assertIn('<a href="/blog" class="here" aria-current="page">', tabbar)
        self.assertIn('href="/blog"', req("/")[1])
        with mock.patch.object(niwa.shell, "BLOG", False):
            self.assertNotIn('href="/blog"', req("/")[1])
        self.assertIn('"^/blog$"', niwa.shell.service_worker("niwa"))                 # never kept by the service worker
        self.assertEqual(req("/blog", user="stranger@test")[0], 403)

    def test_a_failed_fetch_says_so_and_the_page_still_renders(self):
        with mock.patch.object(self.blog, "error", "could not read from remote"):
            status, body = req("/blog")
        self.assertEqual(status, 200)
        self.assertIn('<p class="none blogerr">The last fetch failed: could not read from remote.', body)
        self.assertEqual(niwa.status(owner=False)["blog"], {"on": True, "ok": True})

    def test_the_tabs_text_uses_only_colours_the_contrast_test_checks(self):
        """Style guide rule 4: the Blog tab adds no colour. Its rules use --fg2 and --menu-muted on a card and --red on the
        page, which test_chip_colours_pills_and_tinted_rows_stay_readable_in_every_theme checks in all ten themes."""
        with open(os.path.join(HERE, "..", "app", "static", "niwa.css"), encoding="utf-8") as f:
            css = f.read()
        rules = [line for line in css.splitlines() if line.startswith((".blogrow", ".blogerr"))]
        self.assertTrue(rules)
        colours = set(re.findall(r"var\((--[\w-]+)", "\n".join(rules))) - {"--fs-s"}          # a type size, not a colour
        self.assertEqual(colours, {"--fg2", "--menu-muted", "--muted", "--red"})
        self.assertNotRegex("\n".join(rules), r"#[0-9a-fA-F]{3,6}\b|rgb|hsl")


def datetime_today():
    import datetime
    return datetime.date.today().isoformat()


def small_blog(where, drafts):
    """A blog repo with these drafts and a live post, and a `publish` branch: (working repo, bare remote URL). Files
    are written as bytes, so their line endings are exactly the test's."""
    root = os.path.join(where, "blog")
    files = dict(drafts)
    files["_posts/2026/2026-11-02-live.md"] = b"---\ntitle: Live\n---\n\nOut there.\n"
    for rel, data in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "posts")
    git(root, "branch", "publish")
    git(where, "clone", "-q", "--bare", root, root + ".git")
    return root, "file://" + root + ".git"


def remote_refs(url):
    bare = url[len("file://"):]
    return dict(reversed(line.split(" ", 1)) for line in
                git(bare, "for-each-ref", "--format=%(objectname) %(refname)").splitlines())


class BlogPublishTest(unittest.TestCase):
    """blogpublish.py: the owner's Publish on a draft, Niwa's one write to the blog: `published` set to true in one line,
    one commit on main, pushed to refs/heads/main only, against local bare repos as the blog's remote."""
    BODY_LF = b"\nFirst line.\n\n  Indented, with trailing spaces.   \nLast line, no newline at the end"
    BODY_CRLF = b"\r\nFirst line.\r\n\r\n  Indented.  \r\nA lone \r inside.\r\nLast.\r\n"

    @classmethod
    def setUpClass(cls):
        import blog
        import blogpublish
        cls.bm, cls.bp = blog, blogpublish
        cls.key = os.path.join(TMP, "blog-write-key")
        with open(cls.key, "w") as f:
            f.write("not a real key: file:// remotes never use ssh\n")

    def make(self, drafts):
        where = tempfile.mkdtemp(dir=TMP)
        work, url = small_blog(where, drafts)
        b = self.bm.BlogRepo(url, os.path.join(where, "clone.git"))
        self.assertTrue(b.sync(), b.error)
        return work, url, b, self.bp.Publisher(b, self.key, "", ("Niwa Test", "niwa-test@example.com"))

    def blob(self, b, path):
        return b.tree(b.heads["main"], ("_drafts/",))[path]

    def publish(self, pub, path, **kw):
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            sha = pub.publish(path, self.blob(pub.blog, path), **kw)
        return sha, out.getvalue()

    def test_flip_changes_one_line_or_adds_one_and_keeps_every_other_byte(self):
        flip, one = self.bp.flip, self.bp.one_line
        cases = [
            (b"---\ntitle: A\npublished: false\ntags: x\n---" + self.BODY_LF,
             b"---\ntitle: A\npublished: true\ntags: x\n---" + self.BODY_LF, "changed"),
            (b"---\r\ntitle: A\r\npublished: false # not yet\r\ntags: x\r\n---\r\n" + self.BODY_CRLF,
             b"---\r\ntitle: A\r\npublished: true\r\ntags: x\r\n---\r\n" + self.BODY_CRLF, "changed"),
            (b"---\ntitle: A\ntags:\n  - one\n---\n" + self.BODY_LF,
             b"---\ntitle: A\ntags:\n  - one\npublished: true\n---\n" + self.BODY_LF, "added"),
            (b"---\r\ntitle: A\r\ndescription:\r\n---\r\n" + self.BODY_CRLF,
             b"---\r\ntitle: A\r\ndescription:\r\npublished: true\r\n---\r\n" + self.BODY_CRLF, "added"),
            (b"\xef\xbb\xbf---\ntitle: A\n---\n" + self.BODY_LF,                        # a BOM stays where it is
             b"\xef\xbb\xbf---\ntitle: A\npublished: true\n---\n" + self.BODY_LF, "added"),
            (b"---\npublished:\ntitle: A\n---  \n" + self.BODY_LF,                       # an empty value, a closing with spaces
             b"---\npublished: true\ntitle: A\n---  \n" + self.BODY_LF, "changed"),
        ]
        import difflib
        for old, want, how in cases:
            new, got_how = flip(old)
            self.assertEqual((new, got_how), (want, how), old)
            self.assertTrue(one(old, new, how))
            a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
            changed = [l for l in difflib.diff_bytes(difflib.unified_diff, a, b, n=0) if l[:1] in b"+-"
                       and not l.startswith((b"+++", b"---"))]
            self.assertEqual(len(changed), 2 if how == "changed" else 1, changed)
            self.assertTrue(changed[-1].rstrip(b"\r\n").endswith(b"published: true"), changed)
            self.assertTrue(all(l.endswith(b"\r\n") for l in changed) if b"\r\n" in old[:10] else
                            all(not l.endswith(b"\r\n") for l in changed), changed)       # the file's own line ending
            body = old.split(b"\n---", 1)[1]
            self.assertEqual(new.split(b"\n---", 1)[1], body)                             # the body, byte for byte
        for bad, why in ((b"no front matter\n", "no front matter"),
                         (b"---\npublished: false\npublished: false\n---\n", "more than one"),
                         (b"---\npublished:\n  false\n---\n", "goes on past")):
            with self.assertRaises(self.bp.Refused, msg=bad) as cm:
                flip(bad)
            self.assertIn(why, cm.exception.message)

    def test_one_commit_on_main_with_the_one_line_and_nothing_else(self):
        drafts = {"_drafts/In place.md": b"---\r\ntitle: In place\r\npublished: false\r\n---\r\n" + self.BODY_CRLF,
                  "_drafts/Added.md": b"---\ntitle: Added\n---\n" + self.BODY_LF,
                  "_drafts/Added crlf.md": b"---\r\ntitle: Added crlf\r\n---\r\n" + self.BODY_CRLF,
                  "_drafts/In place lf.md": b"---\ntitle: In place lf\npublished: no\n---\n" + self.BODY_LF}
        work, url, b, pub = self.make(drafts)
        bare = url[len("file://"):]
        for path, data in drafts.items():
            before = remote_refs(url)
            sha, log = self.publish(pub, path)
            after = remote_refs(url)
            self.assertEqual(after["refs/heads/main"], sha)
            self.assertEqual({k: v for k, v in after.items() if k != "refs/heads/main"},
                             {k: v for k, v in before.items() if k != "refs/heads/main"})    # publish untouched
            self.assertEqual(set(after), set(before))                                      # no other ref
            self.assertEqual(git(bare, "rev-parse", sha + "^").strip(), before["refs/heads/main"])   # on the old main
            self.assertEqual(git(bare, "log", "-1", "--format=%an <%ae>|%cn <%ce>|%s|%P", sha).strip(),
                             "Niwa Test <niwa-test@example.com>|Niwa Test <niwa-test@example.com>|niwa: publish %s|%s"
                             % (path, before["refs/heads/main"]))
            self.assertEqual(git(bare, "diff-tree", "--no-commit-id", "-r", "--name-only", sha).splitlines(), [path])
            new = subprocess.run(["git", "--git-dir", bare, "cat-file", "blob", "%s:%s" % (sha, path)],
                                 capture_output=True, check=True).stdout
            self.assertEqual(new, self.bp.flip(data)[0])
            mo, mn = self.bp.FRONT.match(data), self.bp.FRONT.match(new)
            self.assertEqual(new[mn.end():], data[mo.end():])                               # the body, byte for byte
            self.assertEqual(log.strip().splitlines(), ["niwa: blog: published %s as %s on main" % (path, sha)])
            self.assertNotIn(self.key, log)
            self.assertEqual(b.heads["main"], sha)                                          # fetched back at once
            self.assertEqual(next(p for p in b.posts() if p.path == path).state, "ready")
        self.assertEqual(git(bare, "rev-list", "--count", "main").strip(), "5")
        self.assertEqual([d for d in os.listdir(os.path.dirname(b.path)) if d.startswith("niwa-publish-")], [])

    def test_refuses_what_isnt_a_draft_any_more_and_writes_nothing(self):
        drafts = {"_drafts/Ready.md": b"---\ntitle: R\npublished: true\n---\nx\n",
                  "_drafts/Draft.md": b"---\ntitle: D\n---\nx\n",
                  "_drafts/Gone.md": b"---\ntitle: G\n---\nx\n",
                  "_drafts/Leaky.md": b"---\ntitle: L\n---\nThe box is at 192.168.1.20, mail me@example.org.\n",
                  "_drafts/notes.txt": b"x\n"}
        work, url, b, pub = self.make(drafts)
        before = remote_refs(url)
        old_draft = self.blob(b, "_drafts/Draft.md")
        with open(os.path.join(work, "_drafts", "Draft.md"), "ab") as f:          # the author edits it after the page
            f.write(b"more\n")
        os.remove(os.path.join(work, "_drafts", "Gone.md"))
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "edit")
        git(work, "push", "-q", url, "main")
        moved = remote_refs(url)
        gone = self.blob(b, "_drafts/Gone.md")
        for path, blob, status, why in (
                ("_drafts/Ready.md", self.blob(b, "_drafts/Ready.md"), 409, "no longer a draft"),
                ("_drafts/Draft.md", old_draft, 409, "changed since"),
                ("_drafts/Gone.md", gone, 409, "moved or removed"),
                ("_drafts/Leaky.md", self.blob(b, "_drafts/Leaky.md"), 422, "the check found 1 error"),
                ("_posts/2026/2026-11-02-live.md", "0" * 40, 409, "only a draft"),
                ("_drafts/notes.txt", "0" * 40, 409, "only a draft")):
            with mock.patch.object(sys, "stdout", io.StringIO()), self.assertRaises(self.bp.Refused, msg=path) as cm:
                pub.publish(path, blob)
            self.assertEqual((cm.exception.status, why in cm.exception.message), (status, True), cm.exception.message)
            self.assertEqual(remote_refs(url), moved)
        with mock.patch.object(sys, "stdout", io.StringIO()), self.assertRaises(self.bp.Refused) as cm:
            pub.publish("_drafts/Leaky.md", self.blob(b, "_drafts/Leaky.md"))
        self.assertEqual([(f[1], f[2]) for f in cm.exception.found], [("error", "address"), ("warn", "email")])
        self.assertNotEqual(moved, before)

    def test_warnings_only_publish(self):
        work, url, b, pub = self.make({"_drafts/Mail.md": b"---\ntitle: M\n---\nWrite to me@example.org.\n"})
        sha, _ = self.publish(pub, "_drafts/Mail.md")
        self.assertEqual(remote_refs(url)["refs/heads/main"], sha)

    def test_a_push_that_loses_the_race_is_rebuilt_on_the_new_main(self):
        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        real, pushes = pub.push, []

        def author_commits(name, data=b"y\n"):
            with open(os.path.join(work, name), "wb") as f:
                f.write(data)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", "author")
            git(work, "push", "-q", url, "main")
            return git(work, "rev-parse", "HEAD").strip()

        def racing(times, edit=None):
            def push(w, sha):
                pushes.append(sha)
                if len(pushes) <= times:
                    author_commits(edit or "other-%d.md" % len(pushes))
                return real(w, sha)
            return push
        with mock.patch.object(pub, "push", racing(1)):                       # one race: rebuilt, pushed
            sha, log = self.publish(pub, "_drafts/D.md")
        bare = url[len("file://"):]
        self.assertEqual(len(pushes), 2)
        self.assertEqual(git(bare, "rev-parse", sha + "^").strip(), git(work, "rev-parse", "HEAD").strip())
        self.assertEqual(remote_refs(url)["refs/heads/main"], sha)
        self.assertEqual(log.count("niwa: blog: published"), 1)

        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        real, pushes[:] = pub.push, []
        with mock.patch.object(pub, "push", racing(1, edit="_drafts/D.md")), \
                self.assertRaises(self.bp.Refused) as cm:                          # the race changed the draft
            self.publish(pub, "_drafts/D.md")
        self.assertIn("changed since", cm.exception.message)
        self.assertEqual(remote_refs(url)["refs/heads/main"], git(work, "rev-parse", "HEAD").strip())

        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        real, pushes[:] = pub.push, []
        with mock.patch.object(pub, "push", racing(99)), self.assertRaises(self.bp.Refused) as cm:   # main keeps moving
            self.publish(pub, "_drafts/D.md")
        self.assertIn("kept moving", cm.exception.message)
        self.assertEqual(len(pushes), self.bp.RETRIES + 1)
        self.assertEqual(remote_refs(url)["refs/heads/main"], git(work, "rev-parse", "HEAD").strip())   # nothing of Niwa's

    def test_a_push_the_blog_refuses_is_not_retried(self):
        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        objects = os.path.join(url[len("file://"):], "objects")         # the blog can't take it (not a race)
        os.chmod(objects, 0o555)
        self.addCleanup(os.chmod, objects, 0o755)
        before = remote_refs(url)
        calls = []
        real = pub.push
        with mock.patch.object(pub, "push", lambda w, sha: calls.append(sha) or real(w, sha)), \
                mock.patch.object(sys, "stdout", io.StringIO()) as out, self.assertRaises(self.bp.Refused) as cm:
            pub.publish("_drafts/D.md", self.blob(b, "_drafts/D.md"))
        self.assertEqual((cm.exception.status, len(calls)), (502, 1))
        self.assertIn("the push to the blog failed", cm.exception.message)
        self.assertIn("niwa: blog: publish _drafts/D.md failed:", out.getvalue())
        self.assertNotIn(self.key, out.getvalue() + cm.exception.message)
        self.assertEqual(remote_refs(url), before)
        self.assertEqual([d for d in os.listdir(os.path.dirname(b.path)) if d.startswith("niwa-publish-")], [])

    def test_the_write_path_runs_only_its_verbs_and_pushes_only_main(self):
        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        sha = "a" * 40
        w = tempfile.mkdtemp(dir=TMP)
        pv = ("push", "--porcelain", "--no-verify")
        for args in (pv + (url, "+%s:refs/heads/main" % sha), pv + (url, "%s:refs/heads/publish" % sha),
                     pv + (url, "%s:refs/tags/v1" % sha), pv + (url, "%s:refs/heads/main" % sha, "x:refs/heads/main"),
                     pv + ("--force", url, "%s:refs/heads/main" % sha), pv + ("file:///elsewhere.git", "%s:refs/heads/main" % sha),
                     ("commit", "-m", "x"), ("update-ref", "refs/heads/main", sha), ("fetch", url), ("config", "a", "b"),
                     ("push", url, "%s:refs/heads/main" % sha), ("push", "--porcelain", url, "+%s:refs/heads/main" % sha),
                     ("push", "--porcelain", url, "%s:refs/heads/publish" % sha),
                     ("push", "--porcelain", url, "%s:main" % sha), ("push", "--porcelain", url, "main"),
                     ("push", "--porcelain", url, ":refs/heads/main"),
                     ("push", "--porcelain", "--force", url, "%s:refs/heads/main" % sha),
                     ("push", "--porcelain", url, "%s:refs/heads/main" % sha, "%s:refs/heads/publish" % sha),
                     ("push", "--porcelain", "file:///elsewhere.git", "%s:refs/heads/main" % sha),
                     ("push", "--porcelain", "--mirror", url), ("push", "--porcelain", "--tags", url), ()):
            with self.assertRaises(self.bm.BlogError, msg=args):
                pub.git(w, *args)
        self.assertEqual(set(self.bp.WRITE_GIT), {"read-tree", "hash-object", "update-index", "write-tree", "diff-tree",
                                                  "commit-tree", "push"})
        with open(self.bp.__file__, encoding="utf-8") as f:
            src = f.read().split('"""', 2)[2]                                     # the code, after its docstring
        self.assertEqual(src.count("subprocess.run("), 1)                      # every call goes through Publisher.git
        for word in ("GitSync", "Writer(", "open(", "update-ref", "--force", "symbolic-ref"):
            self.assertNotIn(word, src, word)
        for verb in ("push", "commit", "commit-tree", "hash-object", "update-index", "update-ref"):   # the read clone's
            with self.assertRaises(self.bm.BlogError, msg=verb):                                     # list is as it was
                b.git(verb)
        self.assertEqual(set(self.bm.READ_ONLY_GIT), {"init", "config", "ls-remote", "fetch", "rev-parse", "ls-tree",
                                                      "cat-file", "log"})
        with mock.patch.dict(os.environ, GIT_SSH_COMMAND="ssh -i /keys/vault -o UserKnownHostsFile=/data/kh",
                             GIT_DIR="/elsewhere"):
            env = pub.env(w)
            self.assertEqual(pub.ssh_command(), "ssh -i %s -o IdentitiesOnly=yes -o BatchMode=yes -o "
                             "UserKnownHostsFile=/data/kh" % self.key)                   # the read clone's known hosts
        self.assertNotIn("GIT_SSH_COMMAND", env)
        self.assertNotIn("GIT_DIR", env)
        self.assertEqual(self.bp.Publisher(b, "/keys/w k", "/etc/niwa/kh").ssh_command(),
                         "ssh -i '/keys/w k' -o IdentitiesOnly=yes -o BatchMode=yes -o UserKnownHostsFile=/etc/niwa/kh")

    def test_the_push_reads_no_git_config_of_the_machines(self):
        """0.26.0: a pushInsteadOf in ~/.gitconfig can't send the push to another repository."""
        home, other = tempfile.mkdtemp(dir=TMP), os.path.join(tempfile.mkdtemp(dir=TMP), "other.git")
        git(TMP, "init", "-q", "--bare", other)
        where = tempfile.mkdtemp(dir=TMP)
        _, url = small_blog(where, {"_drafts/a.md": b"---\ntitle: a\n---\nx\n"})
        with open(os.path.join(home, ".gitconfig"), "w") as f:
            f.write('[url "file://%s"]\n\tpushInsteadOf = %s\n' % (other, url))
        import blog
        import blogpublish
        repo = blog.BlogRepo(url, os.path.join(where, "clone.git"))
        self.assertTrue(repo.sync(), repo.error)
        pub = blogpublish.Publisher(repo, os.path.join(where, "key"))
        blob = repo.entries(repo.heads["main"], ("_drafts/",))["_drafts/a.md"][1]
        with mock.patch.dict(os.environ, HOME=home), mock.patch.object(sys, "stdout", io.StringIO()):
            sha = pub.publish("_drafts/a.md", blob)
        self.assertEqual(remote_refs(url)["refs/heads/main"], sha)
        self.assertEqual(remote_refs("file://" + other), {})

    def test_the_first_clone_checks_out_a_link_as_a_plain_file(self):
        """0.26.0: before the first pull too, so nothing Niwa reads or writes goes through it."""
        where = tempfile.mkdtemp(dir=TMP)
        work = os.path.join(where, "work")
        os.makedirs(work)
        git(work, "init", "-q")
        os.symlink("/etc/hostname", os.path.join(work, "Link.md"))
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "x")
        with mock.patch.object(niwa, "REPO", os.path.join(where, "vault")), mock.patch.object(niwa, "REPO_URL", "file://" + work), \
                mock.patch.object(niwa, "REFERENCE", ""), mock.patch.object(sys, "stdout", io.StringIO()):
            niwa.clone_once()
        self.assertFalse(os.path.islink(os.path.join(where, "vault", "Link.md")))
        with open(os.path.join(where, "vault", "Link.md")) as f:
            self.assertEqual(f.read(), "/etc/hostname")

    def test_it_writes_nothing_into_the_read_clone(self):
        work, url, b, pub = self.make({"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})

        def snapshot():
            out = {}
            for d, _, files in os.walk(b.path):
                for name in files:
                    with open(os.path.join(d, name), "rb") as f:
                        out[os.path.relpath(os.path.join(d, name), b.path)] = f.read()
            return out
        before = snapshot()
        head = b.heads["main"]
        mode, blob = b.entries(head, ("_drafts/",))["_drafts/D.md"]
        w = pub.workdir()
        sha = pub.commit(w, head, [("_drafts/D.md", mode, self.bp.flip(b.raw(blob))[0])], "niwa: publish _drafts/D.md")
        self.assertEqual(pub.push(w, sha), "ok")
        self.assertEqual(snapshot(), before)                                       # not a ref, not an object
        self.assertNotEqual(subprocess.run(["git", "--git-dir", b.path, "cat-file", "-e", sha]).returncode, 0)
        self.assertEqual(remote_refs(url)["refs/heads/main"], sha)
        shutil.rmtree(w)


class BlogPublishPageTest(unittest.TestCase):
    """The Publish button on the Blog tab and its route: drafts only, owner-only form posts, a confirmation first, and
    no button and no route (404) without NIWA_BLOG_WRITE_KEY_FILE."""

    def setUp(self):
        import blog
        import blogpublish
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.work, self.url = demo_blog(self.dir)
        with open(os.path.join(self.work, "_drafts", "Leaky.md"), "w") as f:
            f.write("---\ntitle: Leaky\n---\n\nThe kiln is at 192.168.1.20.\n")
        with open(os.path.join(self.work, "_drafts", "Mail.md"), "w") as f:
            f.write("---\ntitle: Mail\n---\n\nWrite to maker@example.org.\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "leaky")
        git(self.work, "push", "-q", self.url, "main")
        self.blog = blog.BlogRepo(self.url, os.path.join(self.dir, "clone.git"))
        assert self.blog.sync(), self.blog.error
        self.pub = blogpublish.Publisher(self.blog, os.path.join(self.dir, "key"), "", ("garden", "garden@niwa"))
        self.patches = [mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True),
                        mock.patch.object(niwa, "blog_publisher", self.pub),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def form(self, path):
        return {"path": path, "blob": self.blog.tree(self.blog.heads["main"])[path]}

    def test_drafts_and_only_drafts_get_a_publish_button(self):
        body = req("/blog")[1]
        self.assertEqual(body.count('action="/blog/publish"'), 3)                 # Night market, Leaky and Mail
        for state in ("held", "unpublishing", "ready", "live"):
            self.assertNotIn("/blog/publish", BlogTabTest.section(None, body, state), state)
        draft = BlogTabTest.section(None, body, "draft")
        self.assertIn('<input type="hidden" name="path" value="_drafts/Night market.md"><input type="hidden" name="blob" '
                      'value="%s"><button type="submit">Publish</button></form>' % self.form("_drafts/Night market.md")["blob"],
                      draft)
        self.assertNotIn('name="confirm"', body)
        self.assertIn("Publish on a draft sets it to <code>published: true</code>", body)

    def test_publish_asks_first_then_writes_the_one_change(self):
        before = remote_refs(self.url)
        status, body = req("/blog/publish", self.form("_drafts/Night market.md"))
        self.assertEqual(status, 200)
        self.assertIn("<h2>Publish Night market?</h2>", body)
        self.assertIn("The check found nothing.", body)
        self.assertIn('<input type="hidden" name="confirm" value="1"><button type="submit">Publish</button>', body)
        self.assertEqual(remote_refs(self.url), before)                            # the confirmation writes nothing
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            status, body = req("/blog/publish", dict(self.form("_drafts/Night market.md"), confirm="1"))
        self.assertEqual(status, 200, body)
        sha = remote_refs(self.url)["refs/heads/main"]
        self.assertNotEqual(sha, before["refs/heads/main"])
        self.assertIn("<h2>Published to main</h2>", body)
        self.assertIn("commit <code>%s</code>" % sha[:12], body)
        self.assertEqual(out.getvalue().strip().splitlines(),
                         ["niwa: blog: published _drafts/Night market.md as %s on main" % sha])
        self.assertEqual(remote_refs(self.url)["refs/heads/publish"], before["refs/heads/publish"])
        self.assertIn("Night market", BlogTabTest.section(None, req("/blog")[1], "ready"))   # ready at once
        status, body = req("/blog/publish", dict(path="_drafts/Night market.md", blob=sha, confirm="1"))
        self.assertEqual(status, 409)                                              # a second press: refused
        self.assertIn("<h2>Not Published</h2>", body)
        self.assertEqual(remote_refs(self.url)["refs/heads/main"], sha)

    def test_the_confirmation_shows_warnings_and_they_publish(self):
        status, body = req("/blog/publish", self.form("_drafts/Mail.md"))
        self.assertEqual(status, 200)
        self.assertIn('<span class="chip chk-warn">1 Warning</span>', body)
        self.assertIn('<details open class="findings">', body)
        self.assertIn("Line 5: an email address", body)
        self.assertNotIn("maker@example.org", body)
        with mock.patch.object(sys, "stdout", io.StringIO()):
            status, body = req("/blog/publish", dict(self.form("_drafts/Mail.md"), confirm="1"))
        self.assertEqual(status, 200, body)
        self.assertIn("<h2>Published to main</h2>", body)

    def test_scan_errors_refuse_and_say_prepare_would_block_them(self):
        before = remote_refs(self.url)
        for data in (self.form("_drafts/Leaky.md"), dict(self.form("_drafts/Leaky.md"), confirm="1")):
            status, body = req("/blog/publish", data)
            self.assertEqual(status, 422)
            self.assertIn("the check found 1 error. Nothing was written.", body)
            self.assertIn("The blog&rsquo;s prepare step would block them anyway.", body)
            self.assertIn("Line 5: a LAN or tailnet address", body)
            self.assertNotIn("192.168", body)                                    # never the matched value
            self.assertNotIn('name="confirm"', body)
        self.assertEqual(remote_refs(self.url), before)

    def test_only_the_owners_same_origin_form_post(self):
        before = remote_refs(self.url)
        data = dict(self.form("_drafts/Night market.md"), confirm="1")
        self.assertEqual(req("/blog/publish", data, origin=False)[0], 403)        # no Origin or Referer
        self.assertEqual(req("/blog/publish", data, user="stranger@test")[0], 403)
        st, _, _ = call("POST", "/blog/publish", {"Tailscale-User-Login": "owner@test", "Origin": "https://evil.example"},
                        urllib.parse.urlencode(data).encode())
        self.assertEqual(st, 403)
        with mock.patch.object(SERVER.RequestHandlerClass, "owner", lambda self: False):     # admitted, not the owner
            self.assertEqual(req("/blog/publish", data)[0], 403)
        self.assertEqual(remote_refs(self.url), before)
        self.assertEqual(req("/blog/publish")[0], 404)                             # GET: no such page

    def test_without_the_write_key_no_button_and_no_route(self):
        with mock.patch.object(niwa, "blog_publisher", None):
            body = req("/blog")[1]
            self.assertNotIn("/blog/publish", body)
            self.assertNotIn(">Publish</button>", body)
            self.assertIn("Niwa reads them and never changes them.", body)
            before = remote_refs(self.url)
            st, body = req("/blog/publish", dict(self.form("_drafts/Night market.md"), confirm="1"))
            self.assertEqual(st, 404)
            self.assertEqual(remote_refs(self.url), before)
            self.assertEqual(niwa.status(owner=True)["blog"]["publish"], False)
        self.assertEqual(niwa.status(owner=True)["blog"]["publish"], True)
        self.assertNotIn("publish", niwa.status(owner=False)["blog"])

    def test_the_settings_at_start(self):
        d = tempfile.mkdtemp(prefix="niwa-blog-", dir=TMP)
        key = os.path.join(d, "write key")
        with open(key, "w") as f:
            f.write("x\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_BLOG", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(d, "niwa.sqlite3"))
        code = "import niwa; print(niwa.blog_publisher is not None); print(niwa.blog_start_line())"
        run = lambda **extra: subprocess.run([sys.executable, "-c", code], cwd=os.path.join(HERE, "..", "app"),
                                             env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_WRITE_KEY_FILE=key)
        self.assertEqual(r.stdout.splitlines()[-2], "True", r.stderr)
        self.assertIn(", Publish on drafts and Promote to post with its own write key, cloned into", r.stdout.splitlines()[-1])
        self.assertNotIn(key, r.stdout + r.stderr)                                  # never the key's path
        r = run(NIWA_BLOG_REPO_URL=self.url, NIWA_BLOG_WRITE_KEY_FILE=os.path.join(d, "missing"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "False")
        self.assertIn(", read only (Publish and Promote off: NIWA_BLOG_WRITE_KEY_FILE isn't a file Niwa can read), cloned into",
                      r.stdout.splitlines()[-1])
        self.assertNotIn("missing", r.stdout)
        r = run(NIWA_BLOG_REPO_URL=self.url)
        self.assertEqual(r.stdout.splitlines()[-2], "False")
        self.assertIn(", read only, cloned into", r.stdout.splitlines()[-1])
        r = run(NIWA_BLOG_WRITE_KEY_FILE=key)
        self.assertEqual(r.stdout.splitlines()[-2:], ["False", "niwa: NIWA_BLOG_SSH_KEY_FILE, NIWA_BLOG_SSH_KNOWN_HOSTS, "
                         "NIWA_BLOG_PREVIEW_URL, NIWA_BLOG_PUBLIC_URL, NIWA_BLOG_WRITE_KEY_FILE and "
                         "NIWA_BLOG_PUBLISH_STATE_URL are used only with NIWA_BLOG_REPO_URL"])


class BlogCardsTest(unittest.TestCase):
    """blogcards.py: each held post's publish-card state from the blog host's _preview/publish.json, fetched in the
    blog's worker and only shown; missing or bad means nothing to show and one line in the owner's status."""
    HELD, GONE = "_posts/2026/2026-12-18-washi-glue.md", "_posts/2026/2026-09-30-the-first-lantern.md"

    @classmethod
    def setUpClass(cls):
        import blog
        import blogcards
        cls.bc = blogcards
        cls.dir = tempfile.mkdtemp(dir=TMP)
        _, url = demo_blog(cls.dir)
        cls.blog = blog.BlogRepo(url, os.path.join(cls.dir, "clone.git"))
        assert cls.blog.sync(), cls.blog.error
        cls.answers = {}

        class Host(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = cls.answers.get(self.path, (404, b"not found"))
                self.send_response(status)
                if status in (301, 302):
                    self.send_header("Location", "/_preview/publish.json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        cls.host = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Host)
        threading.Thread(target=cls.host.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.host.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.host.shutdown()

    def state(self, doc, path="/_preview/publish.json", status=200):
        self.answers[path] = (status, doc if isinstance(doc, bytes) else json.dumps(doc).encode())
        cards = self.bc.PublishState(self.base + path)
        with mock.patch.object(sys, "stdout", io.StringIO()):
            cards.refresh()
        return cards

    def page(self, cards):
        with mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True), \
                mock.patch.object(niwa, "blog_cards", cards):
            return req("/blog")[1]

    def test_each_state_on_held_and_unpublishing_rows(self):
        names = {"pending": "Waiting for Approval", "approved": "Approved", "declined": "Declined", "expired": "Expired",
                 "published": "Published"}
        chips = {"pending": "chip", "approved": "chip chk-ok", "published": "chip chk-ok", "declined": "chip chk-err",
                 "expired": "chip chk-warn"}
        for state, label in names.items():
            answered = None if state == "pending" else "2026-12-19T08:30:00Z"
            cards = self.state({"posts": {
                self.HELD: {"state": state, "approval": "a1", "asked": "2026-12-18T20:00:00Z", "answered": answered},
                self.GONE: {"state": state, "approval": "a2", "asked": None, "answered": None},
                "_drafts/Night market.md": {"state": state, "asked": "2026-12-18T20:00:00Z"},     # never on a draft
                "_posts/2026/2026-10-14-bamboo-ribs.md": {"state": state}}, "extra": "additive"})  # nor a live post
            self.assertEqual(cards.status(), "4 posts")
            body = self.page(cards)
            held = BlogTabTest.section(None, body, "held")
            when = "2026-12-18T20:00:00Z" if state == "pending" else "2026-12-19T08:30:00Z"
            self.assertIn('<span class="bcard"><span class="%s">%s</span> <time class="bwhen" datetime="%s">%s UTC</time>'
                          '</span>' % (chips[state], label, when, when[:10] + " " + when[11:16]), held)
            self.assertIn('<span class="bcard"><span class="%s">%s</span></span>' % (chips[state], label),
                          BlogTabTest.section(None, body, "unpublishing"))              # no time: none shown
            for other in ("draft", "live", "ready"):
                self.assertNotIn('class="bcard"', BlogTabTest.section(None, body, other), (state, other))

    def test_missing_or_bad_shows_nothing_and_one_status_line(self):
        cases = [
            (None, "/missing.json", 404, "publish.json: HTTP 404"),
            (b"oops", "/err.json", 500, "publish.json: HTTP 500"),
            (b"{}", "/moved.json", 302, "publish.json: HTTP 302"),                  # never followed
            (b"{not json", "/bad.json", 200, "publish.json: not the contract's JSON"),
            ({"posts": []}, "/shape.json", 200, "publish.json: not the contract's JSON (no posts object)"),
            ({"posts": {self.HELD: {"state": "maybe"}}}, "/unknown.json", 200, "0 posts"),   # an unknown state
            ({"posts": {"_posts/elsewhere.md": {"state": "approved"}}}, "/other.json", 200, "1 post"),   # not this post
            ({"posts": {self.HELD: {"state": "approved", "asked": "yesterday", "answered": 5}}}, "/times.json", 200,
             "1 post"),
        ]
        for doc, path, status, line in cases:
            if doc is None:
                cards = self.bc.PublishState(self.base + path)
                with mock.patch.object(sys, "stdout", io.StringIO()):
                    cards.refresh()
            else:
                cards = self.state(doc, path, status)
            self.assertTrue(cards.status().startswith(line), (path, cards.status()))
            body = self.page(cards)
            self.assertNotIn("blogerr", body, path)                                  # not an error on the tab
            held = BlogTabTest.section(None, body, "held")
            if path == "/times.json":                                                # bad times: the state, no time
                self.assertIn('<span class="bcard"><span class="chip chk-ok">Approved</span></span>', held)
            else:
                self.assertNotIn('class="bcard"', body, path)
            with mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa, "blog_cards", cards):
                self.assertTrue(niwa.status(owner=True)["blog"]["publish_state"].startswith(line))
                self.assertNotIn("publish_state", niwa.status(owner=False)["blog"])
        cards = self.bc.PublishState("http://127.0.0.1:9/_preview/publish.json")       # nothing listens
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            cards.refresh()
            cards.refresh()
        self.assertTrue(cards.status().startswith("publish.json: unreachable"), cards.status())
        self.assertEqual(out.getvalue().count("\n"), 1)                              # one log line, not one a poll
        with mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa, "blog_cards", None):
            self.assertEqual(niwa.status(owner=True)["blog"]["publish_state"], "off")

    def test_it_is_fetched_in_the_blogs_worker_never_on_a_page_request(self):
        cards = self.state({"posts": {self.HELD: {"state": "approved", "answered": "2026-12-19T08:30:00Z"}}})
        never = mock.Mock(side_effect=AssertionError("fetched on a page"))
        with mock.patch.object(self.bc, "urllib", mock.Mock(request=mock.Mock(build_opener=never, urlopen=never))), \
                mock.patch.object(cards, "refresh", never):
            body = self.page(cards)
        self.assertIn("Approved", BlogTabTest.section(None, body, "held"))
        self.assertEqual(never.call_count, 0)
        order = []

        class Stop(Exception):
            pass
        with mock.patch.object(self.blog, "sync", lambda: order.append("sync")), \
                mock.patch.object(self.blog_mod().time, "sleep", side_effect=Stop):
            with self.assertRaises(Stop):
                self.blog.worker(60, lambda: order.append("cards"))
        self.assertEqual(order, ["sync", "cards"])
        with mock.patch.object(self.blog, "sync", lambda: None), \
                mock.patch.object(self.blog_mod().time, "sleep", side_effect=Stop), \
                mock.patch.object(sys, "stdout", io.StringIO()) as out:
            with self.assertRaises(Stop):                                    # a failing after() never stops the fetches
                self.blog.worker(60, mock.Mock(side_effect=RuntimeError("boom")))
        self.assertIn("niwa: blog: boom", out.getvalue())
        self.assertEqual(self.bc.TIMEOUT, 5)

    def blog_mod(self):
        import blog
        return blog

    def test_the_address(self):
        d = tempfile.mkdtemp(prefix="niwa-cards-", dir=TMP)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_BLOG", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(d, "niwa.sqlite3"), NIWA_BLOG_REPO_URL=self.blog.url)
        code = "import niwa; c = niwa.blog_cards; print(c and c.url); print(niwa.blog_start_line())"
        run = lambda **extra: subprocess.run([sys.executable, "-c", code], cwd=os.path.join(HERE, "..", "app"),
                                             env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        r = run(NIWA_BLOG_PREVIEW_URL="https://preview.example/drafts/")
        self.assertEqual(r.stdout.splitlines()[-2], "https://preview.example/drafts/_preview/publish.json", r.stderr)
        self.assertIn("; publish cards https://preview.example/drafts/_preview/publish.json; public blog off; previews",
                      r.stdout)
        r = run(NIWA_BLOG_PREVIEW_URL="https://preview.example", NIWA_BLOG_PUBLISH_STATE_URL="https://cards.example/p.json")
        self.assertEqual(r.stdout.splitlines()[-2], "https://cards.example/p.json")
        r = run(NIWA_BLOG_PUBLISH_STATE_URL="https://cards.example/p.json")                  # no preview needed
        self.assertEqual(r.stdout.splitlines()[-2], "https://cards.example/p.json")
        r = run()
        self.assertEqual(r.stdout.splitlines()[-2], "None")
        self.assertIn("; publish cards off; public blog off; previews off", r.stdout)
        r = run(NIWA_BLOG_PREVIEW_URL="https://preview.example", NIWA_BLOG_PUBLISH_STATE_URL="https://u:s3cr3tvalue@c.example/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "None")                          # a bad one: off, never the value
        self.assertIn("; publish cards off: NIWA_BLOG_PUBLISH_STATE_URL ignored, it must not carry a user name or "
                      "password;", r.stdout)
        self.assertNotIn("s3cr3tvalue", r.stdout + r.stderr)


class BlogStreamTest(unittest.TestCase):
    """0.24.0: the blog's posts in the owner's Stream, as entries of their own kind: each live post on its date,
    "posted to the blog", each held one on its date, "waiting for approval". Never in the public stream, Gemini or
    Gopher (PublicGardenTest sweeps those with these entries present)."""

    @classmethod
    def setUpClass(cls):
        import blog
        cls.dir = tempfile.mkdtemp(dir=TMP)
        _, url = demo_blog(cls.dir)
        cls.blog = blog.BlogRepo(url, os.path.join(cls.dir, "clone.git"))
        assert cls.blog.sync(), cls.blog.error

    def setUp(self):
        import datetime
        self.patches = [mock.patch.object(niwa.stream, "today", lambda: datetime.date(2026, 12, 20)),
                        mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example"),
                        mock.patch.object(niwa, "BLOG_PUBLIC", "https://blog.example.com")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def blog_entries(self, d):
        return [x for w in d["weeks"] for x in [y for day in w["days"] for y in day["entries"]] + w["entries"]
                if x["kind"] == "blog"]

    def test_live_and_held_posts_are_entries_on_their_dates(self):
        import datetime
        d = niwa.stream.build(niwa.garden, blog=self.blog, blog_link=niwa.blog_post_link)
        got = [(x["date"], x["state"], x["event"], x["title"], x["text"], x["url"]) for x in self.blog_entries(d)]
        self.assertEqual(sorted(got), [
            (datetime.date(2026, 12, 16), "live", "posted to the blog", "Choosing washi",
             "Which paper lets the light through.", "https://blog.example.com/blog/2026/choosing-washi/"),
            (datetime.date(2026, 12, 18), "held", "waiting for approval", "Washi glue", "Wheat paste, thin.",
             "https://preview.example/blog/2026/washi-glue/")])            # held: not on the public blog yet
        # drafts, the ready one, the one being withdrawn and live posts older than the 30 days: none
        week = d["weeks"][0]
        self.assertTrue(week["current"])
        self.assertEqual([day["date"] for day in week["days"] if any(x["kind"] == "blog" for x in day["entries"])],
                         [datetime.date(2026, 12, 18), datetime.date(2026, 12, 16)])

    def test_the_link_falls_back_to_the_preview_then_to_none(self):
        with mock.patch.object(niwa, "BLOG_PUBLIC", ""):
            urls = {x["title"]: x["url"] for x in self.blog_entries(
                niwa.stream.build(niwa.garden, blog=self.blog, blog_link=niwa.blog_post_link))}
        self.assertEqual(urls["Choosing washi"], "https://preview.example/blog/2026/choosing-washi/")
        with mock.patch.object(niwa, "BLOG_PUBLIC", ""), mock.patch.object(niwa, "BLOG_PREVIEW", ""):
            _, body = req("/stream")
        self.assertIn('<li class="dentry blog live"><span class="ev ev-blog">posted to the blog</span> Choosing washi '
                      '<span class="utext">Which paper lets the light through.</span></li>', body)

    def test_the_owners_stream_shows_them(self):
        status, headers, body = call("GET", "/stream", {"Tailscale-User-Login": "owner@test"})
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        self.assertIn('<li class="dentry blog live"><span class="ev ev-blog">posted to the blog</span> '
                      '<a href="https://blog.example.com/blog/2026/choosing-washi/">Choosing washi</a> '
                      '<span class="utext">Which paper lets the light through.</span></li>', body)
        self.assertIn('<li class="dentry blog held"><span class="ev ev-blog">waiting for approval</span> '
                      '<a href="https://preview.example/blog/2026/washi-glue/">Washi glue</a>', body)
        for never in ("Night market", "A stand for the lantern", "The first lantern", "Folding a paper lantern"):
            self.assertNotIn(never, body)
        self.assertIn('<h4 class="dayhead">Wed Dec 16</h4>', body)

    def test_an_older_week_counts_them(self):
        import datetime
        with mock.patch.object(niwa.stream, "today", lambda: datetime.date(2026, 12, 30)):
            d = niwa.stream.build(niwa.garden, blog=self.blog, blog_link=niwa.blog_post_link)
        week = next(w for w in d["weeks"] if w["start"] == datetime.date(2026, 12, 14))
        self.assertEqual(sorted(x["title"] for x in week["entries"] if x["kind"] == "blog"), ["Choosing washi", "Washi glue"])
        self.assertEqual((week["summary"]["blog"], week["summary"]["waiting"]), (1, 1))
        text = niwa.stream.summary_text(week["summary"])
        self.assertTrue(text.endswith("1 blog post; 1 post waiting for approval"), text)
        self.assertEqual(niwa.stream.summary_text({"done": [], "started": [], "milestones": 0, "updates": 0,
                                                   "systems": 0, "garden": 0}), "a quiet week")   # an old summary still reads

    def test_never_without_the_blog_or_in_the_public_stream(self):
        self.assertEqual(self.blog_entries(niwa.stream.build(niwa.garden)), [])
        self.assertEqual(self.blog_entries(niwa.stream.build(niwa.garden, public=True, blog=self.blog,
                                                             blog_link=niwa.blog_post_link)), [])
        with mock.patch.object(niwa, "blog", None), mock.patch.object(niwa.shell, "BLOG", False):
            body = req("/stream")[1]
        self.assertNotIn("Choosing washi", body)
        self.assertNotIn("ev-blog", body)

    def test_a_blog_that_cant_be_read_leaves_the_stream_as_it_was(self):
        import blog
        out = io.StringIO()
        with mock.patch.object(self.blog, "posts", side_effect=blog.BlogError("git cat-file failed")), \
                mock.patch.object(sys, "stdout", out):
            status, body = req("/stream")
        self.assertEqual(status, 200)
        self.assertNotIn("ev-blog", body)
        self.assertIn("niwa: blog: git cat-file failed", out.getvalue())

    def test_the_entry_colour_is_one_the_contrast_test_checks(self):
        """Style guide rule 4: .ev-blog is --orange, which the chip contrast test checks on the page and on a card in
        all ten themes."""
        with open(os.path.join(HERE, "..", "app", "static", "niwa.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn(".ev-blog { color: var(--orange); }", css)


class BlogPublicUrlTest(unittest.TestCase):
    """0.24.0: NIWA_BLOG_PUBLIC_URL, the public blog's address, read like NIWA_BLOG_PREVIEW_URL: a bad one turns its
    links off and never stops Niwa, and nothing names its value."""

    def test_the_setting(self):
        _, url = demo_blog(tempfile.mkdtemp(dir=TMP))
        d = tempfile.mkdtemp(prefix="niwa-public-blog-", dir=TMP)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NIWA_BLOG", "MACHIYA_"))}
        env.update(NIWA_DB=os.path.join(d, "niwa.sqlite3"))
        code = "import niwa; print(repr(niwa.BLOG_PUBLIC), repr(niwa.BLOG_PUBLIC_ERROR)); print(niwa.blog_start_line())"
        run = lambda **extra: subprocess.run([sys.executable, "-c", code], cwd=os.path.join(HERE, "..", "app"),
                                             env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        r = run(NIWA_BLOG_REPO_URL=url, NIWA_BLOG_PUBLIC_URL="https://blog.example.com/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2], "'https://blog.example.com' ''")
        self.assertIn("; public blog https://blog.example.com; previews off", r.stdout.splitlines()[-1])
        for bad, why in (("https://me:s3cr3tvalue@blog.example.com", "it must not carry a user name or password"),
                         ("blog.example.com", "it must start with http:// or https://"),
                         ("https://blog.example.com/?s3cr3tvalue", "it must not have a query (?) or a fragment (#)")):
            r = run(NIWA_BLOG_REPO_URL=url, NIWA_BLOG_PUBLIC_URL=bad)
            self.assertEqual(r.returncode, 0, r.stderr)                            # Niwa starts, links off
            self.assertEqual(r.stdout.splitlines()[-2], "'' %r" % why)
            self.assertIn("; public blog off: NIWA_BLOG_PUBLIC_URL ignored, %s; previews" % why, r.stdout)
            self.assertNotIn("s3cr3tvalue", r.stdout + r.stderr)
            self.assertNotIn("blog.example.com", r.stdout.splitlines()[-1].split("; public blog")[1])
        r = run(NIWA_BLOG_PUBLIC_URL="https://me:s3cr3tvalue@blog.example.com")    # the blog off: not even read
        self.assertEqual(r.stdout.splitlines()[-2], "'' ''")
        self.assertIn("NIWA_BLOG_PUBLIC_URL", r.stdout.splitlines()[-1])
        self.assertIn("used only with NIWA_BLOG_REPO_URL", r.stdout.splitlines()[-1])

    def test_the_blog_tab_says_why_it_was_ignored(self):
        import blog
        b = blog.BlogRepo(demo_blog(tempfile.mkdtemp(dir=TMP))[1], os.path.join(TMP, "public-url-blog.git"))
        assert b.sync(), b.error
        with mock.patch.object(niwa, "blog", b), mock.patch.object(niwa.shell, "BLOG", True), \
                mock.patch.object(niwa, "BLOG_PUBLIC_ERROR", "it must start with http:// or https://"):
            body = req("/blog")[1]
        self.assertIn('<p class="none blogerr">No links to the public blog: <code>NIWA_BLOG_PUBLIC_URL</code> was ignored '
                      'because it must start with http:// or https://. Fix it and restart Niwa.</p>', body)
        with mock.patch.object(niwa, "blog", b), mock.patch.object(niwa.shell, "BLOG", True):
            self.assertNotIn("NIWA_BLOG_PUBLIC_URL", req("/blog")[1])


class BlogCrossLinksTest(unittest.TestCase):
    """0.24.0: read-only links between garden notes and blog posts, on the owner's pages only (blogrefs.py). A live post
    that links a note's public page, its Kura page or [[it]] shows on the note's page as "Cited in the Blog"; a
    published note that links a post's public or preview address shows on the post's Blog tab row as "Linked from the
    garden". PublicGardenTest checks that the public garden, Gemini and Gopher show none of it."""

    @classmethod
    def setUpClass(cls):
        import blog
        cls.dir = tempfile.mkdtemp(dir=TMP)
        _, url = demo_blog(cls.dir)
        cls.blog = blog.BlogRepo(url, os.path.join(cls.dir, "clone.git"))
        assert cls.blog.sync(), cls.blog.error
        _, url = small_blog(os.path.join(cls.dir, "small"), {
            "_posts/2026/2026-12-01-kura-notes.md":
                b"---\ntitle: Kura notes\n---\n\nSee https://kura.example/n/Notes/Kura%20only/?view=full#top, and "
                b"[the garden](https://garden.example.com/n/Notes/Nowhere).\n",
            "_posts/2026/2026-12-02-not-yet.md":
                b"---\ntitle: Not yet\npublished: false\n---\n\nSee https://garden.example.com/n/Notes/Washi%20paper.\n",
            "_drafts/A draft.md": b"---\ntitle: A draft\n---\n\nAbout [[Glue and paste]].\n",
        })
        cls.small = blog.BlogRepo(url, os.path.join(cls.dir, "small-clone.git"))
        assert cls.small.sync(), cls.small.error

    def setUp(self):
        self.made = [
            write_note("Notes/Washi paper.md", "---\ntitle: Washi paper\npublish: true\n---\nKozo, gampi, mitsumata.\n"),
            write_note("Notes/Glue and paste.md", "---\ntitle: Glue and paste\npublish: true\n---\nWheat paste.\n"),
            write_note("Notes/Kura only.md", "---\ntitle: Kura only\n---\nNot in the garden.\n"),
            write_note("Notes/Lantern log.md", "---\ntitle: Lantern log\npublish: true\n---\nI wrote it up: "
                       "https://blog.example.com/blog/2026/choosing-washi/ and the glue at "
                       "[the preview](https://preview.example/blog/2026/washi-glue?draft=1).\n"),
            write_note("Notes/Draft log.md", "---\ntitle: Draft log\n---\nhttps://blog.example.com/blog/2025/a-trip-to-kyoto/\n"),
            write_note("Notes/Elsewhere.md", "---\ntitle: Elsewhere\npublish: true\n---\n"
                       "https://other.example/blog/2025/a-trip-to-kyoto/ and https://blog.example.com/blog/2026/no-such-post/\n"),
        ]
        self.patches = [mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example"),
                        mock.patch.object(niwa, "BLOG_PUBLIC", "https://blog.example.com"),
                        mock.patch.object(niwa, "GARDEN_URL", "https://garden.example.com"),
                        mock.patch.object(niwa.shell, "KURA_URL", "https://kura.example")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for path in self.made:
            os.remove(path)
        niwa.garden.revision += "x"

    def cited(self, slug):
        body = req("/n/" + urllib.parse.quote(slug))[1]
        if "Cited in the Blog" not in body:
            return None
        sec = body[body.index("Cited in the Blog"):]
        return sec[:sec.index("</section>")]

    def row(self, body, title):
        start = body.index('<span class="title">%s</span>' % title)
        return body[start:body.index("</li>", start)]

    def test_a_live_post_that_links_a_notes_public_page_or_wikilinks_it(self):
        for slug in ("Notes/Washi paper", "Notes/Glue and paste"):
            self.assertEqual(self.cited(slug), 'Cited in the Blog</h3><ul class="garden-list plain blogcited"><li>'
                             '<a href="https://blog.example.com/blog/2026/choosing-washi/">Choosing washi</a></li></ul>', slug)
        self.assertIsNone(self.cited("Notes/Lantern log"))                       # not cited: no section
        with mock.patch.object(niwa, "BLOG_PUBLIC", ""):                          # the link falls back to the preview
            self.assertIn('<a href="https://preview.example/blog/2026/choosing-washi/">Choosing washi</a>',
                          self.cited("Notes/Washi paper"))
        with mock.patch.object(niwa, "BLOG_PUBLIC", ""), mock.patch.object(niwa, "BLOG_PREVIEW", ""):
            self.assertIn("<li>Choosing washi</li>", self.cited("Notes/Washi paper"))   # neither: the title alone
        with mock.patch.object(niwa, "GARDEN_URL", ""):                           # unset: only the wikilink counts
            self.assertIsNone(self.cited("Notes/Washi paper"))
            self.assertIsNotNone(self.cited("Notes/Glue and paste"))
        body = req("/n/Notes/Washi%20paper")[1]
        self.assertLess(body.index("Cited in the Blog"), body.index("</main>"))

    def test_kura_links_drafts_held_posts_and_unknown_notes(self):
        with mock.patch.object(niwa, "blog", self.small):
            self.assertIn('<li><a href="https://blog.example.com/blog/2026/kura-notes/">Kura notes</a></li>',
                          self.cited("Notes/Kura only"))                        # a Kura link, its query and # dropped
            self.assertIsNone(self.cited("Notes/Washi paper"))                  # a held post doesn't cite
            self.assertIsNone(self.cited("Notes/Glue and paste"))              # nor does a draft
            refs = niwa.blog_refs()
            self.assertEqual(sorted(refs._cited), ["Notes/Kura only.md"])        # Notes/Nowhere isn't a note
            with mock.patch.object(niwa.shell, "KURA_URL", ""):
                self.assertIsNone(self.cited("Notes/Kura only"))

    def test_a_published_note_that_links_a_post_shows_on_its_row(self):
        body = req("/blog")[1]
        self.assertIn('<p class="bstate blinked">Linked from the garden: <a class="thing is-garden" '
                      'href="/n/Notes/Lantern%20log">Lantern log</a></p>', self.row(body, "Choosing washi"))
        self.assertIn('Linked from the garden: <a class="thing is-garden" href="/n/Notes/Lantern%20log">Lantern log</a>',
                      self.row(body, "Washi glue"))                             # the preview address, no trailing /
        self.assertNotIn("Linked from the garden", self.row(body, "A trip to Kyoto"))   # an unpublished note, another host
        self.assertEqual(body.count("Linked from the garden"), 2)
        with mock.patch.object(niwa, "BLOG_PUBLIC", ""):
            body = req("/blog")[1]
        self.assertNotIn("Linked from the garden", self.row(body, "Choosing washi"))
        self.assertIn("Linked from the garden", self.row(body, "Washi glue"))

    def test_refreshed_when_the_garden_or_the_blog_changes_and_kept_otherwise(self):
        import blogrefs
        calls = []
        real = blogrefs.CrossLinks.citations
        with mock.patch.object(blogrefs.CrossLinks, "citations",
                               staticmethod(lambda *a: calls.append(1) or real(*a))):
            req("/n/Notes/Washi%20paper")
            req("/blog")
            self.assertEqual(len(calls), 1)                                       # one state: worked out once
            self.made.append(write_note("Notes/Second log.md", "---\ntitle: Second log\npublish: true\n---\n"
                                        "https://blog.example.com/blog/2026/choosing-washi/\n"))
            self.assertIn("Second log", self.row(req("/blog")[1], "Choosing washi"))
            self.assertEqual(len(calls), 2)
            with mock.patch.dict(self.blog.heads, {"main": self.blog.heads["main"] + "x"}), \
                    mock.patch.object(self.blog, "posts", return_value=[]):
                self.assertIsNone(self.cited("Notes/Washi paper"))             # a new blog head: worked out again
            self.assertEqual(len(calls), 3)

    def test_a_blog_that_cant_be_read_leaves_the_note_page_as_it_was(self):
        import blog
        with mock.patch.dict(self.blog.heads, {"main": self.blog.heads["main"] + "y"}), \
                mock.patch.object(self.blog, "posts", side_effect=blog.BlogError("git ls-tree failed")), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            status, body = req("/n/Notes/Washi%20paper")
        self.assertEqual(status, 200)
        self.assertNotIn("Cited in the Blog", body)
        with mock.patch.object(niwa, "blog", None), mock.patch.object(niwa.shell, "BLOG", False):
            self.assertNotIn("Cited in the Blog", req("/n/Notes/Washi%20paper")[1])     # the blog off: nothing

    def test_a_posts_permalink_is_its_url(self):
        import blog
        post = lambda fm, path="_posts/2008/2008-03-01-old-notes.html": blog.classify(path, "---\n%s---\nx\n" % fm, True)
        self.assertEqual(post("title: A\n").url, "/blog/2008/old-notes/")                    # none: the Jekyll URL
        for fm, want in (("permalink: /2008/03/old-notes.html\n", "/2008/03/old-notes.html"),
                         ("permalink: /blog/2007/no-slash\n", "/blog/2007/no-slash"),         # as written, no / added
                         ("permalink: notes/old/\n", "/notes/old/"),                          # a leading / added
                         ("permalink: \"/quoted/\"\n", "/quoted/"),
                         ("permalink:\n", "/blog/2008/old-notes/"), ("permalink: 2008\n", "/blog/2008/old-notes/"),
                         ("permalink: https://elsewhere.example/x/\n", "/blog/2008/old-notes/"),
                         ("permalink: [/a/, /b/]\n", "/blog/2008/old-notes/")):
            self.assertEqual(post(fm).url, want, fm)
        self.assertEqual(post("permalink: /lantern-stand/\n", "_drafts/Lantern stand.md").url, "/lantern-stand/")
        self.assertEqual(post("permalink: /blog/2007/no-slash\nredirect_from:\n  - /old/one\n  - /old/two/\n"
                              "  - /blog/2007/no-slash/\n  - https://elsewhere.example/x/\n  - 7\n").addresses,
                         ["/blog/2007/no-slash/", "/old/one/", "/old/two/"])              # each once, with a /
        self.assertEqual(post("redirect_from: /old-notes/\n").addresses, ["/blog/2008/old-notes/", "/old-notes/"])
        self.assertEqual(post("redirect_from:\n").addresses, ["/blog/2008/old-notes/"])

    def test_permalinks_and_redirect_from_in_the_cross_links(self):
        import blog
        _, url = small_blog(tempfile.mkdtemp(dir=TMP), {
            "_posts/2007/2007-05-01-no-slash.md":
                b"---\ntitle: No slash\npermalink: /blog/2007/no-slash\n---\n\nAbout [[Washi paper]].\n",
            "_posts/2008/2008-03-01-old-notes.html":
                b"---\ntitle: Old notes\npermalink: /2008/03/old-notes.html\nredirect_from:\n  - /notes/old/\n---\n<p>x</p>\n",
            "_posts/2026/2026-12-03-moved.md": b"---\ntitle: Moved\nredirect_from: /moved\n---\n\nx\n",
        })
        small = blog.BlogRepo(url, os.path.join(self.dir, "permalink-clone.git"))
        self.assertTrue(small.sync(), small.error)
        self.made += [
            write_note("Notes/Old links.md", "---\ntitle: Old links\npublish: true\n---\n"
                       "https://blog.example.com/blog/2007/no-slash and https://preview.example/notes/old\n"),
            write_note("Notes/Slash links.md", "---\ntitle: Slash links\npublish: true\n---\n"
                       "https://blog.example.com/blog/2007/no-slash/?ref=x and https://blog.example.com/moved/ and "
                       "https://blog.example.com/blog/2026/moved\n"),
            write_note("Notes/Not them.md", "---\ntitle: Not them\npublish: true\n---\n"
                       "https://blog.example.com/blog/2007/no-slash/more and https://blog.example.com/blog/2008/old-notes/\n"),
        ]
        with mock.patch.object(niwa, "blog", small):
            refs = niwa.blog_refs()
            names = lambda path: sorted(n.title for n in refs.linked(path))
            self.assertEqual(names("_posts/2007/2007-05-01-no-slash.md"), ["Old links", "Slash links"])   # either way
            self.assertEqual(names("_posts/2008/2008-03-01-old-notes.html"), ["Old links"])   # a redirect_from entry
            self.assertEqual(names("_posts/2026/2026-12-03-moved.md"), ["Slash links"])       # both its addresses, once
            self.assertEqual(self.cited("Notes/Washi paper"), 'Cited in the Blog</h3><ul class="garden-list plain '
                             'blogcited"><li><a href="https://blog.example.com/blog/2007/no-slash">No slash</a></li></ul>')
            self.assertIn('Linked from the garden: <a class="thing is-garden" href="/n/Notes/Old%20links">Old links</a>',
                          self.row(req("/blog")[1], "Old notes"))

    def test_it_writes_nothing(self):
        before = (git(niwa.garden.repo, "status", "--porcelain"), git(self.blog.path, "for-each-ref"))
        for path in ("/n/Notes/Washi%20paper", "/blog", "/stream"):
            self.assertEqual(req(path)[0], 200)
        self.assertEqual((git(niwa.garden.repo, "status", "--porcelain"), git(self.blog.path, "for-each-ref")), before)


class HiddenLinksTest(unittest.TestCase):
    def test_a_link_in_a_comment_isnt_a_link(self):
        """0.26.0: Linked From and Nearby follow what the page shows."""
        made = [write_note("Notes/Kiln a.md", "---\ntitle: Kiln a\npublish: true\nup: \"[[Kiln d]]\"\n---\n"
                                              "<!-- [[Kiln b]] and [[Kiln c]] --> See [[Kiln c]].\n")]
        made += [write_note("Notes/Kiln %s.md" % x, "---\ntitle: Kiln %s\npublish: true\n---\nx\n" % x) for x in "bcd"]
        try:
            g = niwa.garden
            a, b, c, d = (g.get("Notes/Kiln " + x) for x in "abcd")
            self.assertEqual(a.links, {c.rel, d.rel})
            self.assertEqual([[n.title for n in g.linked_from(x)] for x in (b, c, d)], [[], ["Kiln a"], ["Kiln a"]])
            self.assertEqual(g.nearby(b), [])
            self.assertNotIn("Linked From", req("/n/Notes/Kiln%20b")[1])
        finally:
            for path in made:
                os.remove(path)
            niwa.garden.revision += "x"


class ImagesTest(unittest.TestCase):
    """0.26.0: images.clean keeps the parts a picture is drawn from, byte for byte, and drops the rest."""
    TIFF = b"II*\0" + struct.pack("<IHHHIHHHHIII", 8, 2, 0x0112, 3, 1, 6, 0, 0x8825, 4, 1, 99, 0) + b"GPS HERE"
    TURN = b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, 6, 0, 0)            # which way up, and nothing else

    def clean(self, data, name="x"):
        import images
        new = images.clean(name, data)
        self.assertEqual(images.clean(name, new), new)                                  # cleaned twice is cleaned once
        return new

    def bad(self, data, why, name="x"):
        import images
        with self.assertRaises(images.BadImage) as cm:
            images.clean(name, data)
        self.assertIn(why, str(cm.exception))

    def test_png(self):
        keep = png_part(b"gAMA", b"\0\0\xb1\x8f")
        self.assertEqual(self.clean(png(5, keep, png_part(b"iTXt", b"XML:com.adobe.xmp\0"), png_part(b"tIME", b"1234567"),
                                        png_part(b"zTXt", b"x"), png_part(b"prVt", b"x")) + b"after the end"), png(5, keep))
        self.assertEqual(self.clean(png(5, png_part(b"eXIf", self.TIFF))), png(5, png_part(b"eXIf", self.TURN)))
        self.assertEqual(self.clean(png(5, png_part(b"eXIf", b"no TIFF"))), png(5))
        self.bad(png(5, png_part(b"CgBI", b"x")), "a part Niwa doesn't know")
        self.bad(png()[:8] + png_part(b"IDAT") + png_part(b"IEND"), "cut short")
        for cut in range(8, len(png())):
            self.bad(png()[:cut], "cut short")

    @mock.patch("icc.clean", bytes)                    # test_icc.py is about what is in a profile, this about its place
    def test_jpeg(self):
        part = lambda marker, body: b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body
        table, frame, icc = part(0xDB, b"q" * 65), part(0xC2, b"f" * 15), part(0xE2, b"ICC_PROFILE\0\1\1p")
        adobe, scan = part(0xEE, b"Adobe\0d\0\0\0\0\1"), part(0xDA, b"s" * 10) + b"data\xff\x00\xff\xd3more"
        jfif = b"JFIF\0\1\2\1\0H\0H"
        picture = icc + adobe + table + frame + scan + part(0xC4, b"h" * 20) + scan
        dirty = (b"\xff\xd8" + part(0xE0, jfif + b"\1\1RGB") + part(0xE0, b"JFXX\0thumb") + part(0xE1, b"Exif\0\0" + self.TIFF)
                 + part(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x/>") + part(0xE2, b"MPF\0x") + part(0xED, b"Photoshop 3.0\0IPTC")
                 + part(0xFE, b"a comment") + b"\xff\xff" + picture + b"\xff\xd9" + b"\xff\xd8 a second picture \xff\xd9")
        self.assertEqual(self.clean(dirty), b"\xff\xd8" + part(0xE0, jfif + b"\0\0") + part(0xE1, b"Exif\0\0" + self.TURN)
                         + picture + b"\xff\xd9")
        self.assertEqual(self.clean(b"\xff\xd8" + frame + scan + b"\xff\xd9"), b"\xff\xd8" + frame + scan + b"\xff\xd9")
        self.bad(b"\xff\xd8" + frame + scan, "cut short")
        self.bad(b"\xff\xd8" + frame + b"\xff\xd9", "no picture")
        self.bad(b"\xff\xd8" + frame + b"junk" + scan + b"\xff\xd9", "cut short")

    def test_gif(self):
        head, colors = b"GIF89a\1\0\1\0\x80\0\0", b"\0\0\0\xff\xff\xff"
        loop, control = b"!\xff\x0bNETSCAPE2.0\3\1\5\0\0", b"!\xf9\4\0\x0a\0\0\0"
        frame = b",\0\0\0\0\1\0\1\0\0\2\2L\1\0"
        dirty = (head + colors + loop + b"!\xfe\5notes\0" + b"!\xff\x0bXMP DataXMP\3<x>\0" + control + frame
                 + control + b"!\1\1t\0" + frame + b";after the end")
        self.assertEqual(self.clean(dirty), head + colors + loop + control + frame + frame + b";")
        self.bad(head + colors + frame, "cut short")
        self.bad(head + colors + b";", "no picture")

    @mock.patch("icc.clean", bytes)
    def test_webp(self):
        part = lambda kind, body: kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2)
        riff = lambda *parts: b"RIFF" + struct.pack("<I", 4 + len(b"".join(parts))) + b"WEBP" + b"".join(parts)
        size, icc = b"\0\0\0\1\0\0\1\0\0", part(b"ICCP", b"icc.")
        frame = lambda *more: part(b"ANMF", b"p" * 16 + part(b"VP8 ", b"odd") + b"".join(more))
        dirty = riff(part(b"VP8X", b"\x2e" + size), icc, part(b"ANIM", b"a" * 6), frame(part(b"note", b"x")),
                     part(b"EXIF", b"Exif\0\0" + self.TIFF), part(b"XMP ", b"<x/>"), part(b"what", b"x"))
        self.assertEqual(self.clean(dirty + b"tail"), riff(part(b"VP8X", b"\x2a" + size), icc, part(b"ANIM", b"a" * 6), frame(),
                                                         part(b"EXIF", self.TURN)))
        self.assertEqual(self.clean(riff(part(b"VP8X", b"\x0c" + size), part(b"VP8L", b"x"), part(b"EXIF", b"?"))),
                         riff(part(b"VP8X", b"\0" + size), part(b"VP8L", b"x")))
        self.bad(dirty[:60], "cut short")

    def test_svg(self):
        import images
        inside = lambda data: b"data:image/png;base64," + base64.b64encode(data)
        svg = lambda body, more=b"": b'<svg xmlns="http://www.w3.org/2000/svg" ' + more + b">" + body + b"</svg>\n"
        dirty = (b'<?xml version="1.0"?><!DOCTYPE svg PUBLIC "a" "b"><!-- by me -->'
                 b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:i="http://www.inkscape.org/namespaces/inkscape" '
                 b'xmlns:x="http://www.w3.org/1999/xlink" i:export-filename="/home/me/x.png" content="the source" data-name="L" '
                 b'viewBox="0 0 9 9" onload="run()"><metadata>me</metadata>A<script>run()</script>B<i:view/>C<!-- no -->D'
                 b'<style>a{fill:red}</style><g id="g"/><use x:href="#g"/><image x:href="file:///home/me/x.png"/><image href="'
                 + inside(png(1, png_part(b"tEXt", b"GPS"))) + b'"/><a href="https://example.com/"><text>Hi</text></a></svg>')
        want = svg(b'ABCD<style>a{fill:red}</style><g id="g" /><use xlink:href="#g" /><image /><image href="' + inside(png(1))
                   + b'" /><a href="https://example.com/"><text>Hi</text></a>',
                   b'xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 9 9"')
        self.assertEqual(self.clean(dirty, "x.svg"), want)
        self.assertEqual(images.words("x.svg", want).split("\n"), ["ABCD", "a{fill:red}", "g", "#g", "https://example.com/", "Hi"])
        self.assertEqual(images.words("x.png", png()), "")
        for body, why in ((b"<foreignObject/>", "HTML inside"), (b"<g>", "XML can't be read"),
                          (b'<image href="data:image/svg+xml,x"/>', "a file inside"), (b'<image href="%s"/>' % inside(b"x"), "isn't a PNG"),
                          (b"<style>a{background:url(%s)}</style>" % inside(png()), "inside a style")):
            self.bad(svg(body), why, "x.svg")
        self.bad(b'<!DOCTYPE svg [<!ENTITY a "b">]>' + svg(b"&a;"), "defines entities", "x.svg")
        self.bad(b"<svg/>", "isn't an SVG drawing", "x.svg")
        self.bad(svg(b""), "isn't a PNG, JPEG, GIF, WebP or SVG image", "x.png")


    def test_a_file_made_to_be_slow_isnt(self):
        """Anyone can ask for a published image: the work grows with the file's size, never with its square."""
        import images
        part = lambda marker, body: b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body
        start, scan = b"\xff\xd8" + part(0xC0, b"f" * 15), part(0xDA, b"s" * 10) + b"data"
        filling = b"\xff" * 1000000
        began = time.time()
        self.assertEqual(self.clean(start + scan + filling + b"\xd9"), start + scan + b"\xff\xd9")
        self.assertEqual(self.clean(start + scan + filling + b"\0\xff\xd9"), start + scan + filling + b"\0\xff\xd9")
        self.assertEqual(self.clean(start + filling + scan + b"\xff\xd9"), start + scan + b"\xff\xd9")
        self.assertLess(time.time() - began, 5)
        self.bad(start + part(0xFE, b"") * 50001 + scan + b"\xff\xd9", "too many parts")
        self.bad(png(0, *[png_part(b"tEXt")] * 50001), "too many parts")
        self.bad(b"RIFF" + struct.pack("<I", 4 + 8 * 50001) + b"WEBP" + b"VP8L\0\0\0\0" * 50001, "too many parts")
        self.bad(b"GIF89a\1\0\1\0\0\0\0" + b",\0\0\0\0\1\0\1\0\0\2\0" * 50001 + b";", "too many parts")
        self.bad(b" " * (2 * 1024 * 1024 + 1), "over 2 MB", "x.svg")
        ns = b'<svg xmlns="http://www.w3.org/2000/svg">%s</svg>'
        self.bad(ns % (b"<g/>" * 100001), "too many parts", "x.svg")
        self.bad(ns % (b"<g %s/>" % b" ".join(b'a%d=""' % i for i in range(100001))), "too many parts", "x.svg")
        self.bad(ns % (b"<g>" * 1000 + b"</g>" * 1000), "too many parts", "x.svg")
        began = time.time()
        self.assertEqual(images.words("x.svg", self.clean(ns % (b"<text>a<g/>%sb</text>" % (b" " * 1000000)), "x.svg")).split(), list("abab"))
        self.assertLess(time.time() - began, 5)
        self.bad(png() + b" " * (20 * 1024 * 1024), "over 20 MB")

    def test_a_copy_is_made_once_kept_on_disk_and_out_of_memory(self):
        import images
        folder = tempfile.mkdtemp(dir=TMP)
        paths = [os.path.join(folder, n) for n in ("a.png", "b.png", "bad.png")]
        for path, data in zip(paths, (png(1), png(2), b"no image")):
            with open(path, "wb") as f:
                f.write(data)

        def read(cache, path):
            with cache.get(path) as copy:
                self.assertEqual((len(copy), copy.tag), (len(png()), cache.look(path)[0]))
                return copy.read()
        home = os.path.join(folder, "copies")
        os.mkdir(home)
        for name in ("7", "mine.txt"):
            with open(os.path.join(home, name), "w") as f:
                f.write("from the last run, or somebody else's")
        cache = images.Cleaned(home)
        with mock.patch.object(images, "parts", side_effect=images.parts) as parts:
            for _ in range(3):
                self.assertEqual((read(cache, paths[0]), read(cache, paths[1])), (png(1), png(2)))
                with self.assertRaises(images.BadImage):
                    cache.get(paths[2])
                self.assertIn("isn't a PNG", cache.look(paths[2])[1])
            self.assertEqual(parts.call_count, 3)                                       # a refusal is remembered too
            self.assertEqual(sorted(os.listdir(home)), ["1", "2", "mine.txt"])          # and what the last run left is gone
            other, busy, most = images.Cleaned(), [0], []

            def slow(name, data, real=images.parts.side_effect):
                busy[0] += 1
                most.append(busy[0])
                time.sleep(0.05)
                busy[0] -= 1
                return real(name, data)
            parts.side_effect = slow
            with ThreadPoolExecutor(12) as pool:
                got = list(pool.map(lambda p: read(other, p), paths[:2] * 6))
            self.assertEqual((got, parts.call_count, max(most)), ([png(1), png(2)] * 6, 5, 1))      # one at a time, once each
            parts.side_effect = ZeroDivisionError
            broken = images.Cleaned()
            for _ in range(3):
                self.assertEqual(broken.look(paths[0]), ("", "Niwa can't read it"))
            self.assertEqual(parts.call_count, 6)                                       # nor is a mistake made twice
        os.remove(os.path.join(home, "mine.txt"))
        os.remove(os.path.join(home, "1"))
        self.assertEqual(read(cache, paths[0]), png(1))                                 # a copy somebody deleted
        with open(paths[0], "wb") as f:
            f.write(png(3))
        self.assertEqual((read(cache, paths[0]), len(os.listdir(home)), cache.size), (png(3), 2, 2 * len(png())))
        self.assertEqual(cache.look(os.path.join(folder, "gone.png")), ("", "the file can't be read"))
        small = images.Cleaned(room=len(png()) + 10)                                    # room for one of them
        with small.get(paths[0]) as held:
            for path in paths[:2] * 3:
                read(small, path)
                self.assertEqual((len(small.kept), small.size, len(os.listdir(small.folder))), (1, len(png()), 1))
            self.assertEqual(held.read(), png(3))                                       # one being sent isn't cut off

    def test_a_copy_that_cant_be_written_is_tried_again_later(self):
        import images
        folder = tempfile.mkdtemp(dir=TMP)
        path, home = os.path.join(folder, "a.png"), os.path.join(folder, "copies")
        with open(path, "wb") as f:
            f.write(png(1))
        with open(home, "w"):
            pass
        cache = images.Cleaned(home)                                                    # a file, so no folder can be made
        with mock.patch.object(images, "parts", side_effect=images.parts) as parts:
            for _ in range(3):
                self.assertEqual(cache.look(path), ("", "Niwa can't write its copy"))
            self.assertEqual(parts.call_count, 1)
            os.remove(home)
            with mock.patch.object(images.time, "monotonic", return_value=time.monotonic() + 61):
                self.assertTrue(cache.look(path)[0])

    def test_the_memory_a_big_image_takes(self):
        """0.26.0: a small container has some 100 MB to spare. A 20 MB image takes its own size once and little more, and one
        thread does the work: each thread that did would keep memory of its own."""
        import images
        import tracemalloc
        folder = tempfile.mkdtemp(dir=TMP)
        part = lambda marker, body: b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body
        big = 19 << 20
        chunk = lambda kind, body: kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2)
        made = {"a.png": png(1, png_part(b"IDAT", b"x" * big)), "b.png": png(1, *[png_part(b"IDAT")] * 49000),
                "a.jpg": b"\xff\xd8" + part(0xC0, b"f" * 15) + part(0xDA, b"s" * 10) + b"d" * big + b"\xff\xd9",
                "a.gif": b"GIF89a\1\0\1\0\0\0\0" + (b",\0\0\0\0\1\0\1\0\0\2" + (b"\xff" + b"x" * 255) * 1500 + b"\0") * 50 + b";",
                "a.webp": b"RIFF" + struct.pack("<I", big + 14) + b"WEBP" + chunk(b"VP8L", b"x" * (big + 1)),
                "a.svg": b'<svg xmlns="http://www.w3.org/2000/svg">' + b'<g a="" b=""/>' * 33000 + b"</svg>"}
        for name, data in made.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
        del made
        for name in sorted(os.listdir(folder)):
            path, cache = os.path.join(folder, name), images.Cleaned()
            tracemalloc.start()
            try:
                with ThreadPoolExecutor(10) as pool:                                    # ten ask at once
                    tags = set(pool.map(lambda _: cache.look(path)[0], range(10)))
                    copies = list(pool.map(lambda _: cache.get(path), range(10)))
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            for copy in copies:
                copy.file.close()
            self.assertEqual(len(tags - {""}), 1, name)
            self.assertLess(peak, 24 << 20, name)                       # beside the file itself, which is mapped (load())
            self.assertEqual(len([t for t in threading.enumerate() if t.name.startswith("images") and t in cache.worker._threads]), 1)


class ServedImagesTest(unittest.TestCase):
    """0.26.0: every listener serves an image's cleaned copy or nothing; the vault's file stays as it is."""
    PART = staticmethod(lambda marker, body: b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body)
    PHOTO = (b"\xff\xd8" + PART(0xE1, b"Exif\0\0" + ImagesTest.TIFF) + PART(0xFE, b"by me") + PART(0xC0, b"f" * 15)
             + PART(0xDA, b"s" * 10) + b"data\xff\xd9")
    WANT = (b"\xff\xd8" + PART(0xE1, b"Exif\0\0" + ImagesTest.TURN) + PART(0xC0, b"f" * 15) + PART(0xDA, b"s" * 10)
            + b"data\xff\xd9")

    def setUp(self):
        self.server = niwa.ThreadingHTTPServer(("127.0.0.1", 0), niwa.make_public_handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.made = []
        self.file("Notes/photo.jpg", self.PHOTO)
        self.file("Notes/broken.jpg", self.PHOTO[:-9])
        self.file("Notes/private.jpg", self.PHOTO)
        self.made += [write_note("Notes/Photos.md", "---\ntitle: Photos\npublish: true\n---\nOne ![[photo.jpg]] two "
                                 "![[broken.jpg]] three ![x](Notes/broken.jpg) end.\n"),
                      write_note("Notes/Drawer.md", "---\ntitle: Drawer\n---\n![[private.jpg]]\n")]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for path in self.made:
            os.remove(path)
        niwa.garden.revision += "x"

    def file(self, rel, data):
        path = os.path.join(niwa.garden.root, rel)
        with open(path, "wb") as f:
            f.write(data)
        if path not in self.made:
            self.made.append(path)
        return path

    def web(self, path, owner=False):
        """(status, headers, bytes) from the owner's listener or the public garden."""
        import http.client
        port = SERVER.server_address[1] if owner else self.server.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", path, headers={"Host": HOST, "Tailscale-User-Login": "owner@test"} if owner else {})
        r = c.getresponse()
        out = r.status, r.headers, r.read()
        c.close()
        return out

    def everywhere(self, rel):
        """What each listener sends for an image, its own framing taken off; None where it says there is none."""
        import smallweb
        out = {}
        for name, owner in (("owner", True), ("public", False)):
            status, _, body = self.web("/a/" + rel, owner)
            self.assertIn(status, (200, 404))
            out[name] = body if status == 200 else None
        h = object.__new__(smallweb.GeminiHandler)
        h.garden, h.timeline, h.request = niwa.garden, None, mock.Mock()
        h.rfile, h.wfile = io.BytesIO(("gemini://garden.test/a/" + rel + "\r\n").encode()), io.BytesIO()
        h.handle()
        head, _, body = h.wfile.getvalue().partition(b"\r\n")
        self.assertIn(head, (b"20 image/jpeg", b"20 image/svg+xml", b"51 not found"))
        out["gemini"] = body if head.startswith(b"20") else None
        said = SweepFixesTest.gopher("/a/" + rel).encode("latin-1")
        out["gopher"] = None if said.startswith(b"3not found") else said
        return out

    def test_a_photo_leaves_without_its_place_on_every_listener(self):
        self.assertIn(b"GPS HERE", self.PHOTO)
        self.assertEqual(self.everywhere("Notes/photo.jpg"), dict.fromkeys(("owner", "public", "gemini", "gopher"), self.WANT))
        with open(os.path.join(niwa.garden.root, "Notes/photo.jpg"), "rb") as f:
            self.assertEqual(f.read(), self.PHOTO)                                      # the vault's file is never changed

    def test_an_image_that_cant_be_cleaned_is_nowhere_and_the_owner_reads_why(self):
        import smallweb
        self.assertEqual(self.everywhere("Notes/broken.jpg"), dict.fromkeys(("owner", "public", "gemini", "gopher")))
        self.assertTrue(niwa.garden.get("Notes/Photos").published)
        for owner in (False, True):
            page = self.web("/n/Notes/Photos", owner)[2].decode()
            self.assertIn("three", page)
            self.assertIn("/a/Notes/photo.jpg?v=", page)
            self.assertNotIn('src="/a/Notes/broken.jpg', page)
            self.assertEqual(page.count("<b>Image not shown</b>"), 1 if owner else 0)
            self.assertEqual("out of <code>Notes/broken.jpg</code>: it is cut short or damaged." in page, owner)
        text = smallweb.to_gemtext(niwa.garden, niwa.garden.get("Notes/Photos"))
        self.assertIn("=> /a/Notes/photo.jpg image: photo.jpg", text)
        self.assertNotIn("=> /a/Notes/broken.jpg", text)

    def test_an_image_named_only_in_code_or_a_comment_is_not_served(self):
        for name in ("coded", "noted"):
            self.file("Notes/%s.jpg" % name, self.PHOTO)
        self.made.append(write_note("Notes/Names.md", "---\ntitle: Names\npublish: true\n---\nWrite `![[coded.jpg]]`.\n\n"
                                    "    ![x](coded.jpg)\n\n%% ![[noted.jpg]] %%\n"))
        self.assertTrue(published_anyway("Notes/Names").published)
        for name in ("coded", "noted"):
            got = self.everywhere("Notes/%s.jpg" % name)
            self.assertEqual((got["public"], got["gemini"], got["gopher"]), (None, None, None), name)

    def test_the_scan_reads_the_text_of_a_drawing_a_note_shows(self):
        g = niwa.garden
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><metadata>10.0.0.5</metadata>%s</svg>'
        full = self.file("Notes/plan.svg", (svg % "<text>The kiln, mail kiln@example.org</text>").encode())
        self.made.append(write_note("Notes/Plan.md", "---\ntitle: Plan\npublish: true\n---\nThe plan: ![[plan.svg]]\n"))
        self.assertTrue(g.get("Notes/Plan").published)                               # its metadata goes to nobody
        self.assertIn(("warn", "email address (1): kiln@example.org in the image Notes/plan.svg"), g.check(g.get("Notes/Plan")))
        for text in ("<text>At 192.168.1.5</text>", "<text><tspan>192.168.</tspan>\n  <tspan>1.5</tspan></text>"):
            self.file("Notes/plan.svg", (svg % text).encode())
            g.revision += "x"
            n = g.get("Notes/Plan")
            self.assertFalse(n.published, text)
            self.assertEqual(g.held[n.rel], [("LAN or tailnet address", "192.168.1.5 in the image Notes/plan.svg")])
            self.assertIn(("error", "LAN or tailnet address (1): 192.16… in the image Notes/plan.svg"), g.check(n))
            self.assertEqual(self.everywhere("Notes/plan.svg")["public"], None)
        self.assertIn("192.168.1.5 in the image Notes/plan.svg", self.web("/n/Notes/Plan", True)[2].decode())
        first = g.hold_digest(n)
        niwa.state.ack(n.rel, first, "owner@test")                                        # published anyway
        g.revision += "x"
        self.assertTrue(g.get("Notes/Plan").published)
        self.file("Notes/plan.svg", (svg % "<text>At 192.168.1.50</text>").encode())      # another one: a new finding
        g.revision += "x"
        self.assertNotEqual(g.hold_digest(g.get("Notes/Plan")), first)
        self.assertFalse(g.get("Notes/Plan").published)
        with open(full, "wb") as f:                                                       # one nobody gets isn't scanned
            f.write(b"<svg>192.168.1.5")
        g.revision += "x"
        self.assertTrue(g.get("Notes/Plan").published)

    def test_a_file_changed_after_it_was_cached(self):
        address = lambda: re.search(r"/a/Notes/photo\.jpg\?v=\w+", self.web("/n/Notes/Photos")[2].decode()).group(0)
        first = address()
        self.assertEqual(self.web(first)[2], self.WANT)
        self.assertEqual(address(), first)
        self.file("Notes/photo.jpg", self.PHOTO.replace(b"data", b"DATA"))              # the same size, the same commit
        self.assertEqual(self.everywhere("Notes/photo.jpg")["public"], self.WANT.replace(b"data", b"DATA"))
        self.assertNotEqual(address(), first)                                           # so no cache answers with the old one
        self.file("Notes/photo.jpg", self.PHOTO[:-9])
        self.assertEqual(set(self.everywhere("Notes/photo.jpg").values()), {None})
        self.assertNotIn("/a/Notes/photo.jpg", self.web("/n/Notes/Photos")[2].decode())

    def test_an_unpublished_notes_image_is_still_the_owners(self):
        self.assertEqual(self.everywhere("Notes/private.jpg"), {"owner": self.WANT, "public": None, "gemini": None, "gopher": None})
        self.assertEqual(self.web("/a/Notes/private.jpg?v=1")[0], 404)


class BlogPromoteTest(unittest.TestCase):
    """0.25.0: Promote to post (blogpromote.py builds the draft, blogpublish.Publisher.promote writes it): a published
    garden note becomes a new draft on the blog's main, in one commit that only adds files, after a confirmation that
    shows them; Niwa's state remembers the note's draft and the note's page follows it to its post. PublicGardenTest
    checks that the public garden, Gemini and Gopher show none of it."""
    WASHI = ("---\ntitle: Washi paper\nsummary: Which paper lets the \"light\" through.\n"
             "tags: [topic/paper, Washi, kozo-paper, \"Bad Tag!\", paper, washi, area/crafts]\npublish: true\n---\n"
             "# Washi paper\n\nA private intro that never leaves.\n\n## Garden\n\n"
             "Thin [[Kozo]] paper. See [[Choosing washi|my washi post]], [[Notes/Glue and paste|the paste]] and "
             "[[Lantern#Frame|the frame]]. Held: [[Washi glue]].\n\n"
             "![[lantern.png]] ![[lantern.png|300]] ![[frame-photo_02.png|The frame, lit|300]] "
             "![Rice paper](Notes/rice%20paper.png) ![remote](https://example.com/x.png) ![[Kozo]]\n\n"
             "### Weights\n\nKozo, gampi.\n\n## Private\n\nNever this.\n\n## Updates\n\n- 2026-12-01: Added the weights.\n")
    WANT = ("---\ntitle: \"Washi paper\"\ndescription: \"Which paper lets the \\\"light\\\" through.\"\ncategory:\n"
            "tags: washi kozo-paper paper\npublished: false\n---\n\n"
            "Thin Kozo paper. See [[2026-12-16-choosing-washi|Choosing washi]], the paste and the frame. Held: Washi glue.\n\n"
            "![[lantern.png|lantern]] ![[lantern.png|lantern]] ![[frame-photo_02.png|The frame, lit]] "
            "![[rice paper.png|Rice paper]] ![remote](https://example.com/x.png) Kozo\n\n"
            "### Weights\n\nKozo, gampi.\n\n## Updates\n\n- 2026-12-01: Added the weights.\n")

    def setUp(self):
        import blog
        import blogpromote
        import blogpublish
        self.bm, self.bpr, self.bp = blog, blogpromote, blogpublish
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.work, self.url = demo_blog(self.dir)
        self.blog = blog.BlogRepo(self.url, os.path.join(self.dir, "clone.git"))
        assert self.blog.sync(), self.blog.error
        self.pub = blogpublish.Publisher(self.blog, os.path.join(self.dir, "key"), "", ("garden", "garden@niwa"))
        root = niwa.garden.root
        self.made = [write_note("Notes/Washi paper.md", self.WASHI),
                     write_note("Notes/Unplanted.md", "---\ntitle: Unplanted\n---\nNot in the garden.\n")]
        for rel, data in (("Notes/frame-photo_02.png", png(1)), ("Notes/rice paper.png", png(2))):
            with open(os.path.join(root, rel), "wb") as f:
                f.write(data)
            self.made.append(os.path.join(root, rel))
        niwa.garden.revision += "x"
        self.patches = [mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True),
                        mock.patch.object(niwa, "blog_publisher", self.pub),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example"),
                        mock.patch.object(niwa, "BLOG_PUBLIC", "")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for path in self.made:
            os.remove(path)
        niwa.state.db.execute("DELETE FROM promoted")
        niwa.state.db.commit()
        niwa.garden.revision += "x"

    def note(self, slug="Notes/Washi paper"):
        return niwa.garden.get(slug)

    def build(self, slug="Notes/Washi paper"):
        return self.bpr.build(self.note(slug), niwa.garden, self.blog.posts(), niwa.garden.deny)

    def page(self, slug="Notes/Washi paper"):
        return req("/n/" + urllib.parse.quote(slug))[1]

    def press(self, slug="Notes/Washi paper", **extra):
        with mock.patch.object(sys, "stdout", io.StringIO()) as out:
            status, body = req("/blog/promote", dict(slug=slug, **extra))
        return status, body, out.getvalue()

    def confirm(self, slug="Notes/Washi paper"):
        return self.press(slug, confirm="1", digest=self.build(slug).digest)

    def author(self, files, message="author", remove=()):
        """The author's own commit on the blog's main (pulled first, so it goes on top of Niwa's)."""
        git(self.work, "pull", "-q", "--no-rebase", self.url, "main")
        for rel, data in files.items():
            path = os.path.join(self.work, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        for rel in remove:
            git(self.work, "rm", "-q", rel)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", message)
        git(self.work, "push", "-q", self.url, "main")
        assert self.blog.sync(), self.blog.error
        return git(self.work, "rev-parse", "HEAD").strip()

    # -- the draft -------------------------------------------------------------------------------------------------

    def test_the_draft_is_the_published_part_in_the_blogs_format(self):
        d = self.build()
        self.assertEqual((d.path, d.title), ("_drafts/washi-paper.md", "Washi paper"))
        self.assertEqual(d.text, self.WANT)
        root = niwa.garden.root
        self.assertEqual(d.files, [("_drafts/washi-paper.md", self.WANT.encode()),
                                   ("_attachments/frame-photo_02.png", png(1)),
                                   ("_attachments/lantern.png", open(os.path.join(root, "Notes/lantern.png"), "rb").read()),
                                   ("_attachments/rice paper.png", png(2))])
        fm, ok = self.bm.front_matter(d.text)
        self.assertTrue(ok)
        self.assertEqual(fm, {"title": "Washi paper", "description": 'Which paper lets the "light" through.',
                              "category": None, "tags": "washi kozo-paper paper", "published": False})
        post = self.bm.classify(d.path, d.text, False)
        self.assertEqual((post.state, post.slug, post.tags, post.category), ("draft", "washi-paper",
                                                                             ["washi", "kozo-paper", "paper"], ""))
        self.assertEqual(d.found, [])
        for gone in ("private intro", "Never this", "publish:", "summary", "Notes/", "garden", "date:", "slug:", "topic:",
                     "layout:", "[[Kozo", "[[Washi glue", "|300", "%20"):
            self.assertNotIn(gone, d.text, gone)

    def test_a_wikilink_to_a_live_post_names_its_file(self):
        """Machiya's blog contract at 7adb7a9: prepare resolves a post's wikilink by its file name under _posts/, so a
        live post is written [[<file stem>|<title>]], found by its title, its stem or its slug; one with a permalink:
        too. A held post, a draft and anything else become plain text."""
        _, url = small_blog(tempfile.mkdtemp(dir=TMP), {
            "_posts/2025/2025-01-23-Switching-to-Ghostty.md": b"---\ntitle: Switching to Ghostty\n---\nx\n",
            "_posts/2007/2007-05-01-old-notes.html":
                b"---\ntitle: \"Old notes\"\npermalink: /2007/old-notes\n---\n<p>x</p>\n",
            "_posts/2026/2026-12-02-held.md": b"---\ntitle: Held one\npublished: false\n---\nx\n",
            "_posts/2026/2026-12-03-odd.md": b"---\ntitle: \"A | B\"\n---\nx\n",
            "_drafts/A draft.md": b"---\ntitle: A draft\n---\nx\n"})
        small = self.bm.BlogRepo(url, os.path.join(self.dir, "links-clone.git"))
        self.assertTrue(small.sync(), small.error)
        self.made.append(write_note("Notes/Links.md", "---\ntitle: Links\npublish: true\n---\n"
                                    "[[Switching to Ghostty]], [[switching to ghostty|my switch]], "
                                    "[[2025-01-23-Switching-to-Ghostty]], [[Switching-to-Ghostty#Why]], "
                                    "[[Blog/2025-01-23-Switching-to-Ghostty.md]], [[Old notes]], [[2007-05-01-old-notes]], "
                                    "[[Held one]], [[A draft]], [[A | B]], [[Live]].\n"))
        text = self.bpr.build(self.note("Notes/Links"), niwa.garden, small.posts()).text
        ghostty = "[[2025-01-23-Switching-to-Ghostty|Switching to Ghostty]]"
        self.assertEqual(text.split("---\n\n", 1)[1], ", ".join([ghostty] * 5 + [
            "[[2007-05-01-old-notes|Old notes]]"] * 2 + ["Held one", "A draft", "B", "[[2026-11-02-live|Live]]"]) + ".\n")
        self.assertEqual(self.bm.classify("_posts/2007/2007-05-01-old-notes.html", "---\npermalink: /2007/old-notes\n---\n",
                                          True).url, "/2007/old-notes")         # the permalink: its URL, not its link

    def test_a_whole_note_its_title_heading_and_its_slug(self):
        self.made.append(write_note("Notes/Paper glue.md", "---\ntitle: \"Paper & Glue: notes!\"\npublish: true\n"
                                    "tags: topic/x\n---\n\n# Paper & Glue: notes!\n\nWheat paste, [[Nowhere]].\n\n"
                                    "# Second heading\n"))
        d = self.build("Notes/Paper glue")
        self.assertEqual(d.path, "_drafts/%s.md" % self.bm.slugify("Paper & Glue: notes!"))
        self.assertEqual(d.path, "_drafts/paper-glue-notes.md")
        self.assertEqual(d.text, "---\ntitle: \"Paper & Glue: notes!\"\ndescription:\ncategory:\ntags:\npublished: false\n"
                                 "---\n\nWheat paste, Nowhere.\n\n# Second heading\n")
        self.assertEqual(d.files, [(d.path, d.text.encode())])
        self.made.append(write_note("Notes/Other title.md", "---\ntitle: Other title\npublish: true\n---\n# Not it\n\nx\n"))
        self.assertTrue(self.build("Notes/Other title").text.endswith("---\n\n# Not it\n\nx\n"))   # another heading stays

    def test_build_refuses_what_it_cant_promote(self):
        with self.assertRaises(self.bp.Refused) as cm:
            self.build("Notes/Unplanted")
        self.assertEqual((cm.exception.status, cm.exception.message), (409, "only a note in the garden can be promoted"))
        self.made.append(write_note("Notes/Bang.md", "---\ntitle: \"!!!\"\npublish: true\n---\nx\n"))
        with self.assertRaises(self.bp.Refused) as cm:
            self.build("Notes/Bang")
        self.assertIn("no file name", cm.exception.message)
        self.made.append(write_note("Notes/Gone image.md", "---\ntitle: Gone image\npublish: true\n---\n![[nowhere.png]]\n"))
        with self.assertRaises(self.bp.Refused) as cm:
            self.build("Notes/Gone image")
        self.assertEqual(cm.exception.message, "it embeds an image the garden doesn't have: nowhere.png")

    def test_the_draft_and_its_file_names_go_through_the_blogs_scan(self):
        root = niwa.garden.root
        with open(os.path.join(root, "Notes", "kiln.example-tail.ts.net.png"), "wb") as f:
            f.write(png())
        self.made.append(os.path.join(root, "Notes", "kiln.example-tail.ts.net.png"))
        self.made.append(write_note("Notes/Kiln.md", "---\ntitle: Kiln\npublish: true\n---\nIts page: kiln.example-tail.ts.net."
                                    "\n\nMail maker@example.org.\n\n![[kiln.example-tail.ts.net.png|the kiln]]\n"))
        self.assertTrue(self.note("Notes/Kiln").published)            # a tailnet name: the garden only warns
        d = self.build("Notes/Kiln")
        self.assertEqual([(f[0], f[1], f[2], f[3]) for f in d.found], [
            (9, "error", "tailnet-name", "a tailnet name"), (11, "warn", "email", "an email address"),
            (13, "error", "tailnet-name", "a tailnet name"), (0, "error", "tailnet-name", "a tailnet name in a file name")])
        status, body, _ = self.press("Notes/Kiln")
        self.assertEqual(status, 422)
        self.assertIn("<h2>Not Promoted</h2>", body)
        self.assertIn("the check found 3 errors. Nothing was written.", body)
        self.assertIn('<span class="chip chk-err">3 Errors</span>', body)
        self.assertIn('<details open class="findings">', body)
        for line in ("Line 9: a tailnet name", "Line 11: an email address", "<li class=\"chk-err\">a tailnet name in a file name"):
            self.assertIn(line, body)
        self.assertIn("Fix the errors in the note first.", body)
        self.assertIn('<pre class="bdraft">', body)                    # the draft, so the lines mean something
        self.assertNotIn('name="confirm"', body)
        before = remote_refs(self.url)
        status, _, _ = self.press("Notes/Kiln", confirm="1", digest=d.digest)
        self.assertEqual(status, 422)
        self.assertEqual(remote_refs(self.url), before)

    def test_code_is_copied_as_it_is_and_comments_are_not(self):
        rel = "Notes/Coded.md"
        self.made.append(write_note(rel, "---\ntitle: Coded\npublish: true\nsummary: S\n---\nUse `[[Lantern]]` and `![[no.png]]`,%%zq%% as is.\n\n"
                                         "```\n[[ -f x ]] && %%y%%\n```\n\nSee [[Lantern]].\n"))
        self.assertFalse(niwa.garden.get("Notes/Coded").published)
        with self.assertRaises(self.bp.Refused):
            self.build("Notes/Coded")
        published_anyway("Notes/Coded")
        d = self.build("Notes/Coded")
        self.assertEqual([f[1:3] for f in d.found], [("error", "obsidian-comment")])          # and Promote still refuses
        text = d.text
        self.assertIn("Use `[[Lantern]]` and `![[no.png]]`, as is.\n\n```\n[[ -f x ]] && %%y%%\n```\n\nSee Lantern.", text)
        self.assertNotIn("zq", text)

    def test_kramdowns_own_commands_warn(self):
        """0.26.0: the blog's Markdown takes {::comment} and {: .class} for commands; the garden shows them as text."""
        def rules(body):
            path = write_note("Notes/Commands.md", "---\ntitle: Commands\npublish: true\n---\n" + body)
            self.made += [path] if path not in self.made else []
            return [f[:3] for f in self.build("Notes/Commands").found]
        for command in ("{::comment}\ngone\n{:/comment}", "{: .big}", "{:toc}", "{:.big #x}", "{:x: .big}", "{::nomarkdown}", "a {:/} b"):
            found = rules("One.\n\n%s\n" % command)
            self.assertEqual({f[1:] for f in found}, {("warn", "kramdown")}, command)
            self.assertEqual(found[0][0], 11, command)
        for text in ("`{: .big}`", "```\n{::comment}\n```", "{x: 1}", "a {:> b", "`f\"{:d}\"`"):
            self.assertEqual(rules("One.\n\n%s\n" % text), [], text)

    def test_liquid_refuses_and_other_html_warns(self):
        """0.25.1: Jekyll runs Liquid, in code too, where the garden shows it as text; HTML goes along as it is."""
        def note(body, title="Tags"):
            self.made[4:] = [write_note("Notes/Tags.md", "---\ntitle: \"%s\"\npublish: true\n---\n%s" % (title, body))]
            return [f[:4] for f in self.build("Notes/Tags").found]
        liquid = "Liquid ({% or {{), which the blog would run"
        for body in ("A {{ page.title }}.\n", "`{% raw %}`\n", "```\n{%- if x %}\n```\n", "    {{ x }}\n"):
            self.assertIn("error", [f[1] for f in note(body)], body)
            self.assertEqual({f[2:] for f in note(body)}, {("liquid", liquid)}, body)
        self.assertEqual(note("One.\n\n```\n{{ x }}\n```\n"), [(12, "error", "liquid", liquid)])
        self.assertEqual(note("Plain.\n", "On {{ x }}"), [(2, "error", "liquid", liquid)])
        self.assertEqual(note("<!-- {{ x }} -->Plain {x} 100%.\n"), [])                     # not in the draft
        note("A {{ x }}.\n")
        before = remote_refs(self.url)
        status, body, _ = self.press("Notes/Tags", confirm="1", digest=self.build("Notes/Tags").digest)
        self.assertEqual(status, 422)
        self.assertIn(liquid, body)
        self.assertEqual(remote_refs(self.url), before)
        html = "HTML, which the blog keeps as it is"
        self.assertEqual(note("Press <kbd>x</kbd>.\n\n`<kbd>` <https://e.example/>\n"), [(9, "warn", "raw-html", html)])
        self.assertEqual(note("Plain.\n", "The <b> tag"), [(2, "warn", "raw-html", html)])
        self.assertEqual(self.press("Notes/Tags")[0], 200)                                    # a warning promotes
        with mock.patch("visible.without", lambda body, hidden: body + "!"):                  # not as the page shows it
            niwa.garden._visible.clear()
            self.assertIn((0, "error", "raw-html", "HTML that Niwa can't copy the way the note's page shows it"),
                          note("One <!-- x --> two.\n"))
        niwa.garden._visible.clear()

    def image_note(self, *files):
        """A published note that shows these images, (name, bytes) each, in the vault's Notes folder."""
        for name, data in files:
            path = os.path.join(niwa.garden.root, "Notes", name)
            with open(path, "wb") as f:
                f.write(data)
            if path not in self.made:
                self.made.append(path)
        self.made.append(write_note("Notes/Photos.md", "---\ntitle: Photos\npublish: true\n---\n%s\n" % " ".join(
            "![[%s]]" % name for name, _ in files)))
        niwa.garden.revision += "x"

    def test_an_image_goes_to_the_blog_without_its_hidden_data(self):
        """0.26.0: the draft, the confirmation's sizes and the commit have the picture only; the vault's file stays."""
        told = png(3, png_part(b"tEXt", b"Comment\0at 192.168.1.20"), png_part(b"eXIf", b"MM GPS"))
        self.image_note(("told.png", told + b"tail"))
        self.assertEqual(self.build("Notes/Photos").files[1], ("_attachments/told.png", png(3)))
        self.assertIn("told.png</code> %d bytes" % len(png(3)), self.press("Notes/Photos")[1])
        self.assertEqual(self.confirm("Notes/Photos")[0], 200)
        blob = subprocess.run(["git", "--git-dir", self.url[len("file://"):], "cat-file", "blob", "main:_attachments/told.png"],
                              capture_output=True, check=True).stdout
        self.assertEqual(blob, png(3))
        with open(os.path.join(niwa.garden.root, "Notes", "told.png"), "rb") as f:
            self.assertEqual(f.read(), told + b"tail")

    def test_promote_names_a_photo_whose_second_picture_isnt_copied(self):
        part = lambda marker, body: b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body
        photo = b"\xff\xd8" + part(0xDB, b"q" * 65) + part(0xC0, b"f" * 15) + part(0xDA, b"s" * 10) + b"data\xff\xd9"
        gain = b"\xff\xd8" + part(0xE1, b"http://ns.adobe.com/xap/1.0/\0hdrgm:Version") + b"\xff\xd9"
        self.image_note(("hdr & me.jpg", photo + gain), ("two.jpg", photo + b"\0\0" + photo), ("one.jpg", photo + b"a motion clip"))
        for _ in range(2):                                                             # from the kept copy too
            d = self.build("Notes/Photos")
            self.assertEqual([f for f in d.found if f[2] == "dropped-picture"], [
                (0, "warn", "dropped-picture", "hdr & me.jpg also holds an HDR gain map, which isn't copied", ""),
                (0, "warn", "dropped-picture", "two.jpg also holds a second picture, which isn't copied", "")])
        self.assertEqual([data for path, data in d.files[1:]], [photo] * 3)
        status, body, _ = self.press("Notes/Photos")
        self.assertEqual(status, 200)
        self.assertIn("hdr &amp; me.jpg also holds an HDR gain map", body)
        self.assertEqual(self.confirm("Notes/Photos")[0], 200)

    def test_an_image_too_big_two_of_one_name_and_a_title_too_long_refuse(self):
        self.image_note(("A.png", png(1)), ("a.png", png(2)))
        status, body, _ = self.press("Notes/Photos")
        self.assertEqual(status, 409)
        self.assertIn("two of its images have the same name but for its case: A.png and a.png. Nothing was written.", body)
        self.made.pop()
        self.image_note(("A.png", png(1)))
        self.assertEqual(self.press("Notes/Photos")[0], 200)
        with mock.patch.object(self.bpr, "MAX_IMAGES", 60):
            self.assertEqual(self.press("Notes/Photos")[0], 409)
        self.made.append(write_note("Notes/Long.md", "---\ntitle: %s\npublish: true\n---\nx\n" % ("\u753a" * 67)))
        self.assertIn("too long for a file name", self.press("Notes/Long")[1])

    def test_an_image_niwa_cant_clean_refuses_and_an_svgs_text_is_scanned(self):
        before = remote_refs(self.url)
        self.image_note(("cut.png", png()[:-14]))
        status, body, _ = self.press("Notes/Photos")
        self.assertEqual(status, 409)
        self.assertIn("take the hidden data out of cut.png: it is cut short or damaged. Nothing was written.", body)
        self.made.pop()
        self.image_note(("plan.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><!-- 10.0.0.5 --><path d="M10.1.2.3"/>'
                                     b'<text>At 192.168.1.20</text><text>kiln.example-tail.ts.net</text></svg>'))
        self.assertEqual(self.press("Notes/Photos")[0], 409)                            # the garden holds it already
        niwa.state.ack("Notes/Photos.md", niwa.garden.hold_digest(self.note("Notes/Photos")), "owner@test")
        niwa.garden.revision += "x"                                                    # accepted there; not for the blog
        d = self.build("Notes/Photos")
        self.assertEqual([f[:4] for f in d.found], [
            (0, "error", "address", "a LAN or tailnet address in the text of an SVG image"),
            (0, "error", "tailnet-name", "a tailnet name in the text of an SVG image")])
        self.assertEqual(self.press("Notes/Photos", confirm="1", digest=d.digest)[0], 422)
        self.assertEqual(remote_refs(self.url), before)

    # -- the button and the confirmation ---------------------------------------------------------------------------

    def test_the_button_on_a_published_notes_owner_page_with_the_key_only(self):
        form = ('<form class="pubform bpromote" method="post" action="/blog/promote"><input type="hidden" name="slug" '
                'value="Notes/Washi paper"><button type="submit">Promote to post</button></form>')
        body = self.page()
        self.assertIn(form, body)
        self.assertLess(body.index('id="tend"'), body.index(form))
        self.assertNotIn("/blog/promote", self.page("Notes/Unplanted"))     # not in the garden: nothing to copy
        with mock.patch.object(niwa, "blog_publisher", None):
            self.assertNotIn("/blog/promote", self.page())
            self.assertNotIn("Promote to post", self.page())
            before = remote_refs(self.url)
            status, _, _ = self.confirm()
            self.assertEqual(status, 404)                                    # no key: no route
            self.assertEqual(req("/blog/promote", {"slug": "Notes/Washi paper"})[0], 404)
            self.assertEqual(remote_refs(self.url), before)
        with mock.patch.object(niwa, "blog", None), mock.patch.object(niwa.shell, "BLOG", False):
            self.assertNotIn("Promote to post", self.page())

    def test_the_confirmation_shows_the_files_and_the_text_and_writes_nothing(self):
        before = remote_refs(self.url)
        status, body, _ = self.press()
        self.assertEqual(status, 200)
        self.assertIn("<h2>Promote Washi paper to a Post?</h2>", body)
        self.assertIn('<ul class="bfiles"><li><code>_drafts/washi-paper.md</code></li><li><code>_attachments/'
                      'frame-photo_02.png</code> %d bytes</li>' % len(png(1)), body)
        self.assertIn("<li><code>_attachments/rice paper.png</code> %d bytes</li></ul>" % len(png(2)), body)
        self.assertIn("The check found nothing.", body)
        self.assertIn('<pre class="bdraft"><code><span>---</span><span>title: &quot;Washi paper&quot;</span>', body)
        self.assertIn("<span>![[lantern.png|lantern]] ![[lantern.png|lantern]]", body)
        d = self.build()
        self.assertIn('<input type="hidden" name="slug" value="Notes/Washi paper"><input type="hidden" name="digest" '
                      'value="%s"><input type="hidden" name="confirm" value="1"><button type="submit">Promote to post'
                      '</button>' % d.digest, body)
        self.assertIn('<a class="button quiet" href="/n/Notes/Washi%20paper">Back to the Note</a>', body)
        self.assertEqual(remote_refs(self.url), before)
        self.assertIsNone(niwa.state.promoted("Notes/Washi paper"))
        self.assertEqual(req("/blog/promote", {"slug": "Notes/Nowhere"})[0], 404)

    # -- the write ---------------------------------------------------------------------------------------------------

    def test_one_commit_on_main_that_only_adds_the_files(self):
        before = remote_refs(self.url)
        vault = (git(niwa.garden.repo, "status", "--porcelain"), git(niwa.garden.repo, "rev-parse", "HEAD"))
        bare = self.url[len("file://"):]
        d = self.build()
        status, body, log = self.confirm()
        self.assertEqual(status, 200, body)
        sha = remote_refs(self.url)["refs/heads/main"]
        self.assertEqual(git(bare, "rev-parse", sha + "^").strip(), before["refs/heads/main"])
        self.assertEqual({k: v for k, v in remote_refs(self.url).items() if k != "refs/heads/main"},
                         {k: v for k, v in before.items() if k != "refs/heads/main"})      # publish and the rest untouched
        self.assertEqual(git(bare, "log", "-1", "--format=%an <%ae>|%s|%P", sha).strip(),
                         "garden <garden@niwa>|niwa: new draft _drafts/washi-paper.md|%s" % before["refs/heads/main"])
        status_lines = git(bare, "diff-tree", "--no-commit-id", "-r", "--no-renames", "--name-status", sha).splitlines()
        self.assertEqual(status_lines, sorted("A\t" + p for p, _ in d.files))         # added, and only added
        old = dict(l.split("\t", 1)[::-1] for l in git(bare, "ls-tree", "-r", sha + "^").splitlines())
        new = dict(l.split("\t", 1)[::-1] for l in git(bare, "ls-tree", "-r", sha).splitlines())
        self.assertEqual({k: v for k, v in new.items() if k in old}, old)               # every old path, byte for byte
        self.assertEqual(set(new) - set(old), {p for p, _ in d.files})
        for path, data in d.files:
            self.assertEqual(subprocess.run(["git", "--git-dir", bare, "cat-file", "blob", "%s:%s" % (sha, path)],
                                            capture_output=True, check=True).stdout, data)
            self.assertTrue(new[path].startswith("100644 blob "), path)
        self.assertIn("<h2>Promoted to a Draft</h2>", body)
        self.assertIn("Niwa added <code>_drafts/washi-paper.md</code> and 3 images to the blog&rsquo;s <code>main</code>, "
                      "commit <code>%s</code>." % sha[:12], body)
        self.assertEqual(log.strip().splitlines(), ["niwa: blog: added %s as %s on main" % (
            ", ".join(p for p, _ in d.files), sha)])
        self.assertNotIn(self.pub.key_file, log)
        rec = niwa.state.promoted("Notes/Washi paper")                                   # Niwa's own state
        self.assertEqual((rec["draft"], rec["sha"]), ("_drafts/washi-paper.md", sha))
        self.assertRegex(rec["at"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        self.assertEqual(niwa.state.db.execute("SELECT slug FROM promoted").fetchall(), [("Notes/Washi paper",)])
        self.assertEqual((git(niwa.garden.repo, "status", "--porcelain"), git(niwa.garden.repo, "rev-parse", "HEAD")),
                         vault)                                                          # nothing in the vault
        self.assertEqual(self.blog.heads["main"], sha)                                   # fetched back at once
        self.assertIn("Washi paper", BlogTabTest.section(None, req("/blog")[1], "draft"))
        self.assertEqual([x for x in os.listdir(self.dir) if x.startswith("niwa-publish-")], [])
        body = self.page()
        self.assertIn('<p class="pubform bpromoted"><span>Draft in the blog: <a href="/blog#blog-draft">Washi paper</a></span></p>', body)
        self.assertNotIn("/blog/promote", body)                                          # no second button
        status, body, _ = self.confirm()                                                 # pressed again anyway: refused
        self.assertEqual(status, 409)
        self.assertIn("the blog already has _attachments/frame-photo_02.png, _attachments/lantern.png, _attachments/"
                      "rice paper.png, _drafts/washi-paper.md. Nothing was written.", body)
        self.assertEqual(remote_refs(self.url)["refs/heads/main"], sha)

    def test_a_path_on_main_refuses_without_case_and_a_file_in_a_folders_place(self):
        before = remote_refs(self.url)
        for files, taken in (({"_drafts/Washi-Paper.md": b"---\ntitle: Mine\n---\n"}, "_drafts/washi-paper.md"),
                             ({"_attachments/lantern.png": b"x"}, "_attachments/lantern.png"),
                             ({"_attachments": b"a file, not a folder\n"},
                              "_attachments/frame-photo_02.png, _attachments/lantern.png, _attachments/rice paper.png")):
            where = tempfile.mkdtemp(dir=TMP)
            work, url = small_blog(where, files)
            b = self.bm.BlogRepo(url, os.path.join(where, "clone.git"))
            self.assertTrue(b.sync(), b.error)
            pub = self.bp.Publisher(b, os.path.join(where, "key"))
            with mock.patch.object(niwa, "blog", b), mock.patch.object(niwa, "blog_publisher", pub):
                before = remote_refs(url)
                status, body, _ = self.press()
                self.assertEqual(status, 409, files)
                self.assertIn("the blog already has %s. Nothing was written." % taken, body)
                status, body, _ = self.confirm()
                self.assertEqual(status, 409, files)
                self.assertEqual(remote_refs(url), before)

    def test_the_tree_is_checked_after_write_tree_when_the_path_check_misses(self):
        """update-index --add replaces a path the index has, so the first check (taken) isn't the only one: with it
        forced to miss, the new tree is compared with main's and anything but the new files refuses, nothing pushed."""
        for files in ({"_drafts/washi-paper.md": b"---\ntitle: Mine\n---\nThe author's own words.\n"},
                      {"_attachments/lantern.png": open(os.path.join(niwa.garden.root, "Notes/lantern.png"), "rb").read()}):
            where = tempfile.mkdtemp(dir=TMP)
            work, url = small_blog(where, files)          # the second: the very same bytes, so no change shows either
            b = self.bm.BlogRepo(url, os.path.join(where, "clone.git"))
            self.assertTrue(b.sync(), b.error)
            pub = self.bp.Publisher(b, os.path.join(where, "key"))
            with mock.patch.object(niwa, "blog", b), mock.patch.object(niwa, "blog_publisher", pub), \
                    mock.patch.object(b, "taken", return_value=[]):
                before = remote_refs(url)
                digest = self.bpr.build(self.note(), niwa.garden, b.posts()).digest
                status, body, log = self.press(confirm="1", digest=digest)
                self.assertEqual(status, 409, files)
                self.assertIn("commit would have changed a file the blog already has. Nothing was written.", body)
                self.assertIn("refused a commit that wasn't only the new files", log)
                self.assertEqual(remote_refs(url), before)
                self.assertIsNone(niwa.state.promoted("Notes/Washi paper"))
                self.assertEqual([x for x in os.listdir(where) if x.startswith("niwa-publish-")], [])
        where = tempfile.mkdtemp(dir=TMP)
        work, url = small_blog(where, {"_drafts/D.md": b"---\ntitle: D\n---\nx\n"})
        b = self.bm.BlogRepo(url, os.path.join(where, "clone.git"))
        self.assertTrue(b.sync(), b.error)
        pub = self.bp.Publisher(b, os.path.join(where, "key"))
        head = b.heads["main"]
        w = pub.workdir()
        with self.assertRaises(self.bp.Refused):                  # Publish's replace, run as an add: refused too
            pub.commit(w, head, [("_drafts/D.md", "100644", b"---\ntitle: D\npublished: true\n---\nx\n")], "m", add=True)
        sha = pub.commit(w, head, [("_drafts/New.md", "100644", b"new\n")], "m", add=True)   # a new path passes
        self.assertTrue(self.bp.SHA.match(sha))
        shutil.rmtree(w)

    def test_what_changed_since_the_confirmation_refuses(self):
        before = remote_refs(self.url)
        d = self.build()
        status, body, _ = self.press(confirm="1", digest="0" * 64)
        self.assertEqual(status, 409)
        self.assertIn("the note or the blog changed since the page was drawn", body)
        write_note("Notes/Washi paper.md", self.WASHI.replace("Thin", "Very thin"))      # the note, edited since
        status, body, _ = self.press(confirm="1", digest=d.digest)
        self.assertEqual(status, 409)
        self.assertIn("changed since", body)
        self.assertEqual(remote_refs(self.url), before)
        self.assertIsNone(niwa.state.promoted("Notes/Washi paper"))

    def test_a_race_is_rebuilt_on_the_new_main_and_a_path_that_appears_refuses(self):
        real, pushes = self.pub.push, []

        def racing(files):
            def push(w, sha):
                pushes.append(sha)
                if len(pushes) == 1:
                    git(self.work, "pull", "-q", "--no-rebase", self.url, "main")
                    for rel, data in files.items():
                        with open(os.path.join(self.work, rel), "wb") as f:
                            f.write(data)
                    git(self.work, "add", "-A")
                    git(self.work, "commit", "-q", "-m", "author")
                    git(self.work, "push", "-q", self.url, "main")
                return real(w, sha)
            return push
        with mock.patch.object(self.pub, "push", racing({"_drafts/Other.md": b"---\ntitle: Other\n---\n"})):
            status, body, log = self.confirm()
        self.assertEqual((status, len(pushes)), (200, 2), body)
        bare = self.url[len("file://"):]
        sha = remote_refs(self.url)["refs/heads/main"]
        self.assertEqual(git(bare, "rev-parse", sha + "^").strip(), git(self.work, "rev-parse", "HEAD").strip())
        self.assertEqual(git(bare, "diff-tree", "--no-commit-id", "-r", "--name-status", sha).count("A\t"), 4)
        self.assertEqual(log.count("niwa: blog: added"), 1)

        niwa.state.db.execute("DELETE FROM promoted")
        self.setUp_blog_again()
        pushes[:] = []
        with mock.patch.object(self.pub, "push", racing({"_drafts/washi-paper.md": b"---\ntitle: Mine\n---\n"})):
            status, body, _ = self.confirm()
        self.assertEqual(status, 409)
        self.assertIn("the blog already has _drafts/washi-paper.md", body)
        self.assertEqual(remote_refs(self.url)["refs/heads/main"], git(self.work, "rev-parse", "HEAD").strip())
        self.assertIsNone(niwa.state.promoted("Notes/Washi paper"))

    def setUp_blog_again(self):
        for p in self.patches:
            p.stop()
        self.setUp_blog_only()

    def setUp_blog_only(self):
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.work, self.url = demo_blog(self.dir)
        self.blog = self.bm.BlogRepo(self.url, os.path.join(self.dir, "clone.git"))
        assert self.blog.sync(), self.blog.error
        self.pub = self.bp.Publisher(self.blog, os.path.join(self.dir, "key"), "", ("garden", "garden@niwa"))
        self.patches = [mock.patch.object(niwa, "blog", self.blog), mock.patch.object(niwa.shell, "BLOG", True),
                        mock.patch.object(niwa, "blog_publisher", self.pub),
                        mock.patch.object(niwa, "BLOG_PREVIEW", "https://preview.example"),
                        mock.patch.object(niwa, "BLOG_PUBLIC", "")]
        for p in self.patches:
            p.start()

    def test_only_the_owners_same_origin_form_post(self):
        before = remote_refs(self.url)
        data = dict(slug="Notes/Washi paper", confirm="1", digest=self.build().digest)
        self.assertEqual(req("/blog/promote", data, origin=False)[0], 403)
        self.assertEqual(req("/blog/promote", data, user="stranger@test")[0], 403)
        st, _, _ = call("POST", "/blog/promote", {"Tailscale-User-Login": "owner@test", "Origin": "https://evil.example"},
                        urllib.parse.urlencode(data).encode())
        self.assertEqual(st, 403)
        with mock.patch.object(SERVER.RequestHandlerClass, "owner", lambda self: False):
            self.assertEqual(req("/blog/promote", data)[0], 403)
        self.assertEqual(req("/api/blog/promote", json_body=data)[0], 405)       # no API for it
        self.assertEqual(req("/blog/promote")[0], 404)                           # GET: no such page
        self.assertEqual(remote_refs(self.url), before)
        self.assertIsNone(niwa.state.promoted("Notes/Washi paper"))

    # -- following the draft -----------------------------------------------------------------------------------------

    def test_the_note_follows_its_draft_to_its_post(self):
        status, _, _ = self.confirm()
        self.assertEqual(status, 200)
        self.author({"notes.txt": b"x\n"})                                          # an unrelated commit: still a draft
        self.assertIn("Draft in the blog: <a href=\"/blog#blog-draft\">Washi paper</a>", self.page())
        draft = open(os.path.join(self.work, "_drafts", "washi-paper.md"), "rb").read()
        self.author({"_drafts/washi-paper.md": draft.replace(b"published: false", b"published: true")})
        self.assertIn("Draft in the blog: <a href=\"/blog#blog-ready\">Washi paper</a>", self.page())   # ready: its row
        # the blog's prepare step: the draft removed and a held post added, in one commit, with another post
        self.author({"_posts/2026/2026-12-21-washi-paper.md": b"---\ntitle: \"Washi paper\"\npublished: false\n---\n\nx\n",
                     "_posts/2026/2026-12-21-another.md": b"---\ntitle: Another\npublished: false\n---\n\ny\n"},
                    "prepare", remove=("_drafts/washi-paper.md", "_drafts/Night market.md"))
        body = self.page()
        self.assertIn('<p class="pubform bpromoted"><span>Became a blog post: <a href="https://preview.example/blog/2026/'
                      'washi-paper/">Washi paper</a></span></p>', body)
        self.assertNotIn("Draft in the blog", body)
        self.assertNotIn("/blog/promote", body)                                  # no second draft of it
        with mock.patch.object(niwa, "BLOG_PUBLIC", "https://blog.example.com"):
            self.author({"_posts/2026/2026-12-21-washi-paper.md": b"---\ntitle: \"Washi paper\"\n---\n\nx\n"}, "release")
            self.assertIn('Became a blog post: <a href="https://blog.example.com/blog/2026/washi-paper/">Washi paper</a>',
                          self.page())                                           # live: the public blog, as in step 3
        self.author({}, "renamed", remove=("_posts/2026/2026-12-21-washi-paper.md",))
        self.assertIn('Became a blog post: <b>Washi paper</b>', self.page())    # gone since: its title, no link

    def test_a_draft_whose_name_isnt_ascii_is_followed_too(self):
        """0.25.1: git's paths are read with -z, so a Japanese title's file is found as it is."""
        self.made.append(write_note("Notes/Machiya.md", "---\ntitle: \u753a\u5bb6 lantern\npublish: true\n---\nx\n"))
        self.assertEqual(self.confirm("Notes/Machiya")[0], 200)
        self.assertIn("Draft in the blog", self.page("Notes/Machiya"))
        self.author({"_posts/2026/2026-12-21-\u753a\u5bb6-lantern.md":
                     "---\ntitle: \u753a\u5bb6 lantern\npublished: false\n---\n\nx\n".encode()},
                    "prepare", remove=("_drafts/\u753a\u5bb6-lantern.md",))
        self.assertIn("Became a blog post", self.page("Notes/Machiya"))

    def test_a_draft_removed_without_a_post_shows_nothing_and_the_button_again(self):
        self.assertEqual(self.confirm()[0], 200)
        self.author({"_posts/2026/2026-12-21-unrelated.md": b"---\ntitle: Unrelated\n---\n"}, "discard",
                    remove=("_drafts/washi-paper.md",))
        body = self.page()
        for gone in ("Draft in the blog", "Became a blog post"):
            self.assertNotIn(gone, body)                                         # another post, not its slug: not it
        self.assertIn("Promote to post", body)

    def test_following_reads_the_clone_only(self):
        self.assertEqual(self.confirm()[0], 200)
        calls = []
        real = self.blog.git
        with mock.patch.object(self.blog, "git", lambda *a, **k: calls.append(a[0]) or real(*a, **k)), \
                mock.patch.object(self.blog, "sync", side_effect=AssertionError("no fetch on a page")):
            self.assertIn("Draft in the blog", self.page())
            self.assertIn("Draft in the blog", self.page())
        self.assertLessEqual(set(calls), {"ls-tree", "cat-file", "log"})
        self.author({"_posts/2026/2026-12-21-washi-paper.md": b"---\ntitle: Washi paper\npublished: false\n---\n"},
                    "prepare", remove=("_drafts/washi-paper.md",))
        calls.clear()
        with mock.patch.object(self.blog, "git", lambda *a, **k: calls.append(a[0]) or real(*a, **k)):
            self.assertIn("Became a blog post", self.page())
            n = len(calls)
            self.assertIn("Became a blog post", self.page())
        self.assertIn("log", calls)
        self.assertEqual(calls.count("log"), 2)                                  # worked out once per main
        self.assertLessEqual(set(calls), {"ls-tree", "cat-file", "log"})
        self.assertGreaterEqual(n, 1)
        with mock.patch.object(niwa.state, "promoted", return_value={"draft": "_drafts/washi-paper.md", "sha": "f" * 40,
                                                                      "at": "x"}), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(req("/n/Notes/Washi%20paper")[0], 200)              # history it can't read: nothing shown
            self.assertNotIn("Became a blog post", self.page())
