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

Each row has the title, date, category and tags, a Preview button when `NIWA_BLOG_PREVIEW_URL` is set (that address plus the post's address: its `permalink:` when it has one, else `/blog/YYYY/<slug>/`; a draft's slug is its `slug:`, else the one prepare would make from its title), and what the check found: the scan below and dead links. Live posts show dead links only. Niwa checks the links once a week, as it does the garden's, and never sends them to archive.org.

Held and unpublishing rows also show where their publish approval is: Waiting for Approval, Approved, Declined, Expired or Published, with the time it was asked or answered. Niwa reads that from the blog host's `_preview/publish.json` beside the preview (or `NIWA_BLOG_PUBLISH_STATE_URL`) after each fetch of the blog, never while drawing the page, and only shows it: it never acts on an approval. When the file is missing or Niwa can't read it, the rows show nothing more, and `/api/status` says why in the blog's `publish_state`.

With its own key, the blog clone checks the host's key the way the vault clone does: against `UserKnownHostsFile` (and `StrictHostKeyChecking`) from `GIT_SSH_COMMAND`, or against the file in `NIWA_BLOG_SSH_KNOWN_HOSTS`. Niwa never turns host key checking off. When a fetch fails, the Blog tab and `/api/status` show the line of ssh's or git's output that says why, such as `Host key verification failed.` or `Permission denied (publickey).`

Niwa only reads the blog, unless you give it a write key (below). It never edits a post's body and never pushes to `publish` or to the blog's public host. Templates (`_templates/`), sync-conflict copies (`… (phone conflict …).md`) and pages are left out. The public garden, Gemini and Gopher never show anything from the blog.

## Your posts in the Stream

Your own Stream also has the blog: each live post on its date, from its file name, as "posted to the blog", with its title and description. Each post waiting for its publish approval is there on its date too, the one the blog's prepare step gave it, as "waiting for approval". Drafts and posts being withdrawn aren't. In an older week the summary counts them.

