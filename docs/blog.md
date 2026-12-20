# Your blog

[Back to the README](../README.md)

Niwa can check a blog's posts before they go out, with the same scan it runs on the garden.

## Check a post: `niwa check`

Run it from a plain checkout of Niwa, with Python 3 and the packages Niwa needs (`markdown`, `pyyaml`). No running Niwa, no vault:

```sh
python3 app/niwa.py check _drafts/folding-a-lantern.md
```

It takes Markdown files (`.md`, `.markdown`) and old posts' `.html`, and prints one line of JSON per file:

```json
{"file": "_drafts/folding-a-lantern.md", "findings": [{"line": 9, "severity": "error", "rule": "address", "message": "a LAN or tailnet address"}]}
```

A message names the rule and the line, never what matched, so you can paste the output anywhere. It exits 0 when every file is clean or has only warnings, 1 on any error, and 2 when it can't run (no files, an unknown option, a file that isn't there or isn't Markdown or `.html`).

What it checks, in the whole file, front matter included:

| Rule | Severity | Finds |
|---|---|---|
| `address` | error | a LAN or tailnet address (10/8, 192.168/16, 100.64/10, Tailscale's IPv6) |
| `mac-address` | error | a MAC address |
| `key-id` | error | a key fingerprint or key ID (40 or 16 hex digits) |
| `token` | error | a token or private key (Tailscale, GitHub, OpenAI-style, Slack, AWS, a PEM private key) |
| `tailnet-name` | error | a tailnet name (`*.ts.net`). The garden only warns: a blog post is public |
| `denied-word` | error | a word from `NIWA_SCAN_DENY` |
| `secret` | warning | a password or secret mentioned (`password:`, `api key=`) |
| `email` | warning | an email address |
| `dead-link` | warning | a link that answers 404, 410 or 451 |
| `link-failed` | warning | a link that doesn't answer, or answers another 4xx or 5xx |

The link check fetches each external link (HEAD, then GET) with `NIWA_LINKS_USER_AGENT`, and never an address inside your network (`NIWA_SKIP_HOSTS` adds names to skip). `--no-network` skips it, for tests and offline use. With `NIWA_ARCHIVE=wayback` set, each live link is also saved at the Wayback Machine, which sends its URL to archive.org; unset, nothing goes there.

Settings come from the environment, from `NIWA_ENV_FILE`, or from `--env-file PATH`.
