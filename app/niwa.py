"""Niwa (庭): the private digital garden grown from the vault, on the web, gemini and gopher.
Part of Machiya (machiya-kobo/machiya).

Standalone: Niwa keeps its own read-write clone of the vault (ssh deploy key), commits only the garden's fields
and events as `garden` (vaultkit.GitSync: batched, rebased, pushed), and keeps its link-rot table in NIWA_DB.
Optional: Konbini (column badges, "in bloom", the board half of the stream), Kura (owner links to every note),
Nogon (private link copies, the stream's reading line).

Listeners: web (NIWA_PORT; owner gate on Tailscale-User-Login, or Machiya's identity file and its grants), gemini 1965,
gopher 7070, and with NIWA_PUBLIC_PORT the public garden (PublicHandler: published notes for anyone, read-only).
/api/status is open (monitoring).
"""
import gzip
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

# `niwa.py check FILE...` (app/check.py): the scan and link check for a blog's prepare step. It runs before anything
# below reads a setting, clones or listens, so it needs no running Niwa and no vault.
if __name__ == "__main__" and sys.argv[1:2] == ["check"]:
    import check
    sys.exit(check.main(sys.argv[2:]))

# Native installs (BSD, no container): settings may come from an env file (--env-file PATH or
# NIWA_ENV_FILE; the real environment wins). Loaded before anything reads a setting (vaultkit.shell does on import).
from vaultkit import envfile
ENV_FILE = envfile.load_for("niwa")

import blog as blog_mod  # noqa: E402
import blogcards  # noqa: E402
import blogpromote  # noqa: E402
import blogpublish  # noqa: E402
import blogrefs  # noqa: E402
import feed  # noqa: E402
import gmodern  # noqa: E402
import images  # noqa: E402
import links as linkrot  # noqa: E402
import shell  # noqa: E402
import smallweb  # noqa: E402
import stream  # noqa: E402
from capped import Capped  # noqa: E402
import garden as garden_mod  # noqa: E402
from garden import Garden  # noqa: E402
from nogon import Nogon  # noqa: E402
from konbini import Konbini  # noqa: E402
from state import EVENTS_DIR, State  # noqa: E402
from vaultkit import GitSync  # noqa: E402
from vaultkit import borrow as vk_borrow  # noqa: E402
from vaultkit import nogonauth  # noqa: E402
from vaultkit import names  # noqa: E402
from vaultkit import websafe  # noqa: E402
from vaultkit import changelog  # noqa: E402
from vaultkit import verify as vk_verify  # noqa: E402
from vaultkit import EditError  # noqa: E402
from vaultkit import identity  # noqa: E402
from vaultkit import read_secret  # noqa: E402
from vaultkit import signin  # noqa: E402
from vaultkit.notes import for_log  # noqa: E402
from writer import Writer, WriteError  # noqa: E402

VERSION = "0.26.4"
PORT = int(os.environ.get("NIWA_PORT", "8080"))
USERS = set(filter(None, (u.strip() for u in os.environ.get("NIWA_USERS", "").split(","))))


def auth_mode(value, identity_file=""):
    """NIWA_AUTH: "tailscale" (the default: Tailscale-User-Login must be in NIWA_USERS, or in the identity file),
    "open" (no identity check, for localhost or a trusted LAN), "nogon" (Nogon's users as the sign-in, with the
    Tailscale identity as the fallback: vaultkit.nogonauth, never with an identity file), or with an identity file
    "header" (a trusted proxy's login header, NIWA_AUTH_HEADER). Anything else refuses to start rather than guess,
    and so does the old name "hister" (0.20.0: use nogon)."""
    try:
        value = names.auth_mode(value, "NIWA_AUTH") or "tailscale"
    except names.OldName as err:
        raise SystemExit("niwa: %s" % err)
    allowed = ("tailscale", "open", "nogon", "header") if identity_file else ("tailscale", "open", "nogon")
    if value not in allowed:
        raise SystemExit("niwa: NIWA_AUTH must be %s, not %r" % (" or ".join(allowed), value))
    return value


def archive_mode(value):
    """NIWA_ARCHIVE: "wayback" (the default since 0.8.0) asks the Wayback Machine for snapshots (it sends each published
    note's link URLs to archive.org); "none" never contacts it. Links are still checked for life, and snapshots
    already recorded still show. Any other value counts as none, with a warning."""
    value = (value or "").strip().lower()
    if value not in ("", "none", "wayback"):
        print("niwa: WARNING: NIWA_ARCHIVE=%r is neither wayback nor none; treating it as none" % value, flush=True)
    return "wayback" if value in ("", "wayback") else "none"


def flag(value):
    """A yes/no setting: 1, on or true is yes; anything else, or unset, is no."""
    return (value or "").strip().lower() in ("1", "on", "true")


def host_name(value):
    """A host as Host or a setting may write it, reduced to its name: lowercase, no port, no brackets around an IPv6
    address, no trailing dot. "" when it isn't one."""
    try:
        return (urlsplit("//" + (value or "").strip()).hostname or "").rstrip(".")
    except ValueError:
        return ""


def public_url(value, name="NIWA_PUBLIC_URL"):
    """NIWA_PUBLIC_URL: Niwa's web address, an origin only (http(s), a host, maybe a port) with no path, like
    https://niwa.example. It says whether the web is served over https (the session cookie's Secure, and which pages
    the sign-in takes as same-origin) and is the origin the sign-in accepts. "" when unset; anything else refuses to
    start."""
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    u = urlsplit(value)
    try:
        u.port                                                     # a malformed port raises
        ok = u.scheme in ("http", "https") and bool(u.hostname) and not (u.path or u.query or u.fragment)
    except ValueError:
        ok = False
    if not ok or "@" in u.netloc:
        raise SystemExit("niwa: %s must be an origin with no path, like https://niwa.example, not %r" % (name, value))
    return value


def allowed_hosts(host, setting, public=""):
    """The names NIWA_AUTH=open serves: localhost, NIWA_HOST, NIWA_PUBLIC_URL's host and NIWA_ALLOWED_HOSTS
    (comma-separated)."""
    names = {"localhost", host_name(host), (urlsplit(public).hostname or "").rstrip(".") if public else ""}
    return names - {""} | {host_name(h) for h in (setting or "").split(",")} - {""}


def host_allowed(host_header, allowed):
    """NIWA_AUTH=open's guard against DNS rebinding: a page on another site whose name is pointed at this machine
    arrives with that site's name in Host (and Origin), so only an IP literal, localhost or a listed name is served."""
    host = host_name(host_header)
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host in allowed


def trusted_proxies(value):
    """NIWA_TRUSTED_PROXIES: the peer addresses (CIDRs or single addresses, comma-separated) whose identity headers
    count. () when unset; anything that isn't an address or network refuses to start."""
    out = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise SystemExit("niwa: NIWA_TRUSTED_PROXIES: %r is not an address or network (like 192.0.2.10/32)" % part)
    return tuple(out)


