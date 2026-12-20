# Your blog

[Back to the README](../README.md)

Niwa can show your blog's drafts and posts on its desk, and check them before they go out with the same scan it runs on the garden. The blog is a Jekyll site whose repository is also an Obsidian vault: drafts in `_drafts/`, posts in `_posts/`, a `main` branch you write on and a `publish` branch the public host serves ([the format](https://github.com/machiya-kobo/machiya/blob/main/docs/contracts/blog.md)).

## See your posts: the Blog tab

Set `NIWA_BLOG_REPO_URL` (and a deploy key, `NIWA_BLOG_SSH_KEY_FILE`; [settings](settings.md#your-blog)) and the desk gets a Blog tab. Niwa fetches `main` and `publish` as often as it pulls the vault, and lists:

- **Waiting for Approval:** posts in `_posts/` at `published: false` that the public host doesn't have yet.
- **Unpublishing:** posts at `published: false` that are still on `publish`. The next publish removes them.
- **Ready:** drafts you set to `published: true`. The blog's prepare step makes each one a post next.
- **Drafts:** everything else in `_drafts/`.
- **Live:** the 20 most recent posts.

Each row has the title, date, category and tags, a Preview button when `NIWA_BLOG_PREVIEW_URL` is set (that address plus `/blog/YYYY/<slug>/`; a draft's slug is its `slug:`, else the one prepare would make from its title), and what the check found: the scan below and dead links. Live posts show dead links only. Niwa checks the links once a week, as it does the garden's, and never sends them to archive.org.

With its own key, the blog clone checks the host's key the way the vault clone does: against `UserKnownHostsFile` (and `StrictHostKeyChecking`) from `GIT_SSH_COMMAND`, or against the file in `NIWA_BLOG_SSH_KNOWN_HOSTS`. Niwa never turns host key checking off. When a fetch fails, the Blog tab and `/api/status` show the line of ssh's or git's output that says why, such as `Host key verification failed.` or `Permission denied (publickey).`

Niwa only reads the blog. It never commits, pushes or edits a post. Templates (`_templates/`), sync-conflict copies (`… (phone conflict …).md`) and pages are left out. The public garden, Gemini and Gopher never show anything from the blog.

## Check a post: `niwa check`

Run it from a plain checkout of Niwa, with Python 3 and the packages Niwa needs (`markdown`, `pyyaml`). No running Niwa, no vault:

```sh
python3 app/niwa.py check _drafts/folding-a-lantern.md
```

It takes Markdown files (`.md`, `.markdown`) and old posts' `.html`, and prints one line of JSON per file:

```json
{"file": "_drafts/folding-a-lantern.md", "findings": [{"line": 9, "severity": "error", "rule": "address", "message": "a LAN or tailnet address"}]}
```

A message names the rule and the line, never what matched, so you can paste the output anywhere. It exits 0 when every file is clean or has only warnings, 1 on any error, 2 on a usage error (no files, an unknown option, a file that isn't there, can't be read or isn't Markdown or `.html`), and 3 when the check itself can't run (a package missing or too old, an env file that can't be read, anything unexpected), with one line on stderr. On 2 and 3 nothing is printed on stdout, so a broken install never reads as a failed check.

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
