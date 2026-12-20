"""Each held post's publish-card state, as the blog's host publishes it (Machiya's docs/contracts/blog.md, "Publish-card
state"): `<NIWA_BLOG_PREVIEW_URL>/_preview/publish.json`, or NIWA_BLOG_PUBLISH_STATE_URL.

    {"posts": {"_posts/2026/2026-12-18-example.md": {"state": "pending", "approval": "<id>",
               "asked": "2026-12-18T20:00:00Z", "answered": null}}}

Fetched in the background after each blog fetch (BlogRepo.worker's after), with a short timeout, never during a page
request. Shown only: Niwa never acts on it. A missing file, an answer that isn't 200, bad JSON, an unknown state or a
missing post means nothing to show, and one line in the owner's /api/status says why.
"""
import datetime
import json
import time
import urllib.error
import urllib.request

LABELS = {"pending": "Waiting for Approval", "approved": "Approved", "declined": "Declined", "expired": "Expired",
          "published": "Published"}
TIMEOUT = 5             # seconds
MAX_BYTES = 1 << 20


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):     # a redirect is an answer that isn't 200
        return None


def when(value):
    """An ISO 8601 time as an aware UTC datetime, or None when it is null or doesn't parse."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        t = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(datetime.timezone.utc) if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def parse(data):
    """{post path: {"state", "asked", "answered"}} from publish.json's bytes, keeping only known states. Raises
    ValueError when it isn't the contract's shape."""
    doc = json.loads(data.decode("utf-8"))
    posts = doc.get("posts") if isinstance(doc, dict) else None
    if not isinstance(posts, dict):
        raise ValueError("no posts object")
    out = {}
    for path, card in posts.items():
        if isinstance(path, str) and isinstance(card, dict) and card.get("state") in LABELS:
            out[path] = {"state": card["state"], "asked": when(card.get("asked")), "answered": when(card.get("answered"))}
    return out


class PublishState:
    """The last publish.json Niwa fetched: get(path) for a row, status() for the owner."""

    def __init__(self, url):
        self.url = url
        self.cards = {}
        self.line = "not fetched yet"
        self.last_fetch = 0.0

    def refresh(self):
        """Fetch and read publish.json. Never raises: anything wrong leaves nothing to show and says why in line."""
        try:
            opener = urllib.request.build_opener(NoRedirect)
            req = urllib.request.Request(self.url, headers={"Accept": "application/json", "User-Agent": "niwa"})
            with opener.open(req, timeout=TIMEOUT) as resp:
                if resp.status != 200:
                    raise urllib.error.HTTPError(self.url, resp.status, "", resp.headers, None)
                data = resp.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("over %d KiB" % (MAX_BYTES >> 10))
            cards = parse(data)
        except urllib.error.HTTPError as err:
            return self.fail("HTTP %d" % err.code)
        except (urllib.error.URLError, OSError) as err:
            return self.fail("unreachable (%s)" % str(getattr(err, "reason", err))[:80])
        except (ValueError, UnicodeDecodeError) as err:
            return self.fail("not the contract's JSON (%s)" % str(err)[:80])
        self.cards, self.last_fetch = cards, time.time()
        self.line = "%d post%s" % (len(cards), "" if len(cards) == 1 else "s")

    def fail(self, why):
        line = "publish.json: %s" % why
        if line != self.line:                   # once, not at every poll
            print("niwa: blog: %s" % line, flush=True)
        self.cards, self.last_fetch, self.line = {}, time.time(), line

    def get(self, path):
        return self.cards.get(path)

    def status(self):
        return self.line