def peer_trusted(address, proxies):
    """Whether a peer (the connection's address) is one of the trusted proxies; True when none are set."""
    if not proxies:
        return True
    try:
        ip = ipaddress.ip_address((address or "").split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return any(ip.version == net.version and ip in net for net in proxies)


def need_trusted_proxies(what, bind, proxies):
    """A mode that believes a login header (`what`) on a non-loopback bind must name the proxy: on a shared container
    network any other container could send the header, and NIWA_BIND_BEHIND_PROXY can't tell it from the proxy. Refuses
    to start without NIWA_TRUSTED_PROXIES there."""
    if not proxies and not identity.is_loopback(bind):
        raise SystemExit("niwa: %s trusts a login header, so on %r it needs NIWA_TRUSTED_PROXIES, the proxy's address "
                         "(like 192.0.2.10/32): NIWA_BIND_BEHIND_PROXY can't tell the proxy from another container on "
                         "the same network. Or listen on 127.0.0.1 behind the proxy" % (what, bind))


def proxied(env):
    """env with NIWA_BIND_BEHIND_PROXY on when NIWA_TRUSTED_PROXIES names the proxy: a peer that isn't listed loses its
    identity headers, which is what the bind check in vaultkit asks for."""
    env = dict(env)
    if trusted_proxies(env.get("NIWA_TRUSTED_PROXIES")):
        env["NIWA_BIND_BEHIND_PROXY"] = "1"
    return env


COMPRESSIBLE = ("text/", "application/json", "application/xml", "application/rss+xml", "application/manifest+json",
                "application/javascript", "image/svg+xml")


def gzipped(request_headers, data, ctype, extra=()):
    """(data, headers): the body gzipped when the client accepts it (Accept-Encoding: gzip, not q=0), the type is text
    and the body is worth it (the Queue's 640 KB list is 12 times smaller); `extra` are the response's own headers,
    with Accept-Encoding added to a Vary it already has. Nothing in a page is secret from the reader, so there is no
    BREACH to mind: the CSRF guard is the same-origin check, not a token."""
    extra = list(extra)
    if isinstance(data, images.Copy) or len(data) < 1024 or not ctype.startswith(COMPRESSIBLE):
        return data, extra
    vary = [i for i, (k, _) in enumerate(extra) if k.lower() == "vary"]
    if vary:
        extra[vary[0]] = ("Vary", extra[vary[0]][1] + ", Accept-Encoding")
    else:
        extra.append(("Vary", "Accept-Encoding"))
    for part in (request_headers.get("Accept-Encoding") or "").lower().split(","):
        name, _, q = part.strip().partition(";")
        if name.strip() == "gzip" and q.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000"):
            return gzip_cached(data), extra + [("Content-Encoding", "gzip")]
    return data, extra


GZ_CACHE = {}       # (length, crc32) -> gzipped body, for the big bodies (Mermaid's 5.4 MB takes 115 ms to compress)
GZ_BIG = 256 << 10
GZ_KEEP = 8


def gzip_cached(data):
    if len(data) < GZ_BIG:
        return gzip.compress(data, 5, mtime=0)
    key = (len(data), zlib.crc32(data))
    packed = GZ_CACHE.get(key)
    if packed is None:
        packed = gzip.compress(data, 5, mtime=0)
        while len(GZ_CACHE) >= GZ_KEEP:
            GZ_CACHE.pop(next(iter(GZ_CACHE)), None)
        GZ_CACHE[key] = packed
    return packed


def safe_headers(pairs):
    """The response's (name, value) pairs, each checked with websafe.header_value: a CR, LF, NUL or other control
    character (request text that reached a header, a folded Referer) raises ValueError, so it never ends a header and
    starts another."""
    return [(websafe.header_value(k), websafe.header_value(v)) for k, v in pairs]


def refuse_header(handler):
    """What the handler sends when a header value was refused: a plain 500, nothing from the bad value."""
    print("niwa: refused a response header with a control character (%s)" % log_line("%s", (getattr(handler, "path", ""),)),
          file=sys.stderr, flush=True)
    body = b"internal error\n"
    handler.send_response(500)
    for k, v in (("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body))), ("Connection", "close")):
        handler.send_header(k, v)
    handler.end_headers()
    handler.close_connection = True
    if handler.command != "HEAD":
        handler.wfile.write(body)


def log_line(fmt, args):
    """A log line's request without its query (a search term or a sign-in code is the visitor's, not the log's); works
    for a request line that never parsed."""
    try:
        line = fmt % args
    except (TypeError, ValueError):
        line = str(fmt)
    return re.sub(r"\?\S*", "", line)[:300]


CREDENTIALS_RE = re.compile(r"(\w+://)[^/?#\s]*@")     # to the last @ of the authority: a password may hold one


def redact(text):
    """A URL's user:password@ (an https remote with a token) never reaches a log line or /api/status."""
    return CREDENTIALS_RE.sub(r"\1***@", text) if isinstance(text, str) else text


MAX_BODY = 1 << 20     # form posts and suggestions are small
MAX_DRAIN = 16 << 20   # an oversized body is read and dropped up to this, so its 413 isn't lost to a reset
AUTH = auth_mode(os.environ.get("NIWA_AUTH"), os.environ.get("MACHIYA_IDENTITY_FILE", "").strip())
# The address every listener binds (web, gemini, gopher). A native install behind `tailscale serve` binds 127.0.0.1:
# on a public bind the Tailscale-User-Login header could be sent by anyone who reaches the port.
BIND = os.environ.get("NIWA_BIND", "0.0.0.0").strip() or "0.0.0.0"
# NIWA_TRUSTED_PROXIES: when set, an identity header (Tailscale's, NIWA_AUTH_HEADER's, Remote-User) counts only on a
# connection from one of these addresses; from any other peer it is dropped before anything reads it, so the request is
# anonymous and meets the gate. Required on a non-loopback bind in every mode that believes a login header.
TRUSTED_PROXIES = trusted_proxies(os.environ.get("NIWA_TRUSTED_PROXIES"))
IDENTITY_HEADERS = tuple(dict.fromkeys(h for h in (
    "Tailscale-User-Login", "Tailscale-User-Name", "Tailscale-User-Profile-Pic", "Tailscale-App-Capabilities",
    "Remote-User", os.environ.get("NIWA_AUTH_HEADER", "").strip()) if h))
# Niwa's web address (an origin). Served over plain http (http://...), the session cookie isn't Secure and the sign-in
# accepts only this origin; unset means https, as before.
PUBLIC_URL = public_url(os.environ.get("NIWA_PUBLIC_URL"))
SECURE = urlsplit(PUBLIC_URL).scheme != "http"            # unset or https: Secure cookies, https pages only
if AUTH in ("tailscale", "header"):         # the NIWA_USERS gate, or the identity file's Tailscale or proxy header
    need_trusted_proxies("NIWA_AUTH=%s" % AUTH, BIND, TRUSTED_PROXIES)
if AUTH == "nogon" and (os.environ.get("NIWA_AUTH_FALLBACK") or "tailscale").strip().lower() == "tailscale":
    need_trusted_proxies("NIWA_AUTH_FALLBACK=tailscale", BIND, TRUSTED_PROXIES)
try:        # NIWA_AUTH=nogon: Nogon's users as the sign-in (NIWA_AUTH_URL, NIWA_AUTH_SIGNIN_URL, NIWA_NOGON_USERS, ...)
    NOGON_AUTH = nogonauth.load_for("niwa", proxied(os.environ), bind=BIND, secure=SECURE)       # None in any other mode
except identity.IdentityError as err:
    raise SystemExit("niwa: nogon sign-in: %s" % err)
shell.SIGNIN = NOGON_AUTH is not None          # the pages carry <meta name="machiya-signin"> (a Sign Out row, 401 -> sign-in)
try:        # Machiya's identity file (MACHIYA_IDENTITY_FILE); None without one: the NIWA_USERS gate, as before
    IDENTITY = identity.load_for("niwa", proxied(os.environ), bind=BIND, secure=SECURE)
except identity.IdentityError as err:
    raise SystemExit("niwa: identity: %s" % err)
NO_STORE = ("Cache-Control", "no-store")
REPO_URL = os.environ.get("NIWA_REPO_URL", "").strip()
REPO = os.environ.get("NIWA_REPO_DIR", "/data/repo")
SUBDIR = os.environ.get("NIWA_REPO_SUBDIR", "").strip("/")      # "" = the notes are at the repo root
# In the Machiya stack, borrow the stack's vault copy (vault-mirror) objects instead of keeping a second history, and
# optionally check out only what Niwa reads and writes. Empty = standalone: a full clone of our own.
REFERENCE = os.environ.get("NIWA_REPO_REFERENCE", "").strip()
SPARSE = [p.strip().strip("/") for p in os.environ.get("NIWA_REPO_SPARSE", "").split(",") if p.strip().strip("/")]
POLL = max(10, int(os.environ.get("NIWA_POLL", "60")))
DB = os.environ.get("NIWA_DB", "/data/niwa.sqlite3")
HOST = os.environ.get("NIWA_HOST", "").strip()           # the name in the gemini cert and gopher menus; "" = localhost, no footer links
# NIWA_AUTH=open serves only these names in Host (plus any IP literal): localhost, NIWA_HOST, NIWA_PUBLIC_URL's host and
# NIWA_ALLOWED_HOSTS.
ALLOWED_HOSTS = allowed_hosts(HOST, os.environ.get("NIWA_ALLOWED_HOSTS"), PUBLIC_URL)
SMALLWEB_HOST = HOST or "localhost"
PRIVATE = tuple(p.strip().strip("/") + "/" for p in os.environ.get("NIWA_PRIVATE_FOLDERS", "").split(",") if p.strip().strip("/"))
SCAN_DENY = [w.strip() for w in os.environ.get("NIWA_SCAN_DENY", "").split(",") if w.strip()]
# The Queue lists only notes in these folders (and what agents suggest). Unset: every unpublished note.
QUEUE_FOLDERS = tuple(p.strip().strip("/") + "/" for p in os.environ.get("NIWA_QUEUE_FOLDERS", "").split(",") if p.strip().strip("/"))
AUTHOR = (os.environ.get("NIWA_GIT_NAME", "garden"), os.environ.get("NIWA_GIT_EMAIL", "garden@niwa"))
DATA_DIR = os.path.dirname(DB) or "."
# Per-user preferences (GET/PUT /api/prefs, with an identity file): their own SQLite file next to NIWA_DB, made (0600)
# on first use.
PREFS_DB = os.path.join(DATA_DIR, "prefs.sqlite3")
# The origins the sign-in, sign-out and a prefs PUT made with a cookie accept as same-origin: NIWA_PUBLIC_URL. Without
# it the request's own Host counts, over https only; over plain http the sign-in then always refuses (vaultkit.signin).
ORIGINS = (PUBLIC_URL,) if PUBLIC_URL else ()
# Before the gate (they are how you get past it), each with vaultkit.signin's body limit.
SHARED_UI = ("/static/machiya.css", "/static/machiya.js", "/static/machiya-sw.js")   # vaultkit's, before the gate
SIGNIN_LIMITS = {"/signin": signin.MAX_FORM, "/signout": signin.MAX_FORM, "/api/pair": signin.MAX_PAIR}
_prefs, _prefs_lock = None, threading.Lock()


def prefs_store():
    """vaultkit.signin.Prefs on PREFS_DB, opened once."""
    global _prefs
    with _prefs_lock:
        if _prefs is None:
            _prefs = signin.Prefs(PREFS_DB)
        return _prefs


IMAGE_TYPES = websafe.ASSET_TYPES      # the images a note can show (an SVG included, which asset_headers sandboxes)
STATIC_TYPES = {"niwa.css": "text/css", "niwa.js": "text/javascript", "forms-sw.js": "text/javascript", "mermaid.min.js": "text/javascript",
                "machiya.css": "text/css", "machiya.js": "text/javascript",       # machiya.*: the vendored shared UI
                "machiya-sw.js": "text/javascript"}
NO_STORE_DIRS = ("Archive/",)          # never kept on a device: their pages are Cache-Control: no-store

shell.GARDEN_HOST = HOST
def server_url(api, public):
    """The address Niwa's server calls Konbini on: NIWA_KONBINI_API_URL, else the public address (NIWA_KONBINI_URL,
    the one browsers follow). In a container stack they differ (http://konbini:8081 inside, http://localhost:8081 out)."""
    return (api or "").strip().rstrip("/") or (public or "").strip().rstrip("/")


def port_setting(value, default):
    """A TCP port from a setting; unset or empty gives the default, anything else that is not 1 to 65535 refuses to start."""
    value = (value or "").strip()
    if not value:
        return default
    if not value.isdigit() or not 0 < int(value) < 65536:
        raise SystemExit("niwa: %r is not a port (1 to 65535)" % value)
    return int(value)


GOPHER_PUBLIC_PORT = port_setting(os.environ.get("NIWA_GOPHER_PUBLIC_PORT"), 70)    # what the gopher menus advertise
# The public garden: a second, read-only web listener for anyone (PublicHandler). Off unless NIWA_PUBLIC_PORT is set;
# then NIWA_GARDEN_URL (its origin, every absolute URL it gives out) is required.
PUBLIC_PORT = port_setting(os.environ.get("NIWA_PUBLIC_PORT"), 0)
PUBLIC_BIND = os.environ.get("NIWA_PUBLIC_BIND", "").strip() or BIND
GARDEN_URL = public_url(os.environ.get("NIWA_GARDEN_URL"), "NIWA_GARDEN_URL")
if PUBLIC_PORT and not GARDEN_URL:
    raise SystemExit("niwa: NIWA_PUBLIC_PORT needs NIWA_GARDEN_URL, the public garden's origin (like https://garden.example)")
NOINDEX = flag(os.environ.get("NIWA_PUBLIC_NOINDEX"))
shell.GARDEN_URL = GARDEN_URL if PUBLIC_PORT else ""
shell.NOINDEX = NOINDEX
shell.BOARD_URL = os.environ.get("NIWA_KONBINI_URL", "").rstrip("/")
shell.KURA_URL = os.environ.get("NIWA_KURA_URL", "").rstrip("/")


def clone_once():
    """The first clone (ssh or https or file). After that GitSync pulls, rebases and pushes. core.symlinks=false from the
    first checkout on, as GitSync sets it before each pull: a link in the vault becomes a plain file."""
    if os.path.isdir(os.path.join(REPO, ".git")) or not REPO_URL:
        return
    os.makedirs(REPO, exist_ok=True)
    print("niwa: cloning %s%s" % (redact(REPO_URL), (" (objects from %s)" % REFERENCE) if REFERENCE else ""), flush=True)
    ref = ["--reference", REFERENCE] if REFERENCE else []
    subprocess.run(["git", "clone", "-q", "-c", "core.symlinks=false", *ref, "--", REPO_URL, REPO], check=True, timeout=3600)


def borrow_reference():
    """Share the reference's objects (idempotent: the first run repacks our store down to our own commits) and apply
    NIWA_REPO_SPARSE. The reference is mounted read-only at the same absolute path on the host and in here."""
    if not REFERENCE:
        if SPARSE:
            print("niwa: NIWA_REPO_SPARSE is used only with NIWA_REPO_REFERENCE; full checkout", flush=True)
        return None
    had = vk_borrow(REPO, REFERENCE, SPARSE)
    print("niwa: objects from %s (%s)%s" % (REFERENCE, "already shared" if had else "adopted, repacked",
                                            ("; sparse checkout: " + ", ".join(SPARSE)) if SPARSE else ""), flush=True)
    return had


clone_once()
borrow_reference()
state = State(DB, REPO)
garden = Garden(REPO, SUBDIR, state, private=PRIVATE)
garden.images = images.Cleaned(os.path.join(DATA_DIR, "niwa-images"))
garden.deny = garden_mod.deny_re(SCAN_DENY)
garden.queue_folders = QUEUE_FOLDERS
garden._apply_private()
def konbini_token(path):
    """NIWA_KONBINI_TOKEN_FILE: Niwa's token for Konbini (a room token, mht_…, when Konbini is in AUTH=nogon mode, or a
    Machiya identity token), sent as Authorization on every call. "" when unset; a set file that holds no token refuses to start rather than call Konbini without it."""
    path = (path or "").strip()
    if not path:
        return ""
    token = read_secret(path)
    if not token:
        raise SystemExit("niwa: NIWA_KONBINI_TOKEN_FILE: no token in %s" % path)
    return token


garden.konbini = Konbini(server_url(os.environ.get("NIWA_KONBINI_API_URL"), shell.BOARD_URL),
                         login=os.environ.get("NIWA_KONBINI_TEST_LOGIN", ""),
                         token=konbini_token(os.environ.get("NIWA_KONBINI_TOKEN_FILE")))


def nogon_setting(name):
    """A NIWA_NOGON_* setting (vaultkit.names.setting): set even empty, it wins. Since 0.20.0 (the rename's stage 3) its
    old NIWA_HISTER_* name is no longer read: set on its own, it stops Niwa, naming the new one."""
    try:
        return names.setting(name)
    except names.OldName as err:
        raise SystemExit("niwa: %s" % err)


NOGON_URL = (nogon_setting("NIWA_NOGON_URL") or "").strip()
NOGON_PUBLIC = nogon_setting("NIWA_NOGON_PUBLIC") or ""        # read even without NOGON_URL: an old name alone stops Niwa
NOGON_TOKEN_FILE = (nogon_setting("NIWA_NOGON_TOKEN_FILE") or "").strip()   # the owner's Nogon token; unset: none sent
NOGON_SAVE = flag(nogon_setting("NIWA_NOGON_SAVE"))      # off: Nogon is only looked up, Niwa never indexes into it
if NOGON_TOKEN_FILE and not read_secret(NOGON_TOKEN_FILE):
    raise SystemExit("niwa: NIWA_NOGON_TOKEN_FILE: no token in %s" % NOGON_TOKEN_FILE)
nogon = Nogon(NOGON_URL, NOGON_PUBLIC, token_file=NOGON_TOKEN_FILE) if NOGON_URL else None
garden.nogon = nogon
ARCHIVE = archive_mode(os.environ.get("NIWA_ARCHIVE"))
backends = [linkrot.WaybackBackend()] if ARCHIVE == "wayback" else []
cold = linkrot.ColdArchive(os.environ["NIWA_COLD_MAP"]) if os.environ.get("NIWA_COLD_MAP") else None
links = linkrot.Links(state, garden, backends, enabled=ARCHIVE == "wayback", cold=cold,
                      nogon=linkrot.NogonBackend(nogon) if nogon else None, nogon_save=NOGON_SAVE)
garden.links = links

# The blog (NIWA_BLOG_REPO_URL, optional): a second source, read (blog.py). Its own bare clone, its own deploy key, its
# own link records (blog.sqlite3, beside NIWA_DB), and no archive backend. With NIWA_BLOG_WRITE_KEY_FILE, a second key
# that may push, the owner's Publish on a draft is Niwa's one write to it (blogpublish.py); without it, no write path.
BLOG_URL = os.environ.get("NIWA_BLOG_REPO_URL", "").strip()
BLOG_DIR = os.environ.get("NIWA_BLOG_REPO_DIR", "").strip() or os.path.join(DATA_DIR, "blog.git")
BLOG_KEY = os.environ.get("NIWA_BLOG_SSH_KEY_FILE", "").strip()
BLOG_KNOWN_HOSTS = os.environ.get("NIWA_BLOG_SSH_KNOWN_HOSTS", "").strip()
BLOG_WRITE_KEY = os.environ.get("NIWA_BLOG_WRITE_KEY_FILE", "").strip()
BLOG_CARDS_SET = os.environ.get("NIWA_BLOG_PUBLISH_STATE_URL", "").strip()
# NIWA_BLOG_PREVIEW_URL is read only with the blog on, and a bad one turns previews off (BLOG_PREVIEW_ERROR, shown at
# start and on the Blog tab) instead of stopping Niwa: it only adds Preview links to the owner's Blog tab, so a typo
# there must never take the garden down. NIWA_BLOG_REPO_URL stays strict (BlogRepo refuses a URL with a password or
# token) because that is a secret-safety rule, not a link: running anyway would put the secret in git's argv and the
# clone's config.
# NIWA_BLOG_PUBLIC_URL, the public blog's address, is read the same way: it only adds links to the owner's pages (the
# Stream's blog entries, "Cited in the Blog"), so a bad one turns those links off (BLOG_PUBLIC_ERROR) and Niwa starts.
BLOG_PREVIEW_SET = bool(os.environ.get("NIWA_BLOG_PREVIEW_URL", "").strip())
BLOG_PUBLIC_SET = bool(os.environ.get("NIWA_BLOG_PUBLIC_URL", "").strip())
BLOG_PREVIEW, BLOG_PREVIEW_ERROR = "", ""
BLOG_PUBLIC, BLOG_PUBLIC_ERROR = "", ""
if BLOG_URL:
    blog = blog_mod.BlogRepo(BLOG_URL, BLOG_DIR, BLOG_KEY, BLOG_KNOWN_HOSTS)
    try:
        BLOG_PREVIEW = blog_mod.preview_prefix(os.environ.get("NIWA_BLOG_PREVIEW_URL"))
    except blog_mod.BlogError as exc:
        BLOG_PREVIEW_ERROR = str(exc)
    try:
        BLOG_PUBLIC = blog_mod.preview_prefix(os.environ.get("NIWA_BLOG_PUBLIC_URL"))
    except blog_mod.BlogError as exc:
        BLOG_PUBLIC_ERROR = str(exc)
    blog_links = linkrot.Links(State(os.path.join(DATA_DIR, "blog.sqlite3"), BLOG_DIR), blog_mod.LinkSource(blog), [],
                               enabled=False)
else:
    blog, blog_links = None, None
# The owner's two writes to the blog, Publish on a draft and Promote to post on a note: with the write key only.
BLOG_WRITES = ("/blog/publish", "/blog/promote")
# How nogonauth proves the owner's browser (Handler.browser_owner): the sign-in's cookie, or the Tailscale login. Its
# other answers, "token" and "app", are programs.
BROWSER_VIA = ("nogon", "tailscale", "fallback")
# Publish is on only with the blog on and a write key Niwa can read; a key it can't read leaves it off (the start line
# says so, never the path) rather than stopping the garden.
BLOG_PUBLISH_ERROR = ""
blog_publisher = None
if blog is not None and BLOG_WRITE_KEY:
    if os.path.isfile(BLOG_WRITE_KEY) and os.access(BLOG_WRITE_KEY, os.R_OK):
        blog_publisher = blogpublish.Publisher(blog, BLOG_WRITE_KEY, BLOG_KNOWN_HOSTS, AUTHOR)
    else:
        BLOG_PUBLISH_ERROR = "NIWA_BLOG_WRITE_KEY_FILE isn't a file Niwa can read"
# Each held post's publish-card state (blogcards.py): NIWA_BLOG_PUBLISH_STATE_URL, else publish.json beside the
# preview. Shown only, fetched in the blog's worker; a bad address turns it off, as a bad preview address does.
BLOG_CARDS_ERROR = ""
blog_cards = None
if blog is not None:
    try:
        cards_url = blog_mod.preview_prefix(BLOG_CARDS_SET) if BLOG_CARDS_SET else \
            (BLOG_PREVIEW + "/_preview/publish.json" if BLOG_PREVIEW else "")
    except blog_mod.BlogError as exc:
        cards_url, BLOG_CARDS_ERROR = "", str(exc)
    blog_cards = blogcards.PublishState(cards_url) if cards_url else None
shell.BLOG = blog is not None
# The links between the garden and the blog (blogrefs.py), worked out from what Niwa already read, for the owner's pages.
blog_cross = blogrefs.CrossLinks()


def blog_refs():
    """The cross-links for the blog and the garden as they are now, or None with the blog off. Read at each call, so
    the settings it uses are the current ones."""
    if blog is None:
        return None
    return blog_cross.refresh(blog, garden, GARDEN_URL, shell.KURA_URL, BLOG_PUBLIC, BLOG_PREVIEW)


def blog_post_link(post):
    """Where a blog post's title goes on the owner's pages: the public blog, else its preview, else nowhere."""
    return blogrefs.post_link(post, BLOG_PUBLIC, BLOG_PREVIEW)


def blog_promotion(n):
    """The blog lines of a note's owner page (gmodern.promote_block), or None with the blog off: where the draft that
    Promote made of it went (state.promoted, followed through the blog clone's history: blog.BlogRepo.follow), and
    whether the Promote to post button shows (the write key, a published note, no draft or post made of it yet)."""
    if blog is None:
        return None
    info = {"draft": None, "post": None}
    rec = state.promoted(n.slug)
    where = None
    if rec:
        try:
            where = blog.follow(rec["sha"], rec["draft"])
        except (blog_mod.BlogError, OSError, subprocess.SubprocessError) as err:
            print("niwa: blog: %s" % str(err)[:200], flush=True)
    if where:
        posts = {p.path: p for p in blogrefs.posts_of(blog)}
        post = posts.get(where[1])
        if where[0] == "draft":
            info["draft"] = (post.title if post else rec["draft"], "/blog#blog-%s" % (post.state if post else "draft"))
        elif post is not None:
            info["post"] = (post.title, blog_post_link(post))
        else:               # renamed or removed since: its title as prepare's commit had it, and no link
            try:
                text = blog.git("cat-file", "blob", "%s:%s" % (where[2], where[1])).decode("utf-8", "replace")
            except blog_mod.BlogError:
                text = ""
            was = blog_mod.classify(where[1], text, False)
            info["post"] = (was.title if was else where[1].rsplit("/", 1)[-1], "")
    info["can"] = blog_publisher is not None and n.published and not (info["draft"] or info["post"])
    return info


def blog_start_line():
    """The blog's line at start: where it is cloned and whether previews are on (and why not, never the value), or the
    note that its other settings need NIWA_BLOG_REPO_URL; None when nothing of the blog is set."""
    if blog is not None:
        previews = BLOG_PREVIEW or ("off: NIWA_BLOG_PREVIEW_URL ignored, %s" % BLOG_PREVIEW_ERROR if BLOG_PREVIEW_ERROR
                                    else "off")
        ssh = (" with its own key" + (" and known hosts %s" % BLOG_KNOWN_HOSTS if BLOG_KNOWN_HOSTS else "")) if BLOG_KEY \
            else ("; NIWA_BLOG_SSH_KNOWN_HOSTS is used only with NIWA_BLOG_SSH_KEY_FILE or NIWA_BLOG_WRITE_KEY_FILE"
                  if BLOG_KNOWN_HOSTS and not BLOG_WRITE_KEY else "")
        mode = "Publish on drafts and Promote to post with its own write key" if blog_publisher is not None else \
            "read only (Publish and Promote off: %s)" % BLOG_PUBLISH_ERROR if BLOG_PUBLISH_ERROR else "read only"
        cards = blog_cards.url if blog_cards is not None else \
            "off: NIWA_BLOG_PUBLISH_STATE_URL ignored, %s" % BLOG_CARDS_ERROR if BLOG_CARDS_ERROR else "off"
        public = BLOG_PUBLIC or ("off: NIWA_BLOG_PUBLIC_URL ignored, %s" % BLOG_PUBLIC_ERROR if BLOG_PUBLIC_ERROR
                                 else "off")
        return "niwa: blog %s, %s, cloned into %s%s; publish cards %s; public blog %s; previews %s" % (
            redact(BLOG_URL), mode, BLOG_DIR, ssh, cards, public, previews)
    if BLOG_KEY or BLOG_KNOWN_HOSTS or BLOG_PREVIEW_SET or BLOG_WRITE_KEY or BLOG_CARDS_SET or BLOG_PUBLIC_SET:
        return ("niwa: NIWA_BLOG_SSH_KEY_FILE, NIWA_BLOG_SSH_KNOWN_HOSTS, NIWA_BLOG_PREVIEW_URL, NIWA_BLOG_PUBLIC_URL, "
                "NIWA_BLOG_WRITE_KEY_FILE and NIWA_BLOG_PUBLISH_STATE_URL are used only with NIWA_BLOG_REPO_URL")
    return None


def blog_link_worker(first_delay=120, every=3600):
    """The blog's link check, on the garden's schedule (each link weekly, a batch an hour): checked, never archived."""
    time.sleep(first_delay)
    while True:
        try:
            added, checked, _ = blog_links.run_once()
            print("niwa: blog links: +%d new, %d checked" % (added, checked), flush=True)
        except Exception as exc:
            print("niwa: blog links: run failed: %s" % exc, flush=True)
        time.sleep(every)


def settle():
    """An Unpublish that a pull undid is made again (Writer.settle); a failure never stops the sync."""
    try:
        writer.settle()
    except Exception as err:
        print("niwa: checking the unpublished notes failed: %s" % err, file=sys.stderr, flush=True)


def on_pull(head):
    settle()                    # before the garden reads the pulled notes, so one that came back is never served
    garden.revision = head
    try:
        garden.index()      # here, in the sync thread: the first visitor after a pull doesn't wait for the re-index
    except Exception as err:        # a bad note must not stop the sync; the next request tries again and shows it
        print("niwa: re-index after pull failed: %s" % err, file=sys.stderr, flush=True)


class NoteSync(GitSync):
    """vaultkit's GitSync, where every pull also checks the Unpublishes that upstream didn't have yet (settle)."""

    def pull(self):
        with self.lock:
            done = super().pull()
            if done:
                settle()
            return done


sync = NoteSync(REPO, AUTHOR, [SUBDIR or ".", EVENTS_DIR], events_dir=EVENTS_DIR, label="garden",
               pull_every=POLL, on_pull=on_pull)
garden.revision = sync.head()
writer = Writer(sync, garden, state)


APP_DIR = os.path.dirname(os.path.abspath(__file__))
# GET /api/changelog serves Niwa's own CHANGELOG.md, which lives in app/ so the image carries it.
CHANGELOG_FILE = os.path.join(APP_DIR, "CHANGELOG.md")


def static_file(name, query):
    """/static/<name>: Niwa's own files, the vendored shared UI and the icons -> (status, body, type, headers)."""
    if name == "favicon.ico":       # the bare path browsers and feed readers ask for
        name = "icons/" + shell.ROOM + ".ico"
    if name.startswith("icons/"):
        icon = name[6:]
        old = shell.OLD_ICON_PREFIX
        if icon.startswith((old + "-", old + ".")) and shell.ROOM + icon[len(old):] in shell.ICONS:
            return 301, "", "text/plain", [("Location", "/static/icons/" + shell.ROOM + icon[len(old):]),   # before 0.4.0
                                           ("Cache-Control", "public, max-age=604800")]
        if icon in shell.ICONS:
            with open(os.path.join(shell.ICON_DIR, icon), "rb") as f:
                return (200, f.read(), shell.ICON_TYPES[os.path.splitext(icon)[1]],
                        [("Cache-Control", "public, max-age=604800")])
    elif name in STATIC_TYPES:
        cache = "public, max-age=31536000, immutable" if query.get("v") else "max-age=300"
        with open(shell.static_path(name), "rb") as f:
            return 200, f.read(), STATIC_TYPES[name], [("Cache-Control", cache)]
    return 404, "not found\n", "text/plain", []


def asset_response(gpath, full):
    """A vault image (/a/…) at the path `full`, or None -> (status, body, type, headers): its cleaned copy without the
    place, the camera and the rest (images.Cleaned), on the owner's pages too, and a 404 when it has none, never the
    file itself. Sandboxed, since a vault image is untrusted (a script in an SVG opened as a page has no origin, no
    cookies and no way to post to Niwa; it never runs inside an <img>)."""
    ctype = IMAGE_TYPES.get(os.path.splitext(gpath)[1].lower())
    try:
        body = garden.images.get(full) if full and ctype else None
    except (images.BadImage, OSError):
        body = None
    if body is None:
        return 404, "not found\n", "text/plain", []
    if len(body) <= GZ_BIG:                            # a bigger one goes from its file to the socket, never through memory
        with body:
            body = body.read()
    private = gpath[3:].startswith(NO_STORE_DIRS)      # Archive/ attachments never stay on a device
    base = {k for k, _ in websafe.base_headers()}      # send() adds those to every response itself
    extra = [h for h in websafe.asset_headers(gpath) if h[0] != "Content-Type" and h[0] not in base]
    return 200, body, ctype, [("Cache-Control", "no-store" if private else "max-age=86400")] + extra


def make_handler(listener):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # no keep-alive, no chunked encoding
        server_version = "niwa/" + VERSION
        timeout = 30                   # a client that stops sending lets its thread go
        _who = None                    # the identity file's answer, worked out once per request (who())
        _hres = None                   # the Nogon sign-in's answer, worked out once per request (hres())

        def parse_request(self):
            """After the headers are read: an untrusted peer's identity headers go (NIWA_TRUSTED_PROXIES)."""
            ok = super().parse_request()
            if ok and not peer_trusted(self.client_address[0] if self.client_address else "", TRUSTED_PROXIES):
                for name in IDENTITY_HEADERS:
                    del self.headers[name]
            return ok

        def log_message(self, fmt, *args):
            if getattr(self, "path", "") in ("/api/status", "/api/changelog"):
                return
            sys.stderr.write("%s %s %s\n" % (listener, self.login(), log_line(fmt, args)))

        def login(self):
            """Who is asking, for the log: the principal and how it was proven, or the Tailscale login. Never a
            token."""
            if NOGON_AUTH is not None:      # nogon:<user>, app:<user>, token:<user> or fallback:<login>
                return (self._hres.actor or "-") if self._hres is not None else "-"
            if IDENTITY is not None:
                who = self._who
                return "%s(%s)" % (who.principal.name, who.principal.via) if who else "-"
            headers = getattr(self, "headers", None)       # a request too broken to parse has none
            return headers.get("Tailscale-User-Login", "-") if headers is not None else "-"

        def who(self):
            """The identity file's answer for this request (vaultkit.identity), worked out once."""
            if self._who is None:
                self._who = IDENTITY.resolve(self.headers, self.client_address[0] if self.client_address else "")
            return self._who

        def hres(self):
            """The Nogon sign-in's answer for this request (vaultkit.nogonauth.Result), worked out once: a browser
            page that is signed out gets a redirect, an API call a 401 with the sign-in address."""
            if self._hres is None:
                self._hres = NOGON_AUTH.resolve(self.headers, is_page=self.browser_page(), path=self.path,
                                                 client=self.client_address[0] if self.client_address else "")
            return self._hres

        def host_ok(self):
            """NIWA_AUTH=open's Host allow-list (DNS rebinding); every request in the other modes."""
            return AUTH != "open" or host_allowed(self.headers.get("Host"), ALLOWED_HOSTS)

        def allowed(self):
            if not self.host_ok():
                return False
            if NOGON_AUTH is not None:      # one owner: whoever is signed in to Nogon as a listed user, or the fallback
                return bool(self.hres())
            if IDENTITY is not None:
                who = self.who()
                return bool(who) and who.principal.can("niwa", "read")
            if AUTH == "open":
                return True
            return "*" in USERS or self.headers.get("Tailscale-User-Login", "") in USERS

        def may(self, action):
            """A grant beyond read: "suggest" (POST /api/suggest) or "publish" (publish, dismiss, the garden fields).
            Decided by the identity file, never by a header the caller writes. Without one, everyone the gate admits
            may, as before (the owner powers still need a same-origin form post, and writer.py the "web" label or, with
            the Nogon sign-in, browser_owner())."""
            if IDENTITY is None:
                return self.allowed()
            who = self.who()
            return self.allowed() and who.principal.can("niwa", action)

        def browser_owner(self):
            """With the Nogon sign-in, whether this is the owner's browser: signed in to Nogon ("nogon"), or let in by
            the Tailscale login while sign-in is down or has no helper ("fallback", "tailscale"). A token or an app's
            session also proves the owner's account, but a program holds it: it reads and suggests, and never makes the
            owner's writes. None in the other modes, which decide as before."""
            if NOGON_AUTH is None:
                return None
            who = self.hres()
            return bool(who) and who.principal.via in BROWSER_VIA

        def owner(self):
            """The full /api/status (where Konbini and Nogon are, what they answered): the owner only. Without an
            identity file, everyone the gate admits is the owner, as before."""
            if IDENTITY is not None:
                return self.host_ok() and bool(self.who()) and self.who().principal.owner
            return self.allowed()

        def refuse(self):
            if not self.host_ok():
                return self.send(403, "forbidden: NIWA_AUTH=open serves localhost, IP addresses, NIWA_HOST, "
                                      "NIWA_PUBLIC_URL and NIWA_ALLOWED_HOSTS, not %r\n" % self.headers.get("Host", ""), "text/plain")
            if NOGON_AUTH is not None:      # a 302 to the helper's sign-in, a 401 page or JSON, a 403, or a 503
                status, headers, body = NOGON_AUTH.respond(self.hres(), is_page=self.browser_page(),
                                                            ctx=shell.prefs(self.headers.get("Cookie")))
                return self.reply(status, headers, body)
            if IDENTITY is not None:
                who = self.who()
                status = who.status if not who else 403
                if status == 401 and self.browser_page():     # vaultkit's 401 page: the plain header, the way in
                    page = signin.needed(shell.ROOM, self.path, shell.prefs(self.headers.get("Cookie")),
                                         signin=IDENTITY.signin)
                    return self.reply(401, list(signin.PAGE_HEADERS), page.encode())
                body = (who.error if not who else "not allowed in niwa") + "\n"
                return self.send(status, body, "text/plain", headers=[NO_STORE])
            return self.send(403, "forbidden\n", "text/plain")

        def browser_page(self):
            """A browser asking for a page (not an API, not a write): it gets the sign-in link with its 401."""
            path = urlsplit(self.path).path
            return self.command in ("GET", "HEAD") and not path.startswith("/api/") \
                and "text/html" in (self.headers.get("Accept") or "")

        def signed_in(self):
            """The principal's name when it came with the built-in sign-in's session cookie, else "" (Settings shows
            a sign-out button only then)."""
            if IDENTITY is None or not self.who():
                return ""
            return self.who().principal.name if self.who().principal.via == "session" else ""

        def session_cookies(self, headers=()):
            """The Set-Cookie values this request's identity asks for: a renewed session, or a bad one cleared (the
            identity file), or the loop guard and machiya_sso (Nogon sign-in); not those the answer already carries."""
            have = {v for k, v in headers if k.lower() == "set-cookie"}
            mine = self._who.cookies if self._who is not None else self._hres.cookies if self._hres is not None else ()
            return [c for c in mine if c not in have]

        def reply(self, status, headers, body):
            """A vaultkit.signin or nogonauth answer: (status, [(header, value)], bytes)."""
            out = list(headers)
            if any(k.lower() == "content-type" and v.startswith("text/html") for k, v in headers):
                out += shell.house.security_headers()     # the sign-in pages: Niwa's CSP on top of theirs
            out.append(("Content-Length", str(len(body))))
            if status == 413:
                out.append(("Connection", "close"))
            out += [("Set-Cookie", c) for c in self.session_cookies(headers)]
            try:
                out = safe_headers(out)
            except ValueError:
                return refuse_header(self)
            if status == 413:
                self.close_connection = True
            self.send_response(status)
            for k, v in out:
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def signin_body(self, limit):
            """The body for a sign-in, pairing or prefs request (vaultkit.signin.read_body, at most `limit`); None
            when it's too large, chunked or short, after reading and dropping what can be read so the 413 isn't lost
            to a reset (as body() does)."""
            data = signin.read_body(self.headers, self.rfile, limit)
            if data is None:
                raw = (self.headers.get("Content-Length") or "").strip()
                if raw.isdigit() and not self.headers.get("Transfer-Encoding"):
                    self.drain(int(raw))
            return data

        def too_large(self, api):
            self.close_connection = True
            if api:
                return self.send_json(413, {"error": "request body too large"})
            return self.send(413, "request body too large\n", "text/plain", headers=[NO_STORE])

        def actor(self):
            if NOGON_AUTH is not None:  # the Nogon username, or the Tailscale login in the fallback
                return self.hres().principal.name
            if IDENTITY is not None:  # the principal's name ("local" in open mode, as before)
                return self.who().principal.name
            if AUTH == "open":        # nothing vouches for the header without Tailscale: never let it name the actor
                return "local"
            return self.headers.get("Tailscale-User-Login", "")

        def agent(self):
            return (self.headers.get("X-Agent") or "web")[:80]

        def principal(self):
            """Whose preferences these are, once the gate admitted the request: the identity file's principal, or
            without one identity.ambient (the Tailscale login, or open mode's owner). None otherwise."""
            if not self.allowed():
                return None
            if NOGON_AUTH is not None:
                return self.hres().principal
            if IDENTITY is not None:
                return self.who().principal
            return identity.ambient(AUTH, self.headers)

        def prefs_state(self):
            """Where the Shared settings are kept for this request (shell.shared_section): the account's in nogon mode
            with the helper ("unavailable" in the fallback), Niwa's own store ("room") when it has a principal."""
            if NOGON_AUTH is not None:
                return NOGON_AUTH.prefs_state(self.hres())
            return "room" if self.principal() is not None else "standalone"

        def ctx(self):
            """Theme and text size (machiya.js writes the cookies), /api/prefs when the request has a principal (the
            page then syncs them with the server), and the signed-in name for the header's person button."""
            account = self._hres.prefs if NOGON_AUTH is not None and self._hres is not None else None
            ctx = shell.prefs(self.headers.get("Cookie"), account=account)     # a fresh browser: the account's theme
            ctx.prefs_url = "/api/prefs" if self.principal() is not None else ""
            ctx.who = self.signed_in()
            ctx.banner = NOGON_AUTH is not None and self._hres is not None and self._hres.banner   # sign-in is down
            return ctx

        def origins(self):
            """Where a cookie- or login-borne prefs PUT may come from: NIWA_PUBLIC_URL; else, in open mode with no
            identity file, this request's own Host, which host_ok() already checked (an IP literal, localhost or a
            listed name, never a name a stranger's page pointed here), so the settings page works over plain http on
            localhost."""
            if ORIGINS or IDENTITY is not None or AUTH != "open":
                return ORIGINS
            host = (self.headers.get("Host") or "").strip().lower()
            return ("http://" + host, "https://" + host) if host and host_allowed(host, ALLOWED_HOSTS) else ()

        def prefs(self, method, body=b""):
            """GET/PUT /api/prefs as this request's principal (after the gate): the account's, forwarded to the sign-in
            helper in nogon mode (vaultkit 0.21, docs/contracts/prefs.md), else Niwa's own store."""
            origins = self.origins()
            if NOGON_AUTH is not None:
                fwd = NOGON_AUTH.forward_prefs(self.hres(), method, self.headers, body, origins)
                if fwd is not None:                   # None: no helper here, so Niwa's own store answers
                    return self.reply(*fwd)
            if IDENTITY is not None:
                secure = IDENTITY.secure
            else:                   # the open-mode Host origin may be plain http (localhost); else NIWA_PUBLIC_URL's
                secure = SECURE and origins == ORIGINS
            return self.reply(*signin.handle_prefs(prefs_store(), self.principal(), method, self.headers, body,
                                                   secure=secure, origins=origins))

        def send(self, status, body, ctype="text/html", headers=()):
            if isinstance(body, str):
                data = body.encode("utf-8")
                ctype += "; charset=utf-8"
            else:
                data = body
            data, headers = gzipped(self.headers, data, ctype, headers)
            out = [("Content-Type", ctype), ("Content-Length", str(len(data)))]
            if status == 413:
                out.append(("Connection", "close"))
            # every page: the CSP (no inline script), nosniff, Referrer; every other response: nosniff, SAMEORIGIN, Referrer-Policy
            out += shell.house.security_headers() if ctype.startswith("text/html") else websafe.base_headers()
            out += list(headers)
            out += [("Set-Cookie", c) for c in self.session_cookies(headers)]      # a renewed session, or a bad one cleared
            try:
                out = safe_headers(out)
            except ValueError:
                return refuse_header(self)
            self.send_response(status)
            for k, v in out:
                self.send_header(k, v)
            self.end_headers()
            if isinstance(data, images.Copy):
                with data:
                    if self.command != "HEAD":
                        data.pour(self.wfile)
            elif self.command != "HEAD":
                self.wfile.write(data)

        def send_json(self, status, obj):
            self.send(status, json.dumps(obj, indent=1, default=str), "application/json")

        def do_HEAD(self):
            self.do_GET()

        def do_PUT(self):
            """PUT /api/prefs only, after the gate (the niwa read grant, or the old gate without an identity file)."""
            path = unquote(urlsplit(self.path).path)
            if path != "/api/prefs":
                return self.send_error(501, "Unsupported method ('PUT')")
            if not self.allowed():
                return self.refuse()
            body = self.signin_body(signin.MAX_PREFS)
            if body is None:
                return self.too_large(True)
            return self.prefs("PUT", body)

        # -- reads ---------------------------------------------------------------------------------------------

        def do_GET(self):
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            if path == "/api/status":
                return self.send_json(200, status(owner=self.owner()))
            if path == "/api/changelog":        # open like /api/status: the landing page's "recent deploys"
                code, body, headers = changelog.handle(CHANGELOG_FILE, self.headers)
                return self.reply(code, headers, body)
            if path == "/signin" and IDENTITY is not None:      # before the gate: the way past it
                if not self.host_ok():
                    return self.refuse()
                return self.reply(*signin.handle_get(IDENTITY, self.headers, url.query))
            if (NOGON_AUTH is not None or IDENTITY is not None and IDENTITY.signin) and self.host_ok() \
                    and (path in SHARED_UI or path.startswith("/static/icons/") or path == "/favicon.ico"):
                return self.static("favicon.ico" if path == "/favicon.ico" else path[8:], query)      # the sign-in page's stylesheet and icons: vendored, no notes
            if not self.allowed():
                return self.refuse()
            if path == "/api/prefs":        # the principal's own preferences (identity.ambient without a file)
                return self.prefs("GET")
            if path == "/api/offline":      # the notes the service worker keeps for good (frontmatter offline: true)
                return self.send_json(200, {"urls": ["/n/" + quote(n.slug) for n in garden.published()
                                                     if n.fm.get("offline") is True and not n.rel.startswith(NO_STORE_DIRS)]})
            if path == "/api/suggestions":  # open suggestions, newest first (so an agent doesn't repeat one)
                try:
                    days = min(max(int((query.get("days") or ["60"])[0]), 1), 365)
                except ValueError:
                    return self.send_json(400, {"error": "days must be an integer"})
                found = sorted(garden.suggestions(days=days).items(), key=lambda kv: (kv[1]["date"], kv[0]), reverse=True)
                return self.send_json(200, {"suggestions": [{"path": rel, "reason": s["reason"], "agent": s["who"],
                                                             "date": s["date"]} for rel, s in found], "days": days})
            ctx = self.ctx()
            if path == "/manifest.webmanifest":
                return self.send(200, json.dumps(shell.manifest(shell.ROOM, ctx.theme, self.headers, getattr(ctx, "palette", None)), indent=1),
                                 "application/manifest+json", headers=[("Cache-Control", "no-cache"),
                                                                       ("Vary", shell.house.MANIFEST_VARY)])
            if path == "/sw.js":
                return self.send(200, shell.service_worker(shell.ROOM), "text/javascript",
                                 headers=[("Cache-Control", "no-cache")])
            if path == "/offline":
                return self.send(200, shell.offline(shell.prefs(self.headers.get("Cookie")), shell.ROOM))   # nobody's
            if path.startswith("/static/"):
                return self.static(path[8:], query)
            if path == "/favicon.ico":
                return self.static("favicon.ico", query)
            if path == shell.FEED:          # published notes only, behind the same gate as the garden's pages
                base = PUBLIC_URL or "https://%s" % (self.headers.get("Host") or "localhost")
                return self.send(200, feed.rss(base, "Niwa", gmodern.INTRO, feed.notes(garden, NO_STORE_DIRS)),
                                 "application/rss+xml", headers=[("Cache-Control", "max-age=300")])
            if path == "/settings":
                state = self.prefs_state()
                who = self.hres().principal.name if state == "account" and NOGON_AUTH is not None else ""
                return self.send(200, shell.settings(ctx, VERSION, footer_status()["text"],
                                                     vk_verify.version().split(" - ")[0], self.signed_in(), state, who,
                                                     NOGON_AUTH.signin if NOGON_AUTH is not None else ""),
                                 headers=[NO_STORE])
            if path == "/theme":            # the no-JavaScript fallback for /settings' Theme
                theme = (query.get("set") or ["system"])[0]
                theme = {"auto": "system"}.get(theme, theme)
                theme = theme if theme in ("night", "day", "system") else "system"
                back = websafe.location(urlsplit(self.headers.get("Referer") or "").path)     # same site only, percent-encoded
                return self.send(302, "", "text/plain", headers=[
                    ("Location", back), ("Set-Cookie", "theme=%s; path=/; max-age=31536000" % theme)])
            self.garden_get(path, "", query, ctx)

        def static(self, name, query):
            return self.send(*static_file(name, query))

        def garden_get(self, gpath, base, query, ctx):
            cards = garden.konbini.cards_by_path()
            if gpath == "/":                # the desk: unpublished notes among the rest, never kept on a device
                self.send(200, gmodern.desk(ctx, base, garden, cards), headers=[NO_STORE])
            elif gpath == "/visit":         # the garden's home as visitors see it
                self.send(200, gmodern.home(ctx, base, garden, {}, (query.get("type") or [""])[0], "/visit"))
            elif gpath == "/random":
                n = garden.random_note()
                self.send(302, "", "text/plain", headers=[("Location", "%s/n/%s" % (base, quote(n.slug)) if n else base + "/")])
            elif gpath.startswith("/n/"):
                n = garden.get(gpath[3:])
                if n and (query.get("preview") or [""])[0] == "1":
                    self.send_json(200, garden.preview(n))
                elif n:         # Archive/ and an unpublished note (the owner's preview) never stay on a device
                    private = n.rel.startswith(NO_STORE_DIRS) or not n.published
                    refs = blog_refs()        # the owner's page: the live posts that cite it (never the public garden)
                    cited = [(p.title, blog_post_link(p)) for p in refs.cited(n.rel)] if refs else ()
                    self.send(200, gmodern.note(ctx, base, garden, n, cards, cited=cited, promote=blog_promotion(n)),
                              headers=[("Cache-Control", "no-store")] if private else ())
                else:
                    self.send(404, shell.not_found(ctx, gpath))
            elif gpath.startswith("/t/"):
                self.send(200, gmodern.tag_page(ctx, base, garden, gpath[3:], cards))
            elif gpath == "/search":
                self.send(200, gmodern.search_page(ctx, base, garden, (query.get("q") or [""])[0]))
            elif gpath == "/tags":
                self.send(200, gmodern.tags_page(ctx, base, garden))
            elif gpath == "/stream":
                reading = nogon.saved_between if nogon else None  # owner-only (never gemini or gopher)
                self.send(200, gmodern.stream(ctx, base, garden, stream.build(garden, links=links, reading=reading,
                                                                              blog=blog, blog_link=blog_post_link)),
                          headers=[NO_STORE])           # the board, Nogon and the blog: the owner's, never on a device
            elif gpath == "/queue":
                self.send(200, gmodern.queue(ctx, base, garden, cards), headers=[NO_STORE])   # unpublished notes
            elif gpath == "/blog" and blog is not None:     # the blog's drafts and posts: the owner's, never on a device
                self.send(200, gmodern.blog_page(ctx, base, blog, BLOG_PREVIEW, garden.deny, blog_links,
                                                    BLOG_PREVIEW_ERROR, publish=blog_publisher is not None,
                                                    cards=blog_cards.cards if blog_cards is not None else None,
                                                    linked=blog_refs().linked, public_error=BLOG_PUBLIC_ERROR),
                          headers=[NO_STORE])
            elif gpath.startswith("/a/"):
                self.send(*asset_response(gpath, garden.asset_path(gpath[3:])))
            else:
                self.send(404, shell.not_found(ctx, gpath))

        # -- writes --------------------------------------------------------------------------------------------

        def body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise WriteError(400, "invalid Content-Length")
            if length < 0:
                raise WriteError(400, "invalid Content-Length")
            if length > MAX_BODY:
                self.drain(length)
                raise WriteError(413, "request body too large")
            raw = self.rfile.read(length) if length else b""
            if "json" in (self.headers.get("Content-Type") or ""):
                try:
                    data = json.loads(raw or b"{}")
                except (ValueError, RecursionError):
                    raise WriteError(400, "invalid JSON")
                if not isinstance(data, dict):
                    raise WriteError(400, "expected a JSON object")
                if any(isinstance(v, (dict, list)) for v in data.values()):
                    raise WriteError(400, "expected plain values, not lists or objects")
                return data if self.path.startswith("/api/") else {     # a form's values are text
                    k: "" if v is None else str(v) for k, v in data.items()}
            form = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
            return {k: v[-1] for k, v in form.items()}

        def content_length(self):
            """Content-Length as a number for drain(); 0 when absent or unreadable."""
            raw = (self.headers.get("Content-Length") or "").strip()
            return int(raw) if raw.isdigit() else 0

        def drain(self, length):
            """Read and drop an unwanted body: closing with it unread resets the connection, and a client still
            sending sees the reset instead of the answer. Past MAX_DRAIN the client gets the reset."""
            left = min(length, MAX_DRAIN)
            try:
                while left > 0:
                    chunk = self.rfile.read(min(left, 65536))
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:                # stalled (the 30 s timeout) or gone: answer what we can
                pass

        def blog_publish(self, data):
            """POST /blog/publish (the owner's, same-origin, with the write key only): without confirm=1 the
            confirmation with the draft's findings, or why it can't be published; with it, the one write
            (blogpublish.py) and what came of it. Nothing is written before the confirmation, nor on a refusal."""
            path, blob = str(data.get("path") or ""), str(data.get("blob") or "")
            ctx = self.ctx()
            try:
                if data.get("confirm") != "1":
                    post, _, _, found = blog_publisher.current(path, blob, garden.deny, blog_links)
                    return self.send(200, gmodern.blog_publish_page(ctx, "", post, found), headers=[NO_STORE])
                sha = blog_publisher.publish(path, blob, garden.deny, blog_links)
                return self.send(200, gmodern.blog_publish_page(ctx, "", path, done=sha), headers=[NO_STORE])
            except blogpublish.Refused as no:
                return self.send(no.status, gmodern.blog_publish_page(ctx, "", path, no.found, refused=no.message),
                                 headers=[NO_STORE])
            except blog_mod.BlogError as err:
                return self.send(502, gmodern.blog_publish_page(ctx, "", path, refused=str(err)[:200]),
                                 headers=[NO_STORE])

        def blog_promote(self, data):
            """POST /blog/promote (the owner's, same-origin, with the write key only): without confirm=1 the
            confirmation, with the files and the draft text Niwa would add and their findings, or why it can't; with
            it, the one add-only write (blogpublish.Publisher.promote) of exactly what the confirmation showed (its
            digest), the note's mapping kept in Niwa's state, and what came of it. Nothing is written before the
            confirmation, nor on a refusal."""
            ctx = self.ctx()
            n = garden.get(str(data.get("slug") or ""))
            if n is None:
                return self.send(404, shell.not_found(ctx, "/blog/promote"), headers=[NO_STORE])
            draft = None
            build = lambda: blogpromote.build(n, garden, blog.posts(), garden.deny)
            try:
                if data.get("confirm") != "1":
                    draft = build()
                    blog_publisher.check_new(draft, None)
                    return self.send(200, gmodern.blog_promote_page(ctx, "", n, draft, draft.found), headers=[NO_STORE])
                sha, draft = blog_publisher.promote(build, str(data.get("digest") or ""))
                state.set_promoted(n.slug, draft.path, sha)
                return self.send(200, gmodern.blog_promote_page(ctx, "", n, draft, done=sha), headers=[NO_STORE])
            except blogpublish.Refused as no:
                return self.send(no.status, gmodern.blog_promote_page(ctx, "", n, draft, no.found, refused=no.message),
                                 headers=[NO_STORE])
            except (blog_mod.BlogError, OSError, subprocess.SubprocessError) as err:
                return self.send(502, gmodern.blog_promote_page(ctx, "", n, draft, refused=str(err)[:200]),
                                 headers=[NO_STORE])

        def same_origin(self):
            host = self.headers.get("Host", "")
            ref = self.headers.get("Origin") or self.headers.get("Referer") or ""
            return bool(host) and urlsplit(ref).netloc == host

        def nogon_signout(self):
            """POST /signout with NIWA_AUTH=nogon: same-origin only (the cookie rides along on any site's post). The
            helper ends the Nogon session and every id on it, this clears machiya_sso here, and the browser goes to
            the front door, which sends it to sign in. Dropped from the cache either way, even if the helper is down."""
            self.drain(self.content_length())
            if not signin.same_origin(self.headers, SECURE, ORIGINS):
                return self.send(403, "cross-site sign-out refused\n", "text/plain", headers=[NO_STORE])
            _, cookies = NOGON_AUTH.signout(self.headers)
            return self.reply(303, [NO_STORE, ("Location", "/")] + [("Set-Cookie", c) for c in cookies], b"")

        def cross_site_post(self):
            """A browser posting from another site (or another host of this tailnet): Sec-Fetch-Site says so, or its
            Origin isn't this site's. A caller that sends an Authorization or X-Access-Token header can't be a hostile
            page's form (a browser adds neither to another site's request), and a non-browser agent sends no Origin
            at all; both pass."""
            if self.headers.get("Authorization") or self.headers.get("X-Access-Token"):
                return False
            if (self.headers.get("Sec-Fetch-Site") or "").lower() in ("cross-site", "same-site"):
                return True
            return bool(self.headers.get("Origin")) and not self.same_origin()

        def do_POST(self):
            path = unquote(urlsplit(self.path).path)
            api = path.startswith("/api/")
            if path == "/signout" and NOGON_AUTH is not None:   # before the gate: it works while sign-in is down
                return self.nogon_signout()
            if path in SIGNIN_LIMITS and IDENTITY is not None:  # before the gate: sign-in, sign-out, pairing
                if not self.host_ok():
                    return self.refuse()
                body = self.signin_body(SIGNIN_LIMITS[path])
                if body is None:
                    return self.too_large(api)
                client = self.client_address[0] if self.client_address else ""
                if path == "/signin":
                    return self.reply(*signin.handle_post(IDENTITY, self.headers, body, client, ORIGINS))
                if path == "/signout":
                    return self.reply(*signin.handle_signout(IDENTITY, self.headers, ORIGINS))
                return self.reply(*signin.handle_pair(IDENTITY, self.headers, body, client))
            if not self.allowed():
                return self.refuse()
            if path in SIGNIN_LIMITS:       # no identity file: no such routes
                self.drain(self.content_length())
                return self.send_json(404, {"error": "not found"}) if api else \
                    self.send(404, "not found\n", "text/plain")
            if path in BLOG_WRITES and blog_publisher is None:     # no write key: no write path at all
                self.drain(self.content_length())
                return self.send(404, shell.not_found(self.ctx(), path))
            base = ""
            try:
                data = self.body()
                if not api and not self.same_origin():
                    raise WriteError(403, "cross-site form post refused")
                if api and self.cross_site_post():       # the login header rides along on any site's post (CSRF)
                    raise WriteError(403, "cross-site post refused")
                if IDENTITY is not None and self.who().principal.via == "session" and not self.same_origin():
                    raise WriteError(403, "cross-site post refused")       # a cookie rides along on any site's post
                if NOGON_AUTH is not None and self.hres().from_cookie and not self.same_origin():
                    raise WriteError(403, "cross-site post refused")       # so does the sign-in's, whoever's id is in it
                actor, agent = self.actor(), self.agent()
                by_browser = self.browser_owner()         # None without the Nogon sign-in
                program = by_browser is False or IDENTITY is not None and \
                    self.who().principal.via.startswith(("token:", "device:"))
                if agent.strip().lower() == "web" and (program or api and not self.same_origin()):
                    agent = "api"                         # a program that doesn't name itself is never "web"
                # The label the events record: "web" for the owner's form posts, as before; with an identity file
                # X-Agent still names the session that did it, and the power to do it comes from the grant (power). With the
                # Nogon sign-in the power is the owner's browser's alone.
                label = agent if IDENTITY is not None or by_browser is False else "web" if not api else agent
                power = self.may("publish") if IDENTITY is not None else by_browser
                if path in ("/dismiss", "/publish", "/meta") and power is False:
                    raise WriteError(403, "only the owner tends the garden (niwa publish)" if IDENTITY is not None else
                                     "only the owner tends the garden, signed in with a browser")
                if path in BLOG_WRITES and (power is False or not self.owner() or api):
                    raise WriteError(403, "only the owner publishes to the blog" + (
                        ", signed in with a browser" if by_browser is False else ""))
                if path in ("/api/suggest", "/api/garden/suggest"):
                    if not self.may("suggest"):
                        raise WriteError(403, "not allowed to suggest (niwa suggest)")
                    target = str(data.get("path") or data.get("note") or data.get("slug") or "").strip()
                    n = garden.get(target[:-3] if target.endswith(".md") else target)
                    if not n:
                        card = next((c for c in garden.konbini.cards_by_path().values() if c.get("slug") == target), None)
                        n = garden.get(card["path"][:-3]) if card else None
                    if not n:
                        raise WriteError(404, "no such note or card")
                    if n.published:
                        raise WriteError(409, "already in the garden")
                    self.send_json(201, writer.suggest(n.rel, data.get("reason", ""), actor, agent))
                elif path == "/dismiss":
                    rel = data.get("rel", "")
                    n = garden.get(rel[:-3] if rel.endswith(".md") else rel)
                    if not n:
                        raise WriteError(404, "no such note")
                    writer.dismiss(n.rel, actor, label, power)
                    self.send(302, "", "text/plain", headers=[("Location", base + "/queue")])
                elif path == "/publish":
                    rel = data.get("rel", "")
                    n = garden.get(rel[:-3] if rel.endswith(".md") else rel)
                    if not n:
                        raise WriteError(404, "no such note")
                    on = data.get("on") == "1"
                    hold = garden.hold_digest(n) if on else ""
                    # "Publish anyway" acknowledges the errors it showed (ack); any others found since show again
                    if on and (data.get("confirm") != "1" or hold and data.get("ack") != hold):
                        checks = [c for c in garden.check(n) if c[0] in ("error", "warn")]
                        if checks:
                            ctx = self.ctx()
                            return self.send(200, gmodern.note(ctx, base, garden, n, garden.konbini.cards_by_path(),
                                                               garden.check(n)))
                    writer.set_publish(n.rel, on, actor, label, power, ack=hold)
                    self.send(302, "", "text/plain", headers=[("Location", "%s/n/%s" % (base, quote(n.slug)))])
                elif path == "/blog/publish":
                    return self.blog_publish(data)
                elif path == "/blog/promote":
                    return self.blog_promote(data)
                elif path == "/meta":
                    rel = data.get("rel", "")
                    n = garden.get(rel[:-3] if rel.endswith(".md") else rel)
                    if not n:
                        raise WriteError(404, "no such note")
                    # only what the form sent: the Tend form sets the stage and leaves a note's confidence and pin as they are
                    writer.set_garden_meta(n.rel, {k: data[k] for k in ("growth", "confidence", "garden_pin") if k in data},
                                           actor, label, power)
                    self.send(302, "", "text/plain", headers=[("Location", "%s/n/%s" % (base, quote(n.slug)))])
                else:
                    raise WriteError(405, "no such write endpoint")
            except EditError as e:         # WriteError, and vaultkit's own (no frontmatter, invalid YAML)
                if api:
                    self.send_json(e.status, dict(error=e.message, **e.extra))
                else:
                    ctx = self.ctx()
                    self.send(e.status, shell.message(ctx, "Not Saved", e.message))

    return Handler


# -- the public garden ------------------------------------------------------------------------------------------------

class RateLimit:
    """At most `limit` requests per `window` seconds per key (the caller's address). Behind a proxy every visitor
    shares the proxy's address, so the limit is then the whole site's."""

    def __init__(self, limit, window, keys=10000):
        self.limit, self.window, self.keys = limit, window, keys
        self.hits, self.lock = {}, threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > self.keys:          # a flood of addresses: forget the idle ones
                self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > now - self.window}
            recent = [t for t in self.hits.get(key, ()) if t > now - self.window]
            if len(recent) >= self.limit:
                self.hits[key] = recent
                return False
            self.hits[key] = recent + [now]
            return True


SEARCH_LIMIT = RateLimit(60, 60)       # /search on the public garden: 60 a minute per address (live search types fast)
PUBLIC_CACHE = ("Cache-Control", "public, max-age=300")    # the feed, robots.txt
PAGE_CACHE = ("Cache-Control", "public, max-age=60")       # pages: an unpublished note leaves shared caches soon


def make_public_handler():
    """The public garden (NIWA_PUBLIC_PORT): the published notes, their tags, the public stream, their images and the
    feed, for anyone. An allow-list of GET routes and nothing else: no sign-in, settings, queue, API or write, no
    cookie read or set, no identity header trusted (Tailscale-User-Login, a proxy's, Authorization), and nothing from
    Konbini, Kura or Nogon: what gemini and gopher show, as web pages. Every absolute URL comes from NIWA_GARDEN_URL,
    never from Host."""
    class PublicHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "niwa"
        sys_version = ""
        timeout = 30

        def log_message(self, fmt, *args):
            sys.stderr.write("public - %s\n" % log_line(fmt, args))      # never the visitor's address or search terms

        def send(self, status, body, ctype="text/html", headers=()):
            if isinstance(body, str):
                body, ctype = body.encode("utf-8"), ctype + "; charset=utf-8"
            body, headers = gzipped(self.headers, body, ctype, headers)
            out = [("Content-Type", ctype), ("Content-Length", str(len(body)))]
            out += shell.house.security_headers() if ctype.startswith("text/html") else websafe.base_headers()
            if NOINDEX:
                out.append(("X-Robots-Tag", "noindex"))
            out += list(headers)
            try:
                out = safe_headers(out)
            except ValueError:
                return refuse_header(self)
            self.send_response(status)
            for k, v in out:
                self.send_header(k, v)
            self.end_headers()
            if isinstance(body, images.Copy):
                with body:
                    if self.command != "HEAD":
                        body.pour(self.wfile)
            elif self.command != "HEAD":
                self.wfile.write(body)

        def refuse_method(self):
            self.send(405, "method not allowed\n", "text/plain", headers=[("Allow", "GET, HEAD")])

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = refuse_method

        def do_HEAD(self):
            self.do_GET()

        def ctx(self):
            ctx = shell.prefs("")           # nobody's: the system theme, the standard text size
            ctx.public, ctx.prefs_url, ctx.who, ctx.banner = True, "", "", False
            return ctx

        def page(self, html, status=200):
            self.send(status, html, headers=[PAGE_CACHE])

        def not_found(self, ctx, path):
            self.send(404, shell.not_found(ctx, path), headers=[("Cache-Control", "public, max-age=60")])

        def do_GET(self):
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            if path == "/robots.txt":
                return self.send(200, "User-agent: *\n%s\n" % ("Disallow: /" if NOINDEX else "Allow: /"), "text/plain",
                                 headers=[PUBLIC_CACHE])
            if path.startswith("/static/") or path == "/favicon.ico":
                return self.send(*static_file("favicon.ico" if path == "/favicon.ico" else path[8:], query))
            if path == shell.FEED:
                return self.send(200, feed.rss(GARDEN_URL, "Niwa", gmodern.INTRO, feed.notes(garden, NO_STORE_DIRS)),
                                 "application/rss+xml", headers=[PUBLIC_CACHE])
            ctx = self.ctx()
            if path == "/":
                return self.page(gmodern.home(ctx, "", garden, {}, (query.get("type") or [""])[0]))
            if path == "/random":
                n = garden.random_note()
                return self.send(302, "", "text/plain", headers=[
                    ("Location", "/n/%s" % quote(n.slug) if n else "/"), ("Cache-Control", "no-store")])
            if path.startswith("/n/"):
                n = garden.get(path[3:])
                if not n or not n.published:        # unpublished, private or held back: not here, whatever it is
                    return self.not_found(ctx, path)
                if (query.get("preview") or [""])[0] == "1":
                    return self.send(200, json.dumps(garden.preview(n), indent=1), "application/json",
                                     headers=[PAGE_CACHE])
                return self.page(gmodern.note(ctx, "", garden, n, {}))
            if path.startswith("/t/"):
                return self.page(gmodern.tag_page(ctx, "", garden, path[3:], {}))
            if path == "/tags":
                return self.page(gmodern.tags_page(ctx, "", garden))
            if path == "/stream":       # garden events about published notes: no board, no Nogon (as on gemini)
                return self.page(gmodern.stream(ctx, "", garden, stream.build(garden, links=links, public=True)))
            if path == "/search":
                if not SEARCH_LIMIT.allow(self.client_address[0] if self.client_address else ""):
                    return self.send(429, shell.message(ctx, "Too Many Searches", "Try again in a minute."),
                                     headers=[("Retry-After", "60"), ("Cache-Control", "no-store")])
                return self.page(gmodern.search_page(ctx, "", garden, (query.get("q") or [""])[0]))
            if path.startswith("/a/"):
                return self.send(*asset_response(path, garden.public_asset_path(path[3:])))    # only a published note's
            return self.not_found(ctx, path)

    return PublicHandler


def footer_status():
    """The footer's status line: the synced commit, when, and how much is in the garden."""
    head, when = (sync.head() or "")[:7], ""
    if sync.last_pull:
        mins = int((time.time() - sync.last_pull) // 60)
        when = " just now" if mins < 1 else " %d min ago" % mins if mins < 120 else " %d h ago" % (mins // 60)
    stale = not sync.last_pull or time.time() - sync.last_pull > max(600, 5 * POLL)
    text = "synced %s%s · %d published" % (head or "?", when, len(garden.published()))
    if sync.error:
        text += " · " + sync.error
    return {"text": text, "state": "stale" if (stale or sync.error) else "ok"}


shell.STATUS = footer_status


def status(owner=False):
    """Open for monitoring. Only the owner sees where Konbini and Nogon are and what they answered."""
    garden.index()
    sync_status = dict(sync.status(), error=redact(sync.status().get("error")))
    if owner:
        konbini = garden.konbini.status()
        nogon_status = dict(nogon.status(), error=nogon.error or None) if nogon else "off"
    else:
        konbini = {"on": garden.konbini.enabled(), "ok": not garden.konbini.error}
        nogon_status = {"on": True, "ok": not nogon.error} if nogon else "off"
    return {"version": VERSION, "vaultkit": vk_verify.version().split(" - ")[0], "head": sync.head(),
            **({"skipped": garden.skipped} if owner else {}),          # {path: why}: notes the index left out or read in part
            "notes": len(garden.notes), "published": len(garden.published()), "sync": sync_status,
            "konbini": konbini, "nogon": nogon_status, "links": links.last_run, "ready": bool(garden.revision),
            "error": redact(sync.error) or None, "auth": AUTH,
            "blog": blog_status(owner) if blog is not None else "off"}


def blog_status(owner):
    """The blog's part of /api/status; the owner also sees whether Publish is on."""
    out = blog.status(owner)
    if owner:
        out["publish"] = blog_publisher is not None
        out["publish_state"] = blog_cards.status() if blog_cards is not None else "off"
    return out


class CappedHTTPServer(Capped, ThreadingHTTPServer):
    """The web listener: at most max_connections at once, none open longer than `lifetime` seconds."""
    max_connections = 64
    lifetime = 120


def serve(port, listener, bind=None, handler=None):
    server = CappedHTTPServer((bind or BIND, port), handler or make_handler(listener))
    server.daemon_threads = True
    server.serve_forever()


def main():
    for p in vk_verify.check():
        print("niwa: vaultkit drift: %s" % p, flush=True)
    garden.index()
    if NOGON_AUTH is not None:
        users = "Nogon users %s, sign-in at %s, fallback %s%s" % (
            ",".join(sorted(NOGON_AUTH.users)), NOGON_AUTH.signin, NOGON_AUTH.fallback,
            " (%s)" % ",".join(sorted(NOGON_AUTH.fallback_users)) if NOGON_AUTH.fallback == "tailscale" else "")
    elif IDENTITY is not None:
        users = "from %s (NIWA_AUTH=%s)" % (IDENTITY.path, AUTH)
    else:
        users = "anyone (NIWA_AUTH=open)" if AUTH == "open" else ",".join(sorted(USERS)) or "NOBODY (set NIWA_USERS)"
    print("niwa %s (vaultkit %s): %d notes, %d published; repo %s, subdir %r; konbini %s%s; nogon %s; users %s" % (
        VERSION, vk_verify.version().split(" - ")[0], len(garden.notes), len(garden.published()), REPO, SUBDIR,
        shell.BOARD_URL or "off", " (service token)" if garden.konbini.token else "", "on" if nogon else "off",
        users), flush=True)
    print("niwa: link archive %s; nogon save %s" % (ARCHIVE, "on" if NOGON_SAVE else "off"), flush=True)
    print("niwa: listening on %s: web %d, gemini 1965, gopher 7070%s" % (
        BIND, PORT, ("; settings from " + ENV_FILE) if ENV_FILE else ""), flush=True)
    if TRUSTED_PROXIES:
        print("niwa: identity headers only from %s" % ", ".join(str(n) for n in TRUSTED_PROXIES), flush=True)
    if AUTH == "open":
        print("niwa: WARNING: NIWA_AUTH=open: no identity check. Anyone who can reach %s:%d can read every note, "
              "publish and change the garden. Use it only on localhost or a trusted LAN." % (BIND, PORT), flush=True)
    if not HOST:
        print("niwa: WARNING: NIWA_HOST is not set: the gemini certificate and the gopher menus name localhost, and the "
              "footer has no Gemini or Gopher links. Set NIWA_HOST to the name people use to reach this machine.", flush=True)
    threading.Thread(target=sync.worker, daemon=True).start()
    threading.Thread(target=links.worker, daemon=True).start()
    line = blog_start_line()
    if line:
        print(line, flush=True)
    if blog is not None:
        threading.Thread(target=blog.worker, args=(POLL, blog_cards.refresh if blog_cards is not None else None),
                         daemon=True).start()
        threading.Thread(target=blog_link_worker, daemon=True).start()
    if PUBLIC_PORT:
        print("niwa: public garden on %s:%d as %s (published notes only; %s)" % (
            PUBLIC_BIND, PUBLIC_PORT, GARDEN_URL, "noindex" if NOINDEX else "indexable"), flush=True)
        threading.Thread(target=serve, args=(PUBLIC_PORT, "public", PUBLIC_BIND, make_public_handler()),
                         daemon=True).start()
    if garden.held:
        print("niwa: %d published note(s) held back by the scan until acknowledged on their page: %s" % (
            len(garden.held), ", ".join(map(for_log, sorted(garden.held)[:10]))), flush=True)
    smallweb.start(garden, None, DATA_DIR, SMALLWEB_HOST, BIND, GOPHER_PUBLIC_PORT)
    serve(PORT, "tailnet")


if __name__ == "__main__":
    main()