A live post's title links to the public blog when `NIWA_BLOG_PUBLIC_URL` is set: that address plus the post's address (its `permalink:`, else `/blog/YYYY/<slug>/`) ([settings](settings.md#your-blog)). Without it, and for a post that isn't live yet, the title links to its preview (`NIWA_BLOG_PREVIEW_URL`); without either, there's no link. Niwa works these entries out from the blog clone it already fetched: drawing the Stream adds no fetch.

Only your own pages show them. The public garden's Stream, Gemini, Gopher and the feed never show anything from the blog.

## Links between the garden and the blog

Niwa also shows where your notes and your posts link each other, on your own pages:

- **Cited in the Blog**, on a note's page next to Linked From: the live posts that link the note. A post links a note when it has a link to the note's public garden page (`NIWA_GARDEN_URL` plus `/n/<note>`) or its Kura page (`NIWA_KURA_URL` plus `/n/<note>`), or a `[[wikilink]]` that finds the note the way the garden's own wikilinks do. Each post's title links as it does in the Stream.
- **Linked from the garden**, on a post's row on the Blog tab: the published notes that link the post. A note links a post when it has a link that starts with `NIWA_BLOG_PUBLIC_URL` or `NIWA_BLOG_PREVIEW_URL` and goes on with one of the post's addresses: its `permalink:` (else `/blog/YYYY/<slug>/`) or an old URL in its `redirect_from`, with or without the trailing `/`. Each note's title links to its page on the desk.

Niwa works these out from what it already has, the blog clone's `main` and `publish` and the garden's notes, and again when either changes. It fetches nothing more for them and writes nothing.

The public garden's note pages don't show them. Showing them to visitors is a choice you can make later.

## Publish a draft

Give Niwa a second deploy key, one that may push to the blog, in `NIWA_BLOG_WRITE_KEY_FILE` ([settings](settings.md#your-blog)), and each draft on the Blog tab gets a Publish button. Ready, held, unpublishing and live posts don't.

Press it and Niwa shows what the check found in that draft. Press Publish again to confirm, and Niwa makes one change: the draft's `published` set to `true`. If the front matter has a `published` line, only that line changes; if not, Niwa adds `published: true` as the front matter's last line. The body and every other byte stay as they were, line endings included. It's one commit on `main`, by `NIWA_GIT_NAME` and `NIWA_GIT_EMAIL`, with the message `niwa: publish _drafts/<name>.md`, pushed to `main` and nowhere else, never forced. The draft is then ready: the blog's prepare step makes it a post, held for its publish approval, and its release step takes it live. Niwa runs none of those.

Niwa refuses, and writes nothing, when:

- the check finds an error (the blog's prepare step would block it anyway). Warnings show on the confirmation and don't stop it;
- the draft changed, moved or was removed since the page showed it, or isn't a draft any more;
- its front matter has no room for a one-line change (no front matter, or two `published` lines).

If you or your phone pushed to `main` in the meantime, Niwa fetches the new `main`, reads the draft again and, if it is the same, tries again, up to three times. Each publish is one line in Niwa's log, with the draft's path and the new commit.

Niwa builds the commit with git's plumbing in a temporary index and object directory, so its read clone stays exactly as it was. Only the owner can press it: the same sign-in and same-site form post as the garden's Publish.

## Promote a note to a post

With the same write key, a note that is in the garden gets a Promote to post button in its Tend section on the desk. It turns the note into a new draft on the blog.

Press it and Niwa shows the files it would add and the draft's text, line by line, with what the check found. Press Promote to post again to confirm, and Niwa adds them to `main` in one commit, `niwa: new draft _drafts/<slug>.md`, pushed the same way as Publish:

- `_drafts/<slug>.md`, the slug made from the note's title the way the blog's prepare step makes it;
- each image the draft shows, as `_attachments/<file>`.

The draft holds only what the garden publishes of the note: its Garden section, and Updates if there are any. Niwa writes it the way a draft from your phone looks:

- **Front matter:** `title`, `description` (the note's `summary`), an empty `category`, `tags` on one line, and `published: false`. Only lowercase tags made of letters, digits and dashes come along, so `topic/paper` doesn't. Prepare sets the date, slug and layout, and nothing in the draft names the note.
- **Links:** a `[[wikilink]]` that names a live post on the blog, by its title, its file name or its slug, becomes `[[<post file name>|<post title>]]`, such as `[[2026-12-16-choosing-washi|Choosing washi]]`: the form Obsidian writes and prepare turns into a link. Every other wikilink becomes its text: the garden is on your tailnet, and the blog refuses tailnet names.
- **Images:** each becomes `![[file|alt]]`, with the note's alt text, or the file's name in plain words. Niwa copies only the picture (0.26.0): the place, camera and time a phone writes into a photo, comments, thumbnails, and a motion clip after the picture don't come along, nor do the name and the serial number of your display, which a screenshot can carry in its color profile (0.26.2). The pixels and the colors stay as they are, and so does which way up the photo is. When a photo's file holds a second picture, such as an HDR gain map, that one isn't copied, and the confirmation names the photo (`dropped-picture`, a warning). An SVG keeps its drawing and loses metadata, comments, scripts and its editor's data, and the check reads the text in it. Your vault's file doesn't change. Prepare then moves the image into `assets/`.
- **HTML:** what the note's web page doesn't show doesn't come along: HTML comments, scripts, styles, forms, link definitions nothing uses. Other HTML stays, attributes included, with a warning on the confirmation: the blog keeps it as it is.
- **The title:** a first line that is the note's title as a `#` heading is left out. The post's title is its heading.

Fill in its category, then publish it from the Blog tab.

The check also warns about kramdown's own commands outside code (0.26.0), such as `{::comment}` and `{: .class}`: the garden shows them as text, and the blog would act on them and may hide what follows.

Niwa refuses, and writes nothing, when:

- the check finds an error in the draft or in a file name. A tailnet name counts, as it does for a blog post, even though the garden only warned about it;
- the draft has Liquid in it (`{%` or `{{`), in a code block too: Jekyll would run it. Reword it in the note, or write that part in the draft yourself;
- the blog already has any of the files, compared without regard to case (your phone's Obsidian would treat `Washi-paper.md` and `washi-paper.md` as one file). Niwa never changes or removes a file there;
- the note or the blog changed since the confirmation, so the draft would differ from what you saw;
- the note isn't in the garden, or shows an image the garden doesn't have;
- an image is over 20 MB, all of them together are, or two of them have the same name but for its case (`A.png` and `a.png` are one file on your phone);
- the title is too long for a file name (over 200 bytes);
- Niwa can't read an image to its end, so it can't tell what is hidden in it. Export it again as PNG, JPEG, GIF, WebP or a plain SVG.

If someone pushed to `main` in the meantime, Niwa fetches it, builds the draft again and, if it is the same and its files are still new, tries again, up to three times.

Niwa remembers which note became which draft in its own database (`NIWA_DB`), never in the vault or the blog. The note's page then says **Draft in the blog**, linked to its row on the Blog tab, while the draft is on `main`. When the blog's prepare step removes the draft and adds its post in one commit, the page says **Became a blog post**, linked to the post as the Stream links it. Niwa works that out from the history of the blog clone it already fetches. If the draft is removed some other way, the button comes back.

The public garden, Gemini, Gopher and the feed show none of this.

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
| `address` | error | a LAN or tailnet address (10/8, 172.16/12, 192.168/16, 169.254/16, 100.64/10, Tailscale's IPv6) |
| `mac-address` | error | a MAC address |
| `key-id` | error | a key fingerprint or key ID (40 or 16 hex digits) |
| `token` | error | a token or private key (Tailscale, GitHub, GitLab, OpenAI, Anthropic, Slack, AWS, Machiya's own, a JWT, a PEM private key) |
| `tailnet-name` | error | a tailnet name (`*.ts.net`). The garden only warns: a blog post is public |
| `denied-word` | error | a word from `NIWA_SCAN_DENY` |
| `obsidian-comment` | error | an Obsidian comment (`%% like this %%`) in a Markdown file, outside code: the blog would show it |
| `secret` | warning | a password or secret mentioned (`password:`, `api key=`) |
| `email` | warning | an email address |
| `local-name` | warning | a web address only your own network knows (`http://` and one word, or a name in `.local`, `.lan`, `.internal` or `.home.arpa`) |
| `dead-link` | warning | a link that answers 404, 410 or 451 |
| `link-failed` | warning | a link that doesn't answer, or answers another 4xx or 5xx |

The check also reads the text the way a reader sees it (0.26.0), so an address split by bold, by `&#46;` or by a character of no width counts too.

The link check fetches each external link (HEAD, then GET) with `NIWA_LINKS_USER_AGENT`, and never an address inside your network (`NIWA_SKIP_HOSTS` adds names to skip). `--no-network` skips it, for tests and offline use. With `NIWA_ARCHIVE=wayback` set, each live link is also saved at the Wayback Machine, which sends its URL to archive.org; unset, nothing goes there.

Settings come from the environment, from `NIWA_ENV_FILE`, or from `--env-file PATH`.
