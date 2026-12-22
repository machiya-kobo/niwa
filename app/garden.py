"""The private digital garden: published notes rendered from the vault.

A note is in the garden when its frontmatter has `publish: true`; only the
owner sets that, from the web UI (writer.set_publish). Everything here is
derived from Niwa's own clone of the vault and cached per git revision:

  - rendering: python-markdown (tables, fenced code, Obsidian-style soft line
    breaks) after rewriting [[wikilinks]] (published target -> garden link,
    anything else -> plain text) and ![[embeds]] (images from the vault)
  - growth stage: `growth:` or, by default, from type/status tags
  - last tended: the note's latest commit date
  - backlinks and "nearby" notes (shared topics/area/machines, direct links)
  - check(): what a pre-publish scan would warn about (addresses, keys,
    tokens, links to private (NIWA_PRIVATE_FOLDERS) or unpublished notes, missing summary)
"""
import datetime
import hashlib
import html
import json
import os
import re
import threading
from urllib.parse import quote, unquote, urlsplit

import images
import sections
import visible
from vaultkit import _str
# The shared vault core (vendored from machiya-kobo/machiya vaultkit/; don't edit app/vaultkit/ here). Re-exported for
# gmodern and smallweb, which import these names from garden.
from vaultkit.front import FRONT_RE                                                  # noqa: F401
from vaultkit.notes import (CONFIDENCE, LINK_RE, STAGE_MARK, STAGES, TYPES, Note, e,  # noqa: F401
                            first_paragraph, relative, safe_path, stage_of, type_of)
from vaultkit.regions import outside_code
from vaultkit.vault import CALLOUT_RE, EMBED_RE, IMAGE_EXT, MDIMG_RE, Vault         # noqa: F401

# The landing page's intro while no Garden.md is published, on the web, gemini and gopher: NIWA_INTRO (plain text,
# HTML-escaped when shown), else this.
DEFAULT_INTRO = "Notes, shared as they grow."
INTRO = os.environ.get("NIWA_INTRO", "").strip() or DEFAULT_INTRO



class Comments:
    """The Obsidian comments of a note's body, in the shape of a pattern, for CHECKS. It is only for the body as it is
    written: as_seen() has no code any more, and there every %% would be one."""
    pattern, finditer = "%%", staticmethod(visible.comments)


