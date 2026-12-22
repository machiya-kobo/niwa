"""niwa check: Niwa's pre-publish scan and link check on files, for a blog's prepare step (Machiya's
docs/contracts/blog.md).

    python3 app/niwa.py check [--no-network] [--env-file PATH] FILE...

Each FILE is Markdown (.md, .markdown) or an old post's .html. For each one it prints a line of JSON on stdout:

    {"file": "_drafts/example.md", "findings": [{"line": 12, "severity": "error", "rule": "tailnet-name", "message": "a tailnet name"}]}

It checks the whole file, front matter included:
  - the garden's pre-publish scan (garden.CHECKS): LAN and tailnet addresses, MAC addresses, key fingerprints and key IDs,
    tokens and private keys, tailnet names, Obsidian comments in a Markdown file (errors); a password or secret mentioned, email addresses, web addresses on a
    local network (warnings); and
    every NIWA_SCAN_DENY word (errors). A tailnet name is a warning in the garden and an error here: a blog post is public.
  - its links (unless --no-network): each external http(s) link is fetched, HEAD then GET, the way the garden's link
    check does it, never an inside address. A 404, 410 or 451 is a dead link; no answer, or another 4xx or 5xx, is a link
    that failed. Both are warnings. With NIWA_ARCHIVE=wayback set, each live link is also saved at the Wayback Machine
    (which sends the URL to archive.org); unset, nothing goes there.

Severities are "error" and "warning". A message names the rule, never the matched text: the output goes into approval
cards and agent messages. Exit codes: 0 clean or warnings only, 1 any error, 2 a usage error (a file that is missing
or can't be read included), 3 when it can't run (a package missing or too old, an env file that can't be read, anything
unexpected: one line on stderr). With 2 and 3 nothing is printed on stdout. It needs python3 with markdown and pyyaml,
as Niwa does, and no running Niwa.
"""
import concurrent.futures
import json
import os
import sys

FILE_TYPES = (".md", ".markdown", ".html")
PUBLIC_ERRORS = {"tailnet-name"}         # garden warnings that are errors in a public post
USAGE = ("usage: niwa check [--no-network] [--env-file PATH] FILE...  (Markdown or .html files)\n"
         "exit: 0 clean or warnings only, 1 an error found, 2 a usage error, 3 the check can't run")


def severity(garden_severity, rule):
    return "error" if garden_severity == "error" or rule in PUBLIC_ERRORS else "warning"


def scan(text, deny, markdown=True):
    import garden
    return [{"line": line, "severity": severity(sev, rule), "rule": rule, "message": message}
            for line, sev, rule, message in garden.scan_lines(text, deny, markdown)]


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


class Usage(Exception):
    """A usage error: exit 2."""


def main(argv, out=None, err=None):
    """Exit 0, 1 or 2 as the contract gives them, and 3 when the check can't run (a package missing or too old, an env
    file that can't be read, anything unexpected): one line on stderr, nothing on stdout, so a broken install never
    reads as a failed check."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        lines, failed = run(argv)
    except Usage as e:
        print("niwa check: %s\n%s" % (e, USAGE), file=err)
        return 2
    except Exception as e:
        text = " ".join(str(e).split()) or type(e).__name__
        print("niwa check: can't run: %s: %s" % (type(e).__name__, text[:300]), file=err)
        return 3
    for line in lines:                  # only once every file was read and checked
        print(line, file=out)
    return 1 if failed else 0


def run(argv):
    """([JSON line per file], whether any file has an error). Usage for a usage error; anything else it raises means
    the check couldn't run."""
    parsed = parse(argv)
    if isinstance(parsed, str):
        raise Usage(parsed)
    files, network, env_file = parsed
    from vaultkit import envfile
    try:
        if env_file:
            envfile.load(env_file)
        else:
            envfile.load_for("niwa", argv=[])         # NIWA_ENV_FILE, as the server reads it
    except (OSError, ValueError) as e:
        raise RuntimeError("env file: %s" % e) from e
    import garden
    deny = garden.deny_re(w.strip() for w in os.environ.get("NIWA_SCAN_DENY", "").split(","))
    texts = {}
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                texts[f] = fh.read()
        except OSError as e:
            raise Usage("%s: %s" % (f, e.strerror or e))
    wayback = (os.environ.get("NIWA_ARCHIVE") or "").strip().lower() == "wayback"
    results = check_links(texts.values(), wayback) if network else {}
    lines, failed = [], False
    for f in files:
        found = scan(texts[f], deny, not f.lower().endswith(".html")) + (link_findings(texts[f], results) if network else [])
        found.sort(key=lambda x: (x["line"], x["rule"]))
        failed = failed or any(x["severity"] == "error" for x in found)
        lines.append(json.dumps({"file": f, "findings": found}, ensure_ascii=False))
    return lines, failed


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main(sys.argv[1:]))
