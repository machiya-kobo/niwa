"""niwa check: Niwa's pre-publish scan and link check on files, for a blog's prepare step (Machiya's
docs/contracts/blog.md).

    python3 app/niwa.py check [--no-network] [--env-file PATH] FILE...

Each FILE is Markdown (.md, .markdown) or an old post's .html. For each one it prints a line of JSON on stdout:

    {"file": "_drafts/example.md", "findings": [{"line": 12, "severity": "error", "rule": "tailnet-name", "message": "a tailnet name"}]}

It checks the whole file, front matter included:
  - the garden's pre-publish scan (garden.CHECKS): LAN and tailnet addresses, MAC addresses, key fingerprints and key IDs,
    tokens and private keys, tailnet names (errors); a password or secret mentioned, email addresses (warnings); and
    every NIWA_SCAN_DENY word (errors). A tailnet name is a warning in the garden and an error here: a blog post is public.
  - its links (unless --no-network): each external http(s) link is fetched, HEAD then GET, the way the garden's link
    check does it, never an inside address. A 404, 410 or 451 is a dead link; no answer, or another 4xx or 5xx, is a link
    that failed. Both are warnings. With NIWA_ARCHIVE=wayback set, each live link is also saved at the Wayback Machine
    (which sends the URL to archive.org); unset, nothing goes there.

Severities are "error" and "warning". A message names the rule, never the matched text: the output goes into approval
cards and agent messages. Exit codes: 0 clean or warnings only, 1 any error, 2 a usage error (nothing printed on
stdout). It needs python3 with markdown and pyyaml, as Niwa does, and no running Niwa.
"""
import concurrent.futures
import json
import os
import sys

FILE_TYPES = (".md", ".markdown", ".html")
PUBLIC_ERRORS = {"tailnet-name"}         # garden warnings that are errors in a public post
USAGE = "usage: niwa check [--no-network] [--env-file PATH] FILE...  (Markdown or .html files)"


def severity(garden_severity, rule):
    return "error" if garden_severity == "error" or rule in PUBLIC_ERRORS else "warning"


def scan(text, deny):
    import garden
    return [{"line": line, "severity": severity(sev, rule), "rule": rule, "message": message}
            for line, sev, rule, message in garden.scan_lines(text, deny)]


def link_status(url):
    """("live" | "dead" | "failed" | "inside", HTTP status or None)."""
    import links
    try:
        code = links.probe(url)
    except links.NotPublic:
        return "inside", None
    if code is not None and code < 400:
        return "live", code
    return ("dead" if code in links.DEAD_CODES else "failed"), code


def archive(url):
    """Save a live link at the Wayback Machine unless it has a snapshot from the past year (links.Links.archive's
    rule). Quietly does nothing when archive.org doesn't answer: archiving never fails a check."""
    import datetime
    import links
    backend = links.WaybackBackend()
    try:
        found = backend.lookup(url)
        if found and found[1] and (datetime.date.today() - datetime.date.fromisoformat(found[1][:10])).days <= 365:
            return
        backend.save(url)
    except Exception:
        pass


def check_links(texts, wayback):
    """{url: (state, code)} for every external link in the texts, fetched eight at a time."""
    import links
    urls = sorted({u for text in texts for u in links.extract(text)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(urls, pool.map(link_status, urls)))
        if wayback:
            list(pool.map(archive, [u for u, (state, _) in results.items() if state == "live"]))
    return results


def link_findings(text, results):
    import links
    out = []
    for url in links.extract(text):
        state, code = results.get(url, ("inside", None))
        if state not in ("dead", "failed"):
            continue
        at = text.find(url)
        what = ("HTTP %d" % code) if code else "no answer"
        out.append({"line": text.count("\n", 0, at) + 1 if at >= 0 else 0, "severity": "warning",
                    "rule": "dead-link" if state == "dead" else "link-failed",
                    "message": "a dead link (%s)" % what if state == "dead" else "a link that failed (%s)" % what})
    return out


def parse(argv):
    """(files, network, env_file) or a usage error as a string."""
    files, network, env_file, i = [], True, "", 0
    while i < len(argv):
        a = argv[i]
        if a == "--no-network":
            network = False
        elif a == "--env-file" and i + 1 < len(argv):
            env_file, i = argv[i + 1], i + 1
        elif a.startswith("--env-file="):
            env_file = a.split("=", 1)[1]
        elif a == "--":
            files += argv[i + 1:]
            break
        elif a.startswith("-"):
            return "unknown option %s" % a
        else:
            files.append(a)
        i += 1
    if not files:
        return "no files given"
    for f in files:
        if not f.lower().endswith(FILE_TYPES):
            return "%s: not a Markdown or .html file" % f
        if not os.path.isfile(f):
            return "%s: no such file" % f
    return files, network, env_file


def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    parsed = parse(argv)
    if isinstance(parsed, str):
        print("niwa check: %s\n%s" % (parsed, USAGE), file=err)
        return 2
    files, network, env_file = parsed
    from vaultkit import envfile
    try:
        if env_file:
            envfile.load(env_file)
        else:
            envfile.load_for("niwa", argv=[])         # NIWA_ENV_FILE, as the server reads it
    except (OSError, ValueError) as e:
        print("niwa check: env file: %s" % e, file=err)
        return 2
    import garden
    deny = garden.deny_re(w.strip() for w in os.environ.get("NIWA_SCAN_DENY", "").split(","))
    texts = {}
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                texts[f] = fh.read()
        except OSError as e:
            print("niwa check: %s: %s" % (f, e.strerror or e), file=err)
            return 2
    wayback = (os.environ.get("NIWA_ARCHIVE") or "").strip().lower() == "wayback"
    results = check_links(texts.values(), wayback) if network else {}
    failed = False
    for f in files:
        found = scan(texts[f], deny) + (link_findings(texts[f], results) if network else [])
        found.sort(key=lambda x: (x["line"], x["rule"]))
        failed = failed or any(x["severity"] == "error" for x in found)
        print(json.dumps({"file": f, "findings": found}, ensure_ascii=False), file=out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main(sys.argv[1:]))