# Pre-publish scan
COMMENTS = Comments()
CHECKS = [
    ("error", "LAN or tailnet address", re.compile(
        r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|169\.254\.\d{1,3}\.\d{1,3})\b"
        r"|\bfd7a:115c:[0-9a-f:]+", re.I)),
    ("error", "MAC address", re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", re.I)),
    ("error", "key fingerprint or key ID", re.compile(r"\b[0-9A-F]{40}\b|\b[0-9A-F]{16}\b")),
    ("error", "token or private key", re.compile(
        r"tskey-\w|gh[opsur]_\w{10}|github_pat_|glpat-[\w-]{10}|sk-[A-Za-z0-9]{20}|sk-(?:ant|proj|svcacct|admin|or)-[\w-]{10}"
        r"|xox[a-z]-|xapp-\d|-----BEGIN [A-Z ]*PRIVATE KEY|A[KS]IA[0-9A-Z]{16}|\bm(?:ht|hs|hr|ch|cd)_\w{16}"
        r"|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}")),                          # the last two: Machiya's tokens, a JWT
    ("error", "Obsidian comment, text that Obsidian hides", COMMENTS),
    ("warn", "password or secret mentioned", re.compile(r"(?i)\b(password|passwd|secret|api[_ ]?key)\s*[:=]")),
    ("warn", "tailnet name", re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net\b", re.I)),
    ("warn", "address on a local network", re.compile(
        r"\bhttps?://(?!localhost\b)(?:[a-z0-9-]*[a-z][a-z0-9-]*|[a-z0-9.-]+\.(?:local|lan|internal|home\.arpa))(?=[:/\s)\]>\"'`,;]|[.?!](?:\s|\Z)|\Z)",
        re.I)),
    ("warn", "email address", re.compile(r"\b[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b", re.I)),
]
DENY_LABEL = "denied word (NIWA_SCAN_DENY)"
IN_IMAGE = " in the image "          # between a finding and its file, for one in the text of an SVG
SECTION_LABEL = "Garden section"     # not a scan rule: where the section is isn't certain, and no "publish anyway"
# Each check's rule name and message for findings that must never repeat the matched value (`niwa check`, the Blog tab):
# label -> (rule, message). The rule names are a contract: the blog's tools read them.
RULES = {
    "LAN or tailnet address": ("address", "a LAN or tailnet address"),
    "MAC address": ("mac-address", "a MAC address"),
    "key fingerprint or key ID": ("key-id", "a key fingerprint or key ID"),
    "token or private key": ("token", "a token or private key"),
    "Obsidian comment, text that Obsidian hides": ("obsidian-comment", "an Obsidian comment (%%): Obsidian hides this text"),
    "password or secret mentioned": ("secret", "a password or secret mentioned"),
    "tailnet name": ("tailnet-name", "a tailnet name"),
    "address on a local network": ("local-name", "a web address on a local network"),
    "email address": ("email", "an email address"),
    DENY_LABEL: ("denied-word", "a word on the NIWA_SCAN_DENY list"),
}


# What stands inside a word without being seen in it: emphasis and code marks, a backslash, an HTML tag or comment, and
# characters of no width. An underscore only where it can be a mark, not in the middle of a name.
UNSEEN = re.compile(r"[*`\\~\u00ad\u200b-\u200f\u2060-\u2064\ufeff]|</?[a-z][^<>\n]*>|<!--[^\n]*?-->|(?<![^\W_])_+|_+(?![^\W_])", re.I)
MARKS = re.compile(r"[*`\\~<_\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")      # a line with none of these has nothing unseen
ENTITY = re.compile(r"&(?:#\d{1,7}|#x[0-9a-f]{1,6}|[a-z][a-z0-9]{1,31});", re.I)


def as_seen(text):
    """The lines of the text that read otherwise to a reader, as they read (192.168.**1**.5 and 192.168&#46;1.5 are
    192.168.1.5); every other line empty, so the line numbers hold. The scan reads it beside the text itself."""
    out = []
    for line in text.split("\n"):
        seen = ENTITY.sub(lambda m: re.sub(r"\s", " ", html.unescape(m.group(0))), line) if "&" in line else line
        seen = UNSEEN.sub("", seen) if MARKS.search(seen) else seen
        out.append(seen if seen != line else "")
    return "\n".join(out)


def scan_lines(text, deny=None, markdown=True):
    """The pre-publish scan over all of `text` (frontmatter included), as it is and as_seen(), by position: [(line,
    severity, rule, message)], sorted, one per rule and line. severity is CHECKS' ("error" or "warn"); nothing here
    holds the matched text. markdown: False for a text that isn't a note's (HTML, a file name), where %% is no comment."""
    found, bodies = set(), (text, as_seen(text))
    front = FRONT_RE.match(text) if markdown and "%%" in text else None
    above = front.group(0) if front else ""
    for severity, label, rx in list(CHECKS) + ([("error", DENY_LABEL, deny)] if deny else []):
        rule, message = RULES[label]
        if rx is COMMENTS:
            found |= {(above.count("\n") + m.string.count("\n", 0, m.start()) + 1, severity, rule, message)
                      for m in (rx.finditer(text[len(above):]) if markdown else ())}
            continue
        for body in bodies:
            for m in rx.finditer(body):
                found.add((body.count("\n", 0, m.start()) + 1, severity, rule, message))
    return sorted(found)

# A long note is a warning, not an error: NIWA_LONG_WORDS (default 800, 0 turns it off).
try:
    LONG_WORDS = int(os.environ.get("NIWA_LONG_WORDS", "").strip() or 800)
except ValueError:
    LONG_WORDS = 800

# A note can publish just a part of itself: the section under a heading called Garden (and its sub-sections), plus a
# section called Updates when there is one. The rest never reaches the garden, its scan, links, search or feeds. A note
# with no Garden heading publishes whole; one that looks as if it has one, but not for certain, is held (sections.py).
UPDATES_HEAD = re.compile(r"^(#{1,6})\s+updates\s*$", re.I | re.M)
UPDATE_LINE = re.compile(r"^\s*[-*]\s+(\d{4}-\d{2}-\d{2})\s*(?:[:\u2014\u2013-]\s*)?(.+?)\s*$", re.M)


def excerpt(text):
    """The part of a note the garden publishes (sections.cut); None when it has no Garden heading, so it publishes
    whole, or when where its section is isn't certain, so it is held."""
    return sections.cut(text)[0]


def count_words(text):
    return len(FRONT_RE.sub("", text, count=1).split())


def deny_re(words):
    """NIWA_SCAN_DENY: words or names (hostnames, people, places) that must never be published, matched whole and
    ignoring case; None when there are none."""
    words = sorted({w.strip() for w in words if w and w.strip()}, key=len, reverse=True)
    if not words:
        return None
    return re.compile(r"(?<![\w.-])(?:%s)(?![\w-])" % "|".join(re.escape(w) for w in words), re.I)


IMG_RE = re.compile(r"<img\b[^>]*>")            # in vaultkit's clean HTML, where a value never has a bare > or "
SRC_RE = re.compile(r'(?<=\ssrc=")[^"]*')


class Garden(Vault):
    """The garden's view of the vault: vaultkit.Vault (index, wikilinks, rendering) over Niwa's own clone,
    re-indexed when `revision` (the synced commit, set by niwa.py) changes. `store` is Niwa's state (garden events,
    link records); `konbini` the optional board client."""

    def __init__(self, repo, subdir, state, git=None, private=()):
        super().__init__(repo, subdir, git=git)
        self.store = state
        self.deny = None     # deny_re(NIWA_SCAN_DENY), set by niwa.py
        self.queue_folders = ()      # NIWA_QUEUE_FOLDERS, set by niwa.py: the only folders the Queue lists (and suggestions)
        self.full_words = {}         # rel -> words in the whole note, for a note that publishes an excerpt
        self.unclear = {}            # rel -> why where a note's Garden section is isn't certain (sections.cut): held
        self.held = {}       # rel -> the error findings that hold a `publish: true` note back (see _apply_private)
        self._errors = {}    # rel -> (hash of text and deny list, [(label, hit)], digest): the scan's errors, once per text
        self._hits = {}      # rel -> (the same hash, scan_hits): the full scan, once per text (the Queue scans every note)
        self._visible = {}   # rel -> (text, visible.Visible): what the page shows of the body, once per text
        self._index_lock = threading.RLock()     # one re-index at a time: requests that arrive during it wait for it
        self._applied = None     # the revision whose index and holds are both done
        self.private = private    # folder prefixes ("Private/") whose notes are never queued or published (see the setter)
        self.links = None    # set by niwa.py (links.Links)
        self.nogon = None
        self.konbini = None
        self._public_assets, self._public_assets_key = set(), None
        self.images = images.Cleaned()       # set by niwa.py with its folder: the only copies of the vault's images any listener serves

    def shown_images(self, note):
        """The vault images a note's page shows (an ![[embed]] or a Markdown image, resolved the way rendering resolves
        them): their paths, sorted."""
        text, shown = self.visible(note).markdown, set()
        for m in outside_code(EMBED_RE, text):          # in code it is text, and shows no image
            if m.group(1).strip().lower().endswith(IMAGE_EXT):
                shown.add(self.assets.get(os.path.basename(m.group(1).strip())))
        for m in outside_code(MDIMG_RE, text):
            if not re.match(r"https?://", m.group(2)):
                shown.add(self.assets.get(os.path.basename(m.group(2).replace("%20", " "))))
        return sorted(shown - {None})

    def picture(self, rel):
        """images.Cleaned.look() for a vault image: (tag, "") or ("", why Niwa doesn't show it)."""
        full = self.asset_path(rel)
        return self.images.look(full) if full else ("", "the file can't be read")

    def lost_images(self, note):
        """[(file, why)] for the images a note names and nobody gets, for the owner's page."""
        return [(rel, why) for rel in self.shown_images(note) for _, why in [self.picture(rel)] if why]

    def render(self, note, base, retro=False, mode="garden", prefix="", remote_images="load"):
        """vaultkit's, with the tag of its cleaned copy in each vault image's address, and without an image that has none."""
        own = "%s%s/a/" % (base, prefix)

        def image(m):
            src = SRC_RE.search(m.group(0))
            path = unquote(urlsplit(html.unescape(src.group(0))).path) if src else ""
            if not path.startswith(own):
                return m.group(0)
            rel = path[len(own):]
            tag, _ = self.picture(rel)
            return SRC_RE.sub(lambda _: "%s%s?v=%s" % (own, quote(rel), tag), m.group(0), count=1) if tag else ""
        return IMG_RE.sub(image, super().render(note, base, retro, mode, prefix, remote_images))

    def public_asset_path(self, rel):
        """asset_path() for the public garden, gemini and gopher: only an image a published note shows, never one that
        only private or unpublished notes use. What they send is its cleaned copy (self.images), never this file."""
        self.index()
        key = (self.key(), tuple(sorted(self.held)))      # an acknowledgement changes what is published, not the key
        if self._public_assets_key != key:
            shown = set()
            for n in self.notes.values():
                if n.published:
                    shown.update(self.shown_images(n))
            self._public_assets, self._public_assets_key = shown, key
        return self.asset_path(rel) if rel in self._public_assets else None

    @property
    def private(self):
        return self._private

    @private.setter
    def private(self, folders):
        self._private = tuple(folders)
        self._apply_private()

    def _apply_private(self):
        """`publish: true` in a private folder (NIWA_PRIVATE_FOLDERS) counts for nothing: such a note is never published
        on the web, gemini, gopher or the feed, whatever its frontmatter says (so one edit can't leak it).
        A `publish: true` note whose scan finds errors (addresses, keys, tokens, NIWA_SCAN_DENY words) is held back
        too, everywhere, until the owner acknowledges exactly those findings on its page ("Publish anyway"; the
        digest is kept in Niwa's own SQLite, never in the vault). A new finding, or a `publish: true` written outside
        Niwa, holds it again. So is a note whose Garden section can't be told for certain (unclear), until the note
        itself is fixed: published whole, it could show what the author keeps outside the section."""
        acks = self.store.acks() if self.store is not None and hasattr(self.store, "acks") else {}
        held = {}
        for n in getattr(self, "notes", {}).values():
            n.published = n.fm.get("publish") is True and not self.is_private(n.rel)
            if n.published and n.rel in self.unclear:
                n.published = False
                held[n.rel] = [(SECTION_LABEL, self.unclear[n.rel])] + self.errors(n)
            elif n.published:
                found = self.errors(n)
                if found and self.hold_digest(n) not in acks.get(n.rel, ()):
                    n.published = False
                    held[n.rel] = found
            if n.published and not _str(n.fm.get("summary")):
                body, seen = FRONT_RE.sub("", n.text, count=1), self.visible(n).plain
                if seen != body:                  # else Note.description makes the same one from the text
                    n._description = first_paragraph("\n" + seen)
            if n.published:
                self._shown_links(n)
        self.held = held

    def _shown_links(self, note):
        """Leaves a note only the wikilinks its page shows: vaultkit's index counts one in a comment too, and Linked From
        and Nearby would then show readers a link they can't find."""
        if "[[" not in note.text or not self.visible(note).hidden:
            return
        shown = {self.resolve(m.group(1)) for m in LINK_RE.finditer(self.linked_text(note))}
        for rel in note.links - shown:
            self.backlinks.get(rel, set()).discard(note.rel)
        note.links = note.links & shown

    def visible(self, note):
        """What the note's page shows of its body (visible.read), for every channel made from the Markdown: Gemini,
        Gopher, search, updates, descriptions, a promoted draft. The scan reads the whole text: a secret in a comment
        still holds the note."""
        cached = self._visible.get(note.rel)
        if cached is None or cached[0] != note.text:
            cached = self._visible[note.rel] = (note.text, visible.read(FRONT_RE.sub("", note.text, count=1)))
        return cached[1]

    def linked_text(self, note):
        """Where the link check looks for a note's links: its frontmatter, and what the page shows of its body."""
        m = FRONT_RE.match(note.text)
        return (m.group(0) if m else "") + self.visible(note).markdown

    def refresh_holds(self):
        """After an acknowledgement: work the holds out again now (the notes haven't changed)."""
        self.index()
        self._apply_private()

    def drawings(self, note):
        """The SVG images a note shows, as they are served: [(file, their tag, their path)]. One Niwa can't clean is
        served to nobody, so there is nothing to scan."""
        out = []
        for rel in self.shown_images(note) if ".svg" in note.text.lower() else ():
            try:
                full = safe_path(self.root, rel)       # not asset_path(): it indexes, and the index asks for the holds
            except ValueError:
                continue
            tag = self.images.look(full)[0] if rel.lower().endswith(".svg") else ""
            out += [(rel, tag, full)] if tag else []
        return out

    def scan_key(self, note):
        read = [self.deny.pattern if self.deny else "", note.text] + [d[:2] for d in self.drawings(note)]
        return hashlib.sha256(json.dumps(read).encode("utf-8")).digest()

    def scanned(self, note):
        """What the scan reads of a note, as [(text, whether it only repeats the body)]: its body, then what the garden
        publishes of its front matter, as YAML gives it: the title, each tag, and the summary or the description that
        stands in for it (the first paragraph without its markup, so it can join what the body splits); then each of
        them as_seen(). The text of its drawings is image_matches()'s."""
        summary = _str(note.fm.get("summary"))
        read = [(FRONT_RE.sub("", note.text, count=1), False), (note.title, False)] + [(t, False) for t in note.tags] + [
            (summary, False) if summary else (first_paragraph(note.text, limit=len(note.text)), True)]
        return read + [(seen, True) for text, _ in read for seen in [as_seen(text)] if seen.strip()]

    def matches(self, note, checks):
        """[(label, text, match)] of the checks [(label, pattern)] over what a note publishes; a description made from
        the body adds only what the body doesn't show already."""
        out, seen = [], set()
        for k, (text, repeats) in enumerate(self.scanned(note)):
            for label, rx in checks:
                if k and rx is COMMENTS:
                    continue
                out += [(label, text, m) for m in rx.finditer(text) if not (repeats and (label, m.group(0)) in seen)]
            seen = {(label, m.group(0)) for label, _, m in out}
        return out

    def image_matches(self, note, checks):
        """[(label, text, match, file)] of the checks over the text of the SVG images a note shows."""
        out = []
        for rel, _, full in self.drawings(note):
            try:
                with self.images.get(full) as copy:
                    text = images.words(rel, copy.read())
            except (images.BadImage, OSError):
                continue
            out += [(label, text, m, rel) for label, rx in checks if rx is not COMMENTS for m in rx.finditer(text)]
        return out

    def errors(self, note):
        """The scan's error findings in what a note publishes (scanned()), in full: [(label, hit)], sorted. Cached per
        text."""
        body_key = self.scan_key(note)
        cached = self._errors.get(note.rel)
        if cached and cached[0] == body_key:
            return cached[1]
        checks = [(label, rx) for severity, label, rx in CHECKS if severity == "error"]
        if self.deny:
            checks.append((DENY_LABEL, self.deny))
        matches, drawn = self.matches(note, checks), self.image_matches(note, checks)
        found = sorted({(label, m.group(0)) for label, _, m in matches}) + \
            sorted({(label, m.group(0) + IN_IMAGE + rel) for label, _, m, rel in drawn})
        self._errors[note.rel] = (body_key, found, digest(matches + [t[:3] for t in drawn]))
        return found

    def hold_digest(self, note):
        """The digest "Publish anyway" acknowledges: of the note's error findings now (digest()); "" when it has none."""
        return self._errors[note.rel][2] if self.errors(note) else ""

    def index(self):
        """Index the vault for the current revision, once: the first caller after a pull does the work (the sync thread,
        niwa.py's on_pull) and the others wait for it. `_applied` is set only after the holds are worked out, so nobody
        sees the new notes before they know what is published."""
        if self.key() == self._applied:
            return
        with self._index_lock:
            key = self.key()
            if key != self._applied:
                super().index()
                self._apply_private()
                self._applied = key

    def source(self):
        """The vault's notes, a note with a Garden section cut down to its excerpt: everything downstream (the render,
        the scan, links, search, the feeds, the word count) then sees only what the garden publishes."""
        self.full_words, self.unclear = {}, {}
        for rel, fm, text in super().source():
            part, why = sections.cut(text)
            if why:
                self.unclear[rel] = why
            if part is not None:
                self.full_words[rel] = count_words(text)
                text = part
            yield rel, fm, text

    def word_count(self, note):
        """Words in the part of the note the garden shows."""
        return count_words(note.text)

    def updates(self, note):
        """The note's short dated updates, newest first: [(date, text)]. They are the "- 2026-10-07: text" bullets under
        a heading called Updates, up to the next heading of the same level or above."""
        if not UPDATES_HEAD.search(note.text):
            return []
        text = self.visible(note).plain
        m = UPDATES_HEAD.search(text)
        if not m:
            return []
        rest = text[m.end():]
        end = re.search(r"^#{1,%d}\s" % len(m.group(1)), rest, re.M)
        out = []
        for d, text in UPDATE_LINE.findall(rest[:end.start()] if end else rest):
            try:
                out.append((datetime.date.fromisoformat(d), text))
            except ValueError:
                pass
        return sorted(out, key=lambda t: t[0], reverse=True)

    def is_private(self, rel):
        return rel.startswith(self._private)

    def still_public(self):
        """{rel: (when, why)}: notes the owner unpublished that are public all the same (writer.settle)."""
        rows = self.store.unpublishing() if hasattr(self.store, "unpublishing") else {}
        return {rel: (r["at"], r["why"]) for rel, r in rows.items()
                if r["why"] and rel in self.notes and self.notes[rel].published}

    def published(self):
        """Published notes, without the landing intro (Garden.md), which is rendered above them."""
        self.index()
        return [n for n in self.notes.values() if n.published and n.rel != "Garden.md"]

    # -- relations -----------------------------------------------------

    def linked_from(self, note):
        return sorted((self.notes[r] for r in self.backlinks.get(note.rel, ()) if self.notes[r].published),
                      key=lambda n: n.title.lower())

    def nearby(self, note, limit=6):
        def facets(n):
            return ({t for t in n.tags if t.startswith(("topic/", "machine/"))},
                    {t for t in n.tags if t.startswith("area/") and t != "area/projects"})
        mine, my_area = facets(note)
        scored = []
        for other in self.published():
            if other.rel == note.rel:
                continue
            theirs, their_area = facets(other)
            score = 2 * len(mine & theirs) + len(my_area & their_area)
            if other.rel in note.links or note.rel in other.links:
                score += 3
            if score:
                scored.append((score, other.title.lower(), other))
        return [n for _, _, n in sorted(scored, key=lambda t: (-t[0], t[1]))[:limit]]

    def tags(self):
        counts = {}
        for n in self.published():
            for t in n.tags:
                if t.startswith(("topic/", "area/")) and t != "area/projects":
                    counts[t] = counts.get(t, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

    # -- pre-publish scan ----------------------------------------------

    def scan_hits(self, note):
        """What the pattern scan found in what a note publishes (scanned(), and the text of its SVG images, each with its
        file's name), in full: [(severity, label, [text, ...])].
        The owner's page shows each one, and highlights those in the body."""
        key = self.scan_key(note)
        cached = self._hits.get(note.rel)
        if cached and cached[0] == key:
            return cached[1]
        checks = list(CHECKS) + ([("error", DENY_LABEL, self.deny)] if self.deny else [])
        pairs = [(label, rx) for _, label, rx in checks]
        matches, drawn, out = self.matches(note, pairs), self.image_matches(note, pairs), []
        for severity, label, _ in checks:
            hits = sorted({m.group(0) for found, _, m in matches if found == label}) + \
                sorted({m.group(0) + IN_IMAGE + rel for found, _, m, rel in drawn if found == label})
            if hits:
                out.append((severity, label, hits))
        self._hits[note.rel] = (key, out)
        return out

    def check(self, note):
        self.index()
        found = []
        for severity, label, hits in self.scan_hits(note):
            shown = ", ".join(h if severity == "warn" else re.sub(r"\A(.{6}).*?(?=%s|\Z)" % IN_IMAGE, r"\1…", h, flags=re.S)
                              for h in hits[:4])
            found.append((severity, "%s (%d): %s" % (label, len(hits), shown)))
        words = self.word_count(note)
        if LONG_WORDS and words > LONG_WORDS:
            whole = self.full_words.get(note.rel)
            found.append(("warn", "long: %s words, over %s. A focused post is shorter: shorten it, or publish an excerpt "
                                  "(put it under a Garden heading)" % (format(words, ","), format(LONG_WORDS, ","))
                          + ((" (the whole note is %s)" % format(whole, ",")) if whole else "")))
        private = sorted({self.notes[r].title for r in note.links if self.is_private(r)})
        if private:
            found.append(("warn", "links to private notes: " + ", ".join(private)))
        unpublished = sorted({self.notes[r].title for r in note.links
                              if not self.notes[r].published and not self.is_private(r)})
        if unpublished:
            found.append(("info", "%d link(s) to unpublished notes show as plain text: %s"
                          % (len(unpublished), ", ".join(unpublished[:6]))))
        if not _str(note.fm.get("summary")):
            found.append(("info", "no summary: the garden lists it without a description"))
        if self.links:
            dead = self.links.dead_for_note(note.rel)
            if dead:
                found.append(("warn", "%d dead link(s)%s: %s" % (
                    len(dead), "" if all(r.get("archive_url") for r in dead) else " without an archived copy",
                    ", ".join(r["url"][:60] for r in dead[:3]))))
        if note.rel in self.unclear:
            found.insert(0, ("error", "%s: %s" % (SECTION_LABEL, self.unclear[note.rel])))
        if self.is_private(note.rel):
            found.insert(0, ("error", "%s/ notes are private and shouldn't be published" % note.rel.split("/")[0]))
        return found

    # -- landing page -------------------------------------------------------

    def maps(self):
        """Published topic maps (MOCs) with the number of published notes they link to."""
        out = []
        for n in self.published():
            if n.ntype == "map":
                count = sum(1 for r in n.links if r in self.notes and self.notes[r].published)
                out.append((n, count))
        return sorted(out, key=lambda t: (-t[1], t[0].title.lower()))

    def random_note(self):
        import random
        notes = self.published()
        return random.choice(notes) if notes else None

    def stats(self):
        notes = self.published()
        return {"total": len(notes), **{k: sum(1 for n in notes if n.stage == k) for k, _, _ in STAGES},
                "types": {k: sum(1 for n in notes if n.ntype == k) for k, _ in TYPES}}

    def intro(self, base):
        """The landing intro: the body of a published Garden.md, else None."""
        self.index()
        n = self.notes.get("Garden.md")
        if n and n.published:
            return self.render(n, base, remote_images="click")
        return None

    # -- queue ---------------------------------------------------------------

    def suggestions(self, days=60):
        """rel -> {"who", "reason", "date"} for open suggestions: the latest
        suggest event per note not followed by unsuggest or publish."""
        self.index()
        since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
        state = {}
        events = [ev for t in ("suggest", "unsuggest", "publish")
                  for ev in reversed(self.store.events(since=since, limit=5000, etype=t))]     # oldest first, so a tie keeps the later write
        for ev in sorted(events, key=lambda ev: ev.get("ts", "")):
            rel = ev.get("path") or ""
            if ev.get("type") == "suggest":
                who = ev.get("agent") if ev.get("agent") not in (None, "web", "api") else (ev.get("actor") or "")
                state[rel] = {"who": who, "reason": ev.get("body") or "", "date": ev.get("ts", "")[:10]}
            else:
                state.pop(rel, None)
        return {rel: s for rel, s in state.items() if rel in self.notes and not self.notes[rel].published}

    def well_linked(self, minimum=3, limit=8):
        """The most linked-to unpublished notes: rel -> backlink count (top `limit`)."""
        self.index()
        out = {}
        for rel, srcs in self.backlinks.items():
            n = self.notes.get(rel)
            if n and not n.published and not self.is_private(rel) and len(srcs) >= minimum:
                out[rel] = len(srcs)
        return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0]))[:limit])

    def check_summary(self, note):
        """(errors, warnings) from the pre-publish scan."""
        found = self.check(note)
        return sum(1 for s, _ in found if s == "error"), sum(1 for s, _ in found if s == "warn")

    def preview(self, note):
        return {"title": note.title, "description": note.description, "stage": note.stage,
                "stage_name": dict((k, n) for k, n, _ in STAGES).get(note.stage, note.stage),
                "confidence": note.confidence, "planted": note.planted, "tended": self.tended.get(note.rel, ""),
                "type": note.ntype}


def around(text, m):
    """The whole lines a scan match sits on; for a private key, the whole block, to the line of its END (to the end of
    the text when there is none). A pattern stops at a token's first characters or a key's first line, so the match
    alone doesn't say which secret it was."""
    start, end = text.rfind("\n", 0, m.start()) + 1, m.end()
    if m.group(0).startswith("-----BEGIN"):
        end = text.find("-----END", end)
    stop = text.find("\n", end) if end >= 0 else -1
    return text[start:stop] if stop >= 0 else text[start:]


def digest(matches):
    """A digest of a note's error findings ([(label, text, match)]), for its acknowledgement: how many there are, and
    the whole lines each is on (around()), so another secret in the place of one the owner accepted is a new finding.
    Moving the lines about isn't. "2": an acknowledgement from before 0.25.1 covered only what matched, and lapsed."""
    lines = sorted([label, around(text, m)] for label, text, m in matches)
    return hashlib.sha256(json.dumps(["2", len(lines), lines]).encode("utf-8")).hexdigest()


def today_iso():
    return datetime.date.today().isoformat()
