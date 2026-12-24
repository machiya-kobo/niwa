# Changelog

Niwa follows [SemVer](https://semver.org). Before 1.0, a new feature, a changed default or setting, or a changed API
field is a minor bump, and a fix or wording change is a patch. Settings are listed in the README.

## 0.26.4

Buttons that seemed to do nothing. Nothing to set.

- **Publish says at the top why it stopped.** When the check finds something, the note's page starts with "Not published yet: 1 warning", each finding, and the button that goes on. They were at the end of the note, off a phone's screen. Review opens the same page. What the check looks for, and what you have to accept, hasn't changed.
- **Without a connection, a button says so.** On a saved copy, Save, Unpublish and the other buttons that need the server are off and say "Needs a connection", and the Offline line has Try Again. Sign Out stays on: without a connection it still clears the pages kept on this device, and says so. If the connection drops while a page is open, a press leaves the page as it is, with what you typed, and says it may not have gone through. An installed app showed the browser's error page, with no way back.
- **Escape in the Rooms menu keeps your place on the keyboard.** It goes back to the button that opened the menu. Before, the next Tab started at the top of the page.
- vaultkit 0.44.3 → 0.44.4. After the update, an open page shows "New Version · Reload" once.
- The base image is pinned to its current digest.

## 0.26.3

Small fixes on a phone. Nothing to set.

- **Offline, the app leads to the garden.** The installed app opens on the Desk, which isn't kept on the device, so without a connection it showed "Offline" and no way on. That page has an Open the Garden button now. Niwa keeps the garden's page on the device ahead of time, also when you have never opened it, and Sign Out and Clear Offline Copies remove it like the others.
- **Settings no longer zooms the page.** Its pickers and text fields are 16px on a touch screen: iOS zooms in on anything smaller.
- **The Rooms menu has room for a finger.** Its rows are 44px high, Sign Out stands apart from Settings, and the menu scrolls when the screen is too low for it, as on a phone on its side.
- vaultkit 0.44.2 → 0.44.3. After the update, an open page shows "New Version · Reload" once.

## 0.26.2

Screenshots. Nothing to set.

- **Your display's serial number and name no longer leave with a picture.** A screenshot, above all one from a Mac, can carry the color profile of the display it was made on, with the display's name, its serial number and the day it was made. Until now Niwa published that profile whole. It keeps only what the colors need now, on the web, the public garden, Gemini and Gopher, in a draft you promote, and for the images inside an SVG. The colors stay the same, and so does your vault's file ([images](https://github.com/machiya-kobo/niwa/blob/main/docs/writing.md#images)).
- **A damaged color profile is left out** and the picture stays. Browsers ignore one too.
- **The addresses of these images changed** (`?v=…` at the end), so a browser or a proxy fetches the new copy. One that kept an old copy can still answer the old address for up to a day: clear the cache in front of your public garden after the update. A draft you promoted before keeps the image it was given.

## 0.26.1

Pages you read offline. Nothing to set.

- **A slow connection no longer shows "Offline".** A page you hadn't opened before showed the offline page when it took longer than 2.5 seconds, as when a phone's VPN is waking up. Niwa waits for it now, and says "Offline" only when the connection fails.
- **A note that is no longer published doesn't stay readable offline.** Once its address has answered "Not Found", the copy on that device goes.
- **Try Again** on the offline page opens the page you asked for. It went to the home page.
- vaultkit 0.44.1 → 0.44.2. After the update, an open page shows "New Version · Reload" once.

## 0.26.0

The second half of the security review: images, and what happens when something goes wrong. Nothing to set. A note may be held back for a new reason: the scan finds more, and Niwa is stricter about where a Garden section ends. Its page says why.

- **Images leave your vault without their hidden data,** on the web, the public garden, Gemini and Gopher, and in a draft you promote. Until now a published photo still held the place, camera and time your phone wrote into it. Those stay in your vault now, and so do comments, thumbnails and a motion clip after the picture. The pixels, the colors and which way up it is don't change, and neither does your vault's file. An SVG keeps its drawing and loses metadata, scripts and its editor's data ([images](https://github.com/machiya-kobo/niwa/blob/main/docs/writing.md#images)).
- **An image Niwa can't clean isn't shown to anyone:** a damaged file, an SVG with HTML inside, or one over 20 MB (2 MB for an SVG). The note stays published without it, and its page tells you which file and why. Promote refuses it.
- **Image addresses changed** (`?v=…` at the end), so a browser or a proxy fetches the new copy. One that kept an old copy can still answer the old address for up to a day: clear the cache in front of your public garden after the update.
- **The Garden section ends at every heading Obsidian shows.** Niwa missed some: an underlined one below a line that starts with `<`, `|` or `[name]:`, one after a code block that a list ends early, and one after code marks inside `<pre>` or an HTML comment. It then published what follows. Niwa now reads a note's blocks as CommonMark does and compares the headings with its own page. When the two could end the section in different places, it holds the note and says which line to fix. A note publishes whole only when no line outside code reads as a Garden heading, inside HTML and right under it too ([writing for the garden](https://github.com/machiya-kobo/niwa/blob/main/docs/writing.md#publish-part-of-a-note)).
- **An Unpublish stays done.** When a change made elsewhere at the same time undoes it, or the note was moved, Niwa unpublishes it again before anyone sees it. When it can't, your desk and the note's page say the note is still public, and why.
- **The scan knows more:** tokens from Anthropic, GitLab, more of GitHub, OpenAI and Slack, Machiya's own, JWTs, and addresses in 172.16/12 and 169.254/16. A value split by bold, `&#46;` or a character of no width counts too. It also reads the text in an SVG a note shows, and names the file. One new warning, in `niwa check` as well: a web address on a local network (`local-name`).
- **An unused link definition stays off every channel** in a list or a quote too (`- [name]: address`). It still reached Gemini, Gopher, search and the feed.
- **Promote warns about kramdown's commands** outside code, such as `{::comment}` and `{: .class}`: the garden shows them as text, and the blog would act on them.
- **Images take little memory.** Niwa cleans one at a time and keeps the copies on disk, in `niwa-images` next to `NIWA_DB`: up to 200 MB, made again when it starts. A container with 192 MB has room for the biggest image it accepts.
- **Promote says when a photo holds a second picture** that it doesn't copy, such as the HDR gain map of a phone's photo.
- **Promote also refuses** images over 20 MB together, two images whose names differ only by case, and a title too long for a file name.
- **An Obsidian comment holds the note.** `%% like this %%`, on one line or many, used to show on the page and everywhere else, though Obsidian hides it. The scan now finds one in the part you publish (`obsidian-comment`, in `niwa check` too), and Promote refuses it. If you publish the note anyway, the comment stays off every channel. A `%%` in code or in a web address is text.
- **Links and images in code stay as you wrote them** (`[[ like this ]]`), on every channel. An image named only in code isn't served.
- **Linked From and Nearby** leave out a link inside a comment.
- **Odd input gets an answer:** a JSON body that isn't an object gets a 400, and a malformed line in an events file is skipped. Both used to break the page.
- **One bad note never stops the garden.** A note with a date that doesn't exist, a huge one or a file name that isn't UTF-8 is left out, or shown without its front matter, and the rest stays up. Your `/api/status` lists them under `skipped`.
- **A cookie always needs your own page** (`NIWA_AUTH=nogon`). Every write that arrives with a sign-in cookie must come from Niwa's own pages, also when the cookie holds an app's session. While sign-in is down, only a browser gets in through the Tailscale login; a token gets a 503. A token that may only read gets a 403 when it saves settings.
- **Publish works on a note with a quoted key** (`"publish": false`).
- vaultkit 0.43.1 → 0.44.1, for `markdown` 3.11 to 3.11.4.
- **A file name stays on one log line,** whatever characters are in it.
- **Git:** the push to the blog reads no `~/.gitconfig` or system git config, and the vault's first clone checks out a symlink as a plain file, as later pulls did.

## 0.25.1

Fixes from a security review of what Niwa publishes and writes. Nothing to set. Three things you may notice: a note you published "anyway" is held back until you accept it once more, a few notes may be held for a new reason (their page says which line), and with the Nogon sign-in a token can't publish any more.

- **Only your browser publishes** (`NIWA_AUTH=nogon`). Publishing, tending, dismissing, and the blog's Publish and Promote need your sign-in in a browser, or the Tailscale login it falls back to. A token or an app signed in to your account gets 403 there. It still reads, suggests and gets the full `/api/status`.
- **Events say who acted.** One made with a token, a suggestion included, names the program by its `X-Agent`, or says `api`. It never says `web`, with an identity file's tokens too.
- **"Publish anyway" covers exactly what you saw.** It now remembers the whole lines the errors are on (a whole private key) and how many there are, so another secret in the same place holds the note again. **Acknowledgements from before 0.25.1 lapse:** those notes leave the garden until you press Publish on their page again.
- **The scan reads the title, the summary and the tags** the garden publishes, not only the body.
- **The Garden section ends where you see it end.** Code blocks close as CommonMark closes them, so one that shows another fence can't hide the heading after it, and an underlined or slightly indented heading ends the section too. When something only looks like a Garden heading (indented, underlined, in bold), or a code block never closes in a note that has one, Niwa holds the note and says which line to fix. It used to publish the whole note. A note with no Garden heading still publishes whole ([writing for the garden](https://github.com/machiya-kobo/niwa/blob/main/docs/writing.md#publish-part-of-a-note)).
- **What a note's page doesn't show stays off every channel.** HTML comments, scripts, forms and unused link definitions no longer reach Gemini, Gopher, search, the feed, the Stream or a promoted draft. Gemini and Gopher show the text of other HTML without its tags.
- **Promote to post refuses Liquid** (`{%` or `{{`, in code too): the garden shows it as text and Jekyll would run it. HTML that stays in the draft gets a warning.
- **An edit that didn't take is never "done".** Niwa reads its front matter edit back before it writes it. With two `publish` lines, a quoted key or anything else it can't change cleanly, it writes nothing and says what to fix. A note that isn't UTF-8 gets an answer too, and can be unpublished.
- **Line ends stay as they were**: publishing a note written with CRLF changes one line, not all of them.
- **A promoted draft with a Japanese name** is followed to its post like any other.

## 0.25.0

Niwa turns a garden note into a blog draft: step 4 of making it the blog's desk. It only adds files, and only when you press twice.

- **Promote to post**, on a published note's page, with the write key (`NIWA_BLOG_WRITE_KEY_FILE`). It shows the files and the draft's text, line by line, with what the check found. Press it again and Niwa adds them to the blog's `main` in one commit: `_drafts/<slug>.md`, the slug made from the title as prepare makes it, and each image the draft shows in `_attachments/`.
- **The draft is what the garden publishes**, in the blog's format: the Garden section and Updates; `title`, `description` from the note's summary, an empty `category`, plain lowercase `tags` and `published: false`. A `[[wikilink]]` to a live post (by its title, file name or slug) becomes `[[<post file name>|<post title>]]`, which prepare resolves; every other becomes its text. Images become `![[file|alt]]` with alt text. Nothing in it names the note.
- **It refuses and writes nothing** when the check finds an error in the draft or a file name (a tailnet name counts), when the blog already has any of the files (case ignored), or when the note or the blog changed since the confirmation. If someone pushed to `main` first, it builds the draft again on the new `main` and tries again, up to three times. Niwa never changes or removes a file in the blog.
- **Draft in the blog** and **Became a blog post** on the note's page. Niwa remembers which note became which draft in its own database, never in the vault or the blog, and follows the draft to its post through the history of the blog clone it already fetches. No new fetch.
- **A post's address** is its `permalink:` when it has one, and a garden link to any of its `redirect_from` URLs counts as a link to it, with or without the trailing slash.
- The public garden, Gemini, Gopher and the feed show none of it. Without the write key there's no button, and `POST /blog/promote` answers 404.

## 0.24.0

Niwa shows the blog beside the garden: step 3 of making it the blog's desk. It only reads, and it shows all of this on your own pages only.

- **Your blog's posts in the Stream.** Each live post shows on its date, from its file name, as "posted to the blog", with its title and description. Each post waiting for its publish approval shows on its date as "waiting for approval". Older weeks count both in their summary. Drafts and posts being withdrawn don't show.
- **Links to the public blog** with the new `NIWA_BLOG_PUBLIC_URL`: a live post links there, plus its `/blog/YYYY/<slug>/`. Without it a post links its preview, and with neither there is no link. A bad value turns these links off and never stops Niwa. The start line and the Blog tab say why, never the value.
- **Cited in the Blog**, on a note's page next to Linked From: the live posts that link the note's public garden page (`NIWA_GARDEN_URL`), its Kura page (`NIWA_KURA_URL`) or `[[it]]`.
- **Linked from the garden**, on a post's Blog tab row: the published notes that link the post's public or preview address, each linked to its page.
- Niwa works these out from the blog clone it already fetches and the garden's notes, again when either changes. No new fetch, no write. A blog that can't be read leaves the pages as they were.
- **The public garden, Gemini, Gopher and the feed show none of it.** Their sweeps now run with blog entries in the Stream and a note a post cites. Showing the links to visitors is a later choice.

## 0.23.0

Niwa publishes your blog's drafts: step 2 of making it the blog's desk.

- **A Publish button on each draft** on the Blog tab, with a second deploy key in the new `NIWA_BLOG_WRITE_KEY_FILE`. It shows what the check found, then, once you confirm, sets the draft's `published` to `true`: the one line changed in place, or added as the front matter's last line. Nothing else in the file changes. It's one commit on the blog's `main`, by `NIWA_GIT_NAME`, pushed to `main` only and never forced. The blog's prepare step, its approval and its release step do the rest.
- **It refuses and writes nothing** when the check finds an error, or when the draft changed, moved or was removed since the page showed it. When someone pushed to `main` first, it fetches again and retries up to three times while the draft is unchanged.
- **Where each held post's approval is.** Held and unpublishing rows show its publish card's state from the blog host's `_preview/publish.json`: Waiting for Approval, Approved, Declined, Expired or Published, with its time. Niwa fetches it after each blog fetch (5-second timeout), never during a page, and only shows it. The new `NIWA_BLOG_PUBLISH_STATE_URL` overrides the address. A missing or unreadable file shows nothing and one line in the owner's `/api/status` (`blog.publish_state`).
- **Without the key nothing changes:** no button, no route (`POST /blog/publish` answers 404), and Niwa only reads the blog. The read clone keeps its read-only verbs; the write path is its own small module (`app/blogpublish.py`) with its own verbs and ssh command, and writes nothing into the read clone.
- A tailnet name in a blog post is an error on the Blog tab, as `niwa check` and the blog's prepare step count it: a blog post is public. The garden still warns.

## 0.22.1

- A mistyped `NIWA_BLOG_PREVIEW_URL` no longer stops Niwa from starting: previews are off and the Blog tab says why. Niwa reads the setting only with `NIWA_BLOG_REPO_URL` set, and its start line names the reason, never the value. A password or token in `NIWA_BLOG_REPO_URL` still refuses to start.
- The blog clone's ssh checks host keys against the vault's known-hosts file: it takes `UserKnownHostsFile` and `StrictHostKeyChecking` from `GIT_SSH_COMMAND`, or the new `NIWA_BLOG_SSH_KNOWN_HOSTS` setting, and never turns the check off. A host whose known-hosts file was named only there failed every blog fetch with "Host key verification failed". The Blog tab and `/api/status` now show the line of ssh's output that says what went wrong, not git's last line.

## 0.22.0

Niwa reads your blog: step 1 of making it the blog's desk. It only reads.

- **A Blog tab on the desk.** Set `NIWA_BLOG_REPO_URL` and the desk lists the blog's posts by state: waiting for approval, unpublishing, ready, drafts, and the 20 most recent live posts. Each row shows the title, date, category and tags, a Preview button (`NIWA_BLOG_PREVIEW_URL`) and what the check found. Live posts show dead links only.
- **Read only.** Niwa keeps a bare clone of the blog and fetches `main` and `publish` as often as it pulls the vault. It never commits, pushes or edits a post. The blog has its own deploy key (`NIWA_BLOG_SSH_KEY_FILE`), and a URL with a password or token refuses to start. The clone is `NIWA_BLOG_REPO_DIR` (default `blog.git` beside `NIWA_DB`).
- **`niwa check FILE...`** runs the pre-publish scan and the link check on Markdown and `.html` files, for the blog's prepare step: `python3 app/niwa.py check`. One line of JSON per file, exit 1 on an error, 2 on a usage error and 3 when it can't run (a package missing or too old), so a broken install never reads as a failed check. A finding names its rule and line, never what matched. A tailnet name is an error there. `--no-network` skips the links.
- **Nothing reaches the public garden, Gemini or Gopher** from the blog. Their tests sweep every route with a blog configured.
- `/api/status` has a `blog` field.
- For hosts: the image's Python base re-pinned to its current digest.

## 0.21.1

- The example address in `NIWA_TRUSTED_PROXIES` errors and in the settings docs is a documentation address (`192.0.2.10/32`).
- vaultkit 0.43.0 → 0.43.1: the same in its own address errors.

## 0.21.0

The public garden speaks to a visitor, who has no vault and doesn't know the stack.

- **A new default intro:** `NIWA_INTRO` defaults to "Notes, shared as they grow." (was "Notes from the vault, shared as they grow."). It shows on the home page, the feed's description, Gemini and Gopher while no `Garden.md` is published.
- **A note's title shows once.** The header's subtitle no longer repeats the note's heading.
- **A plain note's meta line drops "note".** Maps, projects, ideas and logs still name their type.
- **Scan findings read "Error", "Warning" and "Info"**, in sentence case, not in capitals.
- **A test reads the public copy** the way a visitor does: the sample vault's public pages, the feed, and the Gemini and Gopher front pages. It fails on "vault", "Built with", "Powered by", an emoji or a word machiya's `docs/voice.md` bans.
- vaultkit 0.41.0 → 0.43.0. The footer's status dot shows only when the sync is stale or down. "Part of Machiya" links to the project's site from the public garden. The person button opens Settings at its top. The old Hister sign-in module is gone.
- Base image re-pinned: python:3.13-slim at its current digest (security fixes in the base layers).

## 0.20.0

Hister is now Nogon: the rename's stage 3 (the owner, 2026-11-19: rename everything Machiya calls Hister). Niwa reads only the new names now.

- **Old settings stop Niwa at start.** `NIWA_HISTER_URL`, `NIWA_HISTER_PUBLIC`, `NIWA_HISTER_SAVE`, `NIWA_HISTER_TOKEN_FILE` and `NIWA_HISTER_USERS` are no longer read. Set on its own, an old name stops Niwa with a message naming the new one. Set beside its `NIWA_NOGON_*` twin, it is ignored and noted once in the log. `NIWA_AUTH=hister` stops Niwa too: use `NIWA_AUTH=nogon`.
- **Status:** `/api/status` and the link stats report `nogon` only. The `hister` twin is gone.
- **Calls to Nogon** send `Origin: nogon://` (Nogon v0.22 and later). The bundled CLI is installed as `nogon` and gets the owner's token as `NOGON__APP__ACCESS_TOKEN`. Its error text says "nogon unreachable".
- **Kept:** the link store's stored `private_backend` value stays `hister` (stored names stay), and a copy reads "Nogon copy" either way.
- vaultkit 0.40.0 → 0.41.0: the sign-in is `nogonauth`, the room id is `nogon` (a saved `hister` still reads as `nogon`), and the old names refuse to start.

## 0.19.1

- vaultkit 0.38.0 → 0.40.0: an extra room in the Rooms menu can say what it is (`MACHIYA_EXTRA_ROOMS`' sixth field, e.g. "agents", owner 2026-11-20).

## 0.19.0

Hister is now Nogon (the owner, 2026-11-19: rename everything Machiya calls Hister). This is the rename's stage 1: both names are read, and nothing stored changes. The lead made it this once.

- **Settings:** `NIWA_NOGON_URL`, `NIWA_NOGON_PUBLIC`, `NIWA_NOGON_SAVE` and `NIWA_NOGON_TOKEN_FILE` are read first. The `NIWA_HISTER_*` names still work until stage 3, each logged once. A NOGON name that is set wins, even when empty.
- **Sign-in:** `NIWA_AUTH=nogon` is the same as `hister`. `NIWA_NOGON_USERS`, and `nogon=` in `MACHIYA_ROOMS`, come with vaultkit.
- **The link archive:** a private copy reads "Nogon copy". The stored backend value stays `hister`.
- **Status:** `/api/status` reports `nogon` beside `hister`, and so do the link stats.
- **The bundled CLI:** it now comes from `ghcr.io/asciimoo/nogon:v0.22.0` (`NOGON_VERSION`; was `HISTER_VERSION` v0.20.0), the server's version. It's installed as `hister`, so Niwa's calls don't change. v0.22 still reads `HISTER__APP__ACCESS_TOKEN`.
- vaultkit 0.35.3 → 0.38.0. The Python base is re-pinned to today's digest.

## 0.18.3

- The link checker sends a link with non-ASCII characters in its ASCII form. That covers a link a note cut short with "…" and a link to an IDN host such as bücher.example: other characters are percent-encoded once and the host is sent in its IDNA form. Such a link is checked, and shown dead if it is dead, instead of failing with "'ascii' codec can't encode character". Wayback saves send the same form.

## 0.18.2

vaultkit 0.35.3.

- The app icon in the phone tab bar keeps its rounded corners, so on Day's light bar it is a rounded tile, not a dark square. Night is unchanged.

## 0.18.1

vaultkit 0.35.2 (owner decisions 2026-10-14).

- The phone tab bar has the header's frost: the page's background at 70%, with a saturated 20px blur.
- Niwa's sprout in the first tab is drawn the same size as the other apps' artwork. The public garden's tab bar gets both.

## 0.18.0

vaultkit 0.35.1 (owner decisions 2026-10-14: one search field and tab bar across the apps).

- **The search field is the same in every app:** 44px tall, 16px text, on the card color, at every width.
- **On phones the first tab is Niwa itself**, its icon and name, to the garden's home: the tabs read Niwa, Stream, Tags and Rooms. The public garden's tab bar does the same (Niwa, Stream, Tags). The desktop header is unchanged.
- In the installed iPhone app, the back button on inner pages sits beside the search box (vaultkit 0.34.1); Niwa's own rule for it from 0.17.5 is gone.
- The README screenshots are retaken.

## 0.17.5

vaultkit 0.34.0 (owner decision 2026-10-14).

- On an iPhone, the installed app's header drops its name row: the search box spans the width and starts below iOS 26's edge blur, under empty frost. The Home Screen icon names the app, and Rooms and Settings are in the tab bar. A browser tab and wider screens are unchanged.
- On a note or any inner page there, the installed app's back button stays, beside the search box.

## 0.17.4

vaultkit 0.33.1 (owner decision 2026-10-14).

- In the installed iOS app the header's contents start 12px below the status bar instead of 24px: 24 left a large gap under the clock, and at 12 the names are still sharp.

## 0.17.3

vaultkit 0.33.0 (owner decision 2026-10-14).

- The installed app's see-through status bar is back (`black-translucent`, or `default` on Day): the page draws under the clock again.
- The installed app's header is plain frost up to the top edge, with no fade. On iOS its contents start 24px lower, so iOS 26's edge blur misses the names.
- The browser's bar color stays the theme's background. As in 0.17.0, iOS reads the status bar style only when the app is added: remove Niwa from the Home Screen and add it again once.

## 0.17.2

vaultkit 0.32.3 (owner decision 2026-10-14, from the owner's iPhone).

- In the installed app the header's top fades from the page's background, the color iOS paints the status bar, so there is no darker band with a hard edge under it. The frost is stronger: 70% with a saturated 20px blur.
- The browser's bar color (`theme-color`, in the page, the manifest and after a theme change) is the theme's background instead of its darker bar color.

## 0.17.1

vaultkit 0.32.2 (owner decision 2026-10-14).

- In the installed app the header is frosted at every width, and its top fades from the status bar's color into the page, so there is no hard edge under the status bar. A browser tab is unchanged.
- The installed iOS app no longer starts the header's contents 24px lower: the blur that worked around is gone since 0.17.0.

## 0.17.0

vaultkit 0.32.0 (owner decision 2026-10-14).

- **Settings is a sheet over the page**, as in every room: the gear and the Rooms menu's Settings open it, with Cancel at the left and Save at the right. Changes (theme, text size, Link Previews) show at once and are kept only on Save; Cancel, Esc or a tap outside put the page back. Saving reloads the page. Clear Offline Copies works in the sheet.
- On phones the sheet fills the screen and the header and tab bar hide while it is open.
- `/settings` opened directly is still a page that keeps each change at once.
- The installed app starts under an opaque status bar in the theme's color (iOS 26 blurred the top of the page). iOS reads this only when the app is added, so remove Niwa from the Home Screen and add it again once.

## 0.16.1

vaultkit 0.31.5 (owner decision 2026-10-14).

- On phones one tab is lit at a time: while the tab bar's Rooms sheet is open, only Rooms is lit and the page's own tab goes plain; closing the sheet lights it again.

## 0.16.0

The owner's home is a gardener's desk (owner decision 2026-10-12).

- **Garden (`/`) is a work page.** Tiles count the notes in the garden (with a seedling, budding and evergreen bar), the notes to plant, the notes to tend, and how many of six checks are ready to go public.
- **Plant** lists the first five notes the Queue would offer: suggestions first, then the most linked-to, then the most recently edited. Held-back notes stay out. "All N in the Queue" opens the rest.
- **Tend** lists the published notes that need care, each with its reason: held back by the scan (first, with Review), scan warnings, a seedling untended for 60 days, no summary. Tend and Review open the note's Tend form; rows after eight fold away.
- **Ready to Go Public** checks for notes in the garden, nothing held back, no warnings, a summary on every note, a topic map, and a published `Garden.md` intro, and says whether the public garden is on. It only reports; nothing on the page turns the public garden on.
- **Visitor View (`/visit`)** is the reading home as visitors see it, with a link back to the desk. The public garden's home is unchanged, and it has no `/visit` or `/queue`.
- The Queue tab is gone (Garden, Stream, Tags); `/queue` is linked from the desk. The desk lists unpublished notes, so `/` is never cached: offline, the installed app opens the offline page.

## 0.15.5

vaultkit 0.31.4 (owner decision 2026-10-11, from Safari).

- **The search field is a fixed 38px tall at every width**, so no font or line height changes it (it was 44px). The one-row header is 51px and the phone header 99px.
- From 1100px the field's text is 15px (the 13px of 0.15.4 read too small). Phones keep 16px, so iOS doesn't zoom in.

## 0.15.4

vaultkit 0.31.3 (owner decision 2026-10-11).

- From 1100px the search field's text is the tabs' size and weight; on phones and below 1100px it stays 16px, so iOS doesn't zoom in.
- The field is the height of Shiori Search's (44.4px), and focused it shows one solid ring on its edge instead of the border plus a second ring outside it.
- On a page shorter than the window (a filter that leaves one card, an empty tag), the footer sits at the bottom of the window. On a longer page it stays right after the content.

## 0.15.3

vaultkit 0.31.2 (owner decision 2026-10-11).

- **The search pill is three quarters as wide from 1100px** (at most 420px, was 560px). The Rooms menu and the gear stay where they were, and so does the pill's right edge. Narrower, and on phones, nothing changes.

## 0.15.2

vaultkit 0.31.1 (owner decision 2026-10-11).

- **Refreshing the page, plain or hard, applies a waiting new version**, as the "New Version · Reload" button does. Before, the toast came back after a refresh. The toast stays. A plain refresh then loads once more by itself; a hard one doesn't need to.

## 0.15.1

vaultkit 0.31.0 (the header's one row, owner decision 2026-10-11).

- **The header row reads brand, title and tabs; then the search pill; then the Rooms menu and the gear.** From 1100px the pill's width depends only on the window, so the pill and the icons sit in the same place in every room. Narrower, and on phones, nothing changes. The public garden keeps its header without tools.
- In an installed app, the back button's width comes off the title's room from 1100px, so a long note title no longer pushes the icons onto a second line.

## 0.15.0

vaultkit 0.30.1 (the one-row header, owner decision 2026-10-10).

- **The search pill moves into the top bar from 1100px**, centered between the tabs and the icons, on the owner's garden and on the public one. Narrower, and on phones, it stays the second row under the top bar. The markup is unchanged.
- A long note title in the header is cut with an ellipsis, so the top bar stays one row. The icons stay at the right.
- The shared script sets `--hdr-h` (the header's height) on the page.

## 0.14.2

Base images re-pinned to the current digests (security fixes in the base layers).

## 0.14.1

Hardening from CodeQL's review (nothing was exploitable).

- The `/theme` redirect builds its target with `websafe.location`: a local path, percent-encoded, never `//host` or `/\host`. It no longer depends on `urlsplit` dropping CR and LF from a folded Referer.
- Every response header, cookies included, goes through `websafe.header_value` before anything is written, on the owner's and the public port. A CR, LF, NUL or other control character in a header value now gives a plain 500 and never a second header.

## 0.14.0

vaultkit 0.29.0 (the sign-in hardening, owner decisions 2026-10-08).

- **Remote images load on a click.** An image from another site in a note is a placeholder (its alt text, its address and a Load image button) on the web pages, the owner's and the public garden's, so opening a note no longer tells that site anything. Images from the vault are unchanged. Gemini and Gopher are text and are unchanged.
- The Hister sign-in is told the peer's address, so the Tailscale fallback believes the login header only from `NIWA_TRUSTED_PROXIES` inside vaultkit too, not only in Niwa's own header stripping.
- A `class` in a note's HTML survives only when it is one vaultkit allows (`task`, `wikilink`, `seed`, `mermaid`, `language-*`). All 27 notes of the sample vault render byte for byte as before.

## 0.13.5

vaultkit 0.28.0: the index is faster and is built aside, then put in place at once, so a request during a re-index never sees notes without their links. A re-index after one commit on a 1,500-note vault takes 305 ms instead of 714 ms, and the longest wait a visitor sees during a resync dropped from 841 to 101 ms. The "tended" dates are unchanged (checked against the sample vault and a 1,500-note vault with 300 commits). No change to the app.

## 0.13.4

A public image, and a pinned build. Each signed release tag now builds `ghcr.io/machiya-kobo/niwa:<version>` (and `:latest`) for amd64 and arm64 on GitHub Actions, and signs it with cosign (docs/install.md). The Dockerfile's base images (Python and the Hister CLI) are pinned by digest. No change to the app.

## 0.13.3

vaultkit 0.27.4: a hovered, unselected filter pill fills with 24% of its colour over the raised colour, and its text and outline take a hover shade that reads at 4.5:1 on that fill in every theme. No markup change.

## 0.13.2

vaultkit 0.27.3: an unselected filter pill lifts onto the raised colour under the pointer, in its panel shade, readable in every theme (0.13.1's 26% fill left most colour pairs under 4.5:1; 0.13.1 was never deployed). No markup change.

## 0.13.1

vaultkit 0.27.2: an unselected filter pill fills with 26% of its colour under the pointer (the landing page's All, Notes, Projects and Maps). Niwa has no sidebar, selectable rows or tabbed lists, so `.sidehead` and `.rows` are vendored but unused. No markup change.

## 0.13.0

A performance pass, and round 2 of Shiori's look (vaultkit 0.27.1). No settings or API change.

**Faster** (1,500-note vault, 424 published, 300 commits of history, on this VM):
- The Queue scanned every unpublished note on every view: 490 to 760 ms, and 640 KB of HTML. The scan runs once per note text now, so the view takes about 100 ms (the first view after a start still scans: about 640 ms).
- A re-index after a pull ran once for every request that arrived during it, in the request path: eight visitors saw up to 8 s and kept the server busy for 13 s of CPU. One request-independent re-index now runs in the sync thread, and anyone who asks meanwhile waits for that one (the worst wait was 0.84 s). The new revision's holds are worked out before anyone sees its notes.
- Pages, the feeds, the stylesheet and scripts are gzipped for a client that accepts it: the Queue is 59 KB instead of 674 KB, the landing page 24 KB instead of 165 KB, the Stream 9 KB instead of 72 KB. Mermaid (5.4 MB) goes out as 1.6 MB and is compressed once, not on every request.

**Looks** (Shiori's result card, section headings and header from vaultkit 0.27):
- Notes in the garden, search results, the Queue's rows and the topic maps are cards: a title in the garden's green, a snippet, a meta row with the chips. The Stream's Konbini rows are tinted cards of the same shape. Plain lists (Linked From, Nearby, Links) stay rows.
- Section headings are Title Case as written ("Topic Maps", "Linked From", "This Week"); the Stream's day and event labels lose their capitals-and-spacing style too.
- The current page in the header is a raised pill, with no underline.

## 0.12.0

From the pre-launch security review, and a pass over the README and install page.

- **Refuses to start on a public bind without `NIWA_TRUSTED_PROXIES`.** `NIWA_AUTH=tailscale` or `header`, and `NIWA_AUTH=hister` with the tailscale fallback (its default), believe a login header. On a bind other than `127.0.0.1` anyone who reaches the port could send it, publish writes included, so Niwa now exits unless `NIWA_TRUSTED_PROXIES` names the proxy (like `192.0.2.10/32`), as Kura and Konbini do. It used to start with a warning. `NIWA_BIND_BEHIND_PROXY=1` alone no longer suffices, since it can't tell the proxy from another container on the network. `NIWA_AUTH=open` is unchanged. **Upgrade note:** a container or LAN install on the default bind that used the tailscale gate must set `NIWA_TRUSTED_PROXIES` or bind `127.0.0.1`.
- Log lines no longer carry the query string (search terms, sign-in codes), on the owner's listeners and the public garden.
- The image runs as `USER 1000:1000`.
- vaultkit 0.26.3 (link chips and chips thicken their outline on hover instead of filling).
- The Quickstart and the container and BSD runs set `NIWA_GOPHER_PUBLIC_PORT=7070`, so the Gopher menus link to the port that listens. README and install page tightened.

## 0.11.1

vaultkit 0.26.2: chips are outlined in their colour on no fill, as Shiori draws them. A soft fill behind a text colour pulled it under 4.5:1 in most themes (Niwa's audit of 0.11.0); only the current pill is filled now. Link chips keep a light fill on hover. No markup changes.

## 0.11.0

Shiori's look, shared by every Machiya app (machiya's docs/style-guide.md), with vaultkit 0.26.1 vendored. Niwa keeps its own: airy, a 68ch measure, stages as seasons, the garden's green.

- **Filter pills.** The landing page's All, Notes, Projects and Maps are pills (the shared `.pills`), the current one filled, with counts. The Queue has no filter row and gets none.
- **Chips.** Stages, board columns, the Queue's Clean, Error and Warning counts, the claim and the suggestion badges are the shared state chips. Links that open something (Board, Blog Post, View in Kura, Public Page, Garden, Archived Copy, Private Copy) are outlined link chips in the colour of what they open.
- **Tinted rows.** In the Stream, what comes from Konbini (the Now rows and the project entries) is tinted and says "Card · Konbini". Garden events, system lines and reading lines stay plain. The public garden has none of this.
- **Icons.** `favicon.ico` (16, 32 and 48 px) and `niwa-small.svg`, the sprout with the baseline dropped and the stem and leaves bolder, so the tab icon reads at 16 px. `/favicon.ico` is served by the owner's pages and the public garden. The home-screen, manifest and header icons were already the same sprout.
- Niwa's own CSS for the type chips, count badges, stage, column and check badges and move labels is gone.

## 0.10.1

The owner's choices for the short-post features, replacing 0.10.0's comment markers and 1,500-word default. The comment markers never published anything the owner wrote: nobody had used them.

- An excerpt is the section under a heading called `Garden` (with its sub-sections), plus an `Updates` section. It replaces the `<!-- garden -->` comment markers of 0.10.0. A note with no `Garden` heading publishes whole. See docs/writing.md.
- `NIWA_LONG_WORDS` defaults to 800 (was 1,500).

## 0.10.0

Short, focused posts (owner request, 2026-10-07): the notes in a vault are long, and a garden is short posts with small updates. See docs/writing.md.

- **A garden folder for the Queue.** `NIWA_QUEUE_FOLDERS` limits the Queue to those folders, plus held-back notes and what agents suggested. Unset, nothing changes.
- **Word counts.** Each Queue row and the owner's note page show the note's length.
- **A length warning.** A note over `NIWA_LONG_WORDS` (default 1,500; `0` turns it off) gets a "long" warning. It informs, it never blocks.
- **Excerpts.** The text between `<!-- garden -->` and `<!-- /garden -->` is all the garden publishes of a note: the web, Gemini, Gopher, the feed, search, the scan, link checking and the word count see only that. A secret outside the markers doesn't hold the note back. A note with no marker publishes whole.
- **Short updates.** Dated bullets (`- 2026-10-07: text`) under an `Updates` heading show in the Stream, on the web, the public garden, Gemini and Gopher.

## 0.9.1

- The queue's "Review" is a link to the note (which shows every finding and holds the Publish button) instead of a form post. A clean note still has its Publish button.
- docs/settings.md groups the 44 settings into Basics (the ten most installs set) and Advanced, by topic. No setting changed.

## 0.9.0

An owner review of how Niwa works, to keep it simple.

- **The landing page is one list.** Your intro, the topic maps, then every note once, the most recently tended first, each with its stage. "Start here", "Recently tended", "Seedlings", "Needs tending", "Everything" (the full list grouped by stage) and "Projects in bloom" are gone: they listed the same notes up to four times. The type chips still filter the list.
- **The Tend form is the stage.** Confidence and the "start here" pin have no controls and no badge. A note's `confidence` and `garden_pin` lines stay as they are, and saving the stage never removes them. (`POST /meta` still sets them for a script that sends them.)
- **A note shows what publishing would accept.** Open a note that isn't in the garden and each scan finding is shown in full and highlighted in the text, and the button says what it accepts: "Publish with 1 error and 1 warning" (one click, no second page). It replaces "Publish anyway". A held-back note shows the same.
- The queue's held-back badge says "held back by the scan".

## 0.8.4

- vaultkit 0.25.2: code blocks, inline code and the search field's text use the menu text color, so they pass 4.5:1 contrast in the light themes (3.99 in Tokyo Night Day and 4.39 in Solarized Light before).

## 0.8.3

- vaultkit 0.25.0: accents on raised panels (Settings groups, the Rooms menu, toasts, code blocks) use their panel shades, so links and accent text there reach 4.5:1 in every palette; About says "License".
- Niwa's own raised panels (topic-map cards, link previews, the Tend row) take the same panel shades.

## 0.8.2

- vaultkit 0.24.0: the footer's status line, the phone tab bar's labels and the Settings group text pass 4.5:1 contrast in every palette.

## 0.8.1

- `NIWA_TRUSTED_PROXIES` (addresses or CIDRs, comma-separated): when set, an identity header (`Tailscale-User-Login` and Tailscale's others, `Remote-User`, `NIWA_AUTH_HEADER`) counts only on a connection from one of those addresses. From any other peer it is dropped before the gate reads it, so the request is anonymous. Unset, nothing changes.

## 0.8.0

- **Public garden** (off by default): `NIWA_PUBLIC_PORT` and `NIWA_GARDEN_URL` turn on a second, read-only website for anyone, with the published notes, their tags and images, the stream of garden events, search (60 a minute per address) and the feed. It has no sign-in, queue, settings or writes, reads and sets no cookies, trusts no identity header, and shows nothing from Konbini, Kura or Hister. Your own address and its sign-in are unchanged, and its note pages link each published note's public page. Search engines may index it; `NIWA_PUBLIC_NOINDEX=1` asks them not to. `NIWA_PUBLIC_BIND` binds it somewhere else.
- **Held back until acknowledged (changes Gemini, Gopher and the feed too):** a `publish: true` note whose pre-publish scan finds an error (an address, a key, a token, or a word from the new `NIWA_SCAN_DENY`) is now kept out of every channel, the web, the public garden, Gemini, Gopher and the feed, until you press "Publish anyway" on its page. That records exactly those findings in Niwa's own database (never the vault); a new finding, or a `publish: true` written outside Niwa, holds the note again. **After upgrading**, notes published with "Publish anyway" before 0.8.0 are held until you acknowledge them once more: the Queue lists them under Held Back.
- The scan also warns about tailnet names (`*.ts.net`) and email addresses.
- **archive.org by default:** `NIWA_ARCHIVE` now defaults to `wayback`, so Niwa sends the published notes' external links to the Wayback Machine (archive.org). A live link keeps pointing at the original with a small "archive.org" link to its snapshot beside it, on your pages and the public garden; a dead link points at its snapshot as before. Gemini and Gopher add the snapshot as a second link line, mark a dead link "(dead link)", and give bare URLs a link line too. Set `NIWA_ARCHIVE=none` to keep links away from archive.org.

## 0.7.0

vaultkit 0.23.0 (the house Settings order, Machiya's `docs/ui.md` "Settings").

- Settings run Appearance (Theme, Mode, Text Size, Use This Device's Size under it), Garden, Rooms, Account, About. Offline Copies moved into Garden, so there is no This Device section; no setting's key changed.
- Shorter copy: the Settings footers, the Queue and Stream intros, the empty garden, and the private-folder error (no setting name).

## 0.6.1

- Pull to refresh in the installed app moves the page content (it springs back, and holds with a spinner while it reloads) instead of an overlay (vaultkit 0.22.1).

## 0.6.0

vaultkit 0.22.0 (the sweep's shared fixes, Machiya's `docs/vaultkit.md`, "adopting websafe").

- Sign-in cookies are host-only and per room: Niwa sets `__Host-machiya_sso_niwa` (a room session, good here only, from a one-time code at `/machiya/callback`) instead of reading a cookie shared across the tailnet, and its loop guard is `__Host-machiya_sso_niwa_try`. The older shared `machiya_sso` and Hister's own token are still read until the sign-in helper stops setting them. Callers that aren't browsers can send a room token (`Authorization: Bearer mht_…`) that names Niwa. `NIWA_AUTH_ACCEPT_ORIGINS` lists other origins whose room sessions Niwa also accepts.
- `NIWA_KONBINI_TOKEN_FILE` holds a room token for Konbini (made on the helper's sessions page) instead of Hister's owner token; nothing changes in how Niwa sends it.
- Vault images are served with vaultkit's `websafe.asset_headers` (sandboxed; `X-Frame-Options`, `Referrer-Policy` and `nosniff` on every non-HTML response). The link checker uses `websafe.public_opener` (IPv6 forms of inside addresses, NAT64 and 6to4 included); the Hister and Konbini clients use `websafe.token_opener` (no redirect, ever); the garden writer uses `safe_path` (no symlink anywhere in the path).
- vaultkit refuses symlinks in the vault and limits frontmatter; menus close on Back and a pulled-down page refreshes in the installed app.
- `markdown` 3.11 or later is required (older ones run out of memory on one note under Python 3.13): the Dockerfile, the README and the BSD steps (a venv that keeps the packages' PyYAML and pips `markdown`) say so.

## 0.5.1

Fixes from the 2026-10 security sweep.

- A vault image served from `/a/` (an SVG with script in it) is sandboxed (`Content-Security-Policy: sandbox`), so it can't read the owner's pages or post to Niwa when opened on its own; every response now carries `X-Content-Type-Options: nosniff`.
- A note in a `NIWA_PRIVATE_FOLDERS` folder is never published, whatever its `publish:` line says: not on the web, gemini, gopher or the feed, and "Publish" (and "Publish anyway") refuses it.
- A cross-site `POST /api/...` (a hostile page's form, with the tailnet login riding along) is refused; scripts that send no `Origin`, or an `Authorization` or `X-Access-Token` header, are unaffected.
- Gemini and gopher: control characters in titles, tags and echoed paths become spaces, so a title can't add a menu row or a link line.
- The link checker (and the Hister save) only connect to public addresses: any spelling of an inside address, a name that resolves inside, and every redirect hop are refused, and such a link is shown as unknown, never dead.
- The Hister client never follows a redirect (the owner's token rides on every call).
- Garden writes hold the git sync's lock, so a publish can't be lost to a conflict replay.
- Each listener caps its concurrent connections (web 64, gemini and gopher 32) and closes any connection open past 120 s (60 s).
- Start-up warns when `NIWA_AUTH=tailscale` (no identity file) listens on a non-loopback address.

## 0.5.0

- Settings follow the signed-in person (vaultkit 0.21.0, Machiya's `docs/contracts/prefs.md`). With `NIWA_AUTH=hister` and the sign-in helper, `/api/prefs` is the account's: Niwa forwards it with the caller's own credential, and a fresh browser's first page is drawn in the account's theme. In the Tailscale fallback there is no account (503) and the page keeps its local values.
- `/api/prefs` answers `{"v", "rev", "prefs", "updated"}` with an `ETag` (304 on a matching `If-None-Match`), and accepts only the schema's keys (`theme`, `palette`, `text_size`, `apps_hidden`, `niwa.link_previews`, ...); any other key is a 400. Niwa's own store answers the same way where there is no helper.
- Settings has the house order: Shared (Theme, Appearance, Text Size, Apps, with where they are kept), Garden, This Device (Use This Device's Size, Offline Copies), Account, About. Link Previews follows the person (`niwa.link_previews`).

## 0.4.13

- `MACHIYA_SSO_COOKIE` names the Hister sign-in cookie (default `machiya_sso`, unchanged), so a second stack on the same domain (the dev stack) can use its own (vaultkit 0.20.0).

## 0.4.12

- The Rooms menu's Machiya row reads "Machiya · home": the stack's front door; its status page moved to /status (vaultkit 0.19.1).

## 0.4.11

- `NIWA_AUTH=hister`: Hister's sign-in (through the hister-login helper) as Niwa's gate; when sign-in is unavailable the owner's tailnet login still gets in, with a banner (vaultkit 0.19.0). Off by default; `tailscale` is unchanged.

## 0.4.10

- `NIWA_HISTER_TOKEN_FILE`: the owner's Hister token, sent as `X-Access-Token` on every call to Hister (and to the `hister` command's environment, never its arguments), for the coming Hister sign-in. Unset sends nothing, as before.

## 0.4.9

- A "Machiya · status" row in the Rooms menu and a link from the footer's "Part of Machiya" to the stack's status page, and `GET /api/changelog` serves this changelog for its recent deploys (vaultkit 0.18.0).

## 0.4.8

- A search pill under the header on every page, at every width, as Shiori's: results appear as you type, Escape or the X puts the page back, and on a phone a magnifier submits (vaultkit 0.17.2). The Search tab and nav link are gone; the tab bar has its old tabs again.

## 0.4.7

- In the installed app on an iPhone the header's logo and title sit lower, clear of the band under the status bar that iOS draws soft; the phone header is pinned again (vaultkit 0.16.8).

## 0.4.6

- On a phone the header scrolls with the page instead of staying pinned (vaultkit 0.16.7): the installed app on iOS drew a pinned header soft. The Rooms menu's text meets AA contrast in every theme.

## 0.4.5

- No search field in the header at any width (vaultkit 0.16.4): Search is the third tab on a phone and the third link on a wide screen, and "/" opens the search page. 0.4.4 was tagged but never deployed.

## 0.4.4

- The header is solid on a phone (vaultkit 0.16.3), the same in every room; 0.4.3 was tagged but never deployed.

## 0.4.3

- On a phone the tabs are Garden, Stream, Search and Queue (then Rooms): Search is third, as in every room, and the header has no search field at phone width (vaultkit 0.16.2). Tags stays on the desktop navigation and in the links.

## 0.4.2

- The phone tab bar is more see-through, frosted glass like Shiori's (vaultkit 0.16.1). 0.4.1 was tagged but never deployed.

## 0.4.1

- On a phone the tab bar is a floating pill like Shiori's (vaultkit 0.16.0): it fits five tabs on any phone, the current tab sits on a raised pill, and it follows the light or dark variant as Shiori does.

## 0.4.0

- Machiya's identity file (`MACHIYA_IDENTITY_FILE`, vaultkit 0.10.0's `identity`): set, it replaces `NIWA_USERS`.
  Every request is resolved to a principal (a token, a Tailscale login or tagged node, a trusted proxy's header);
  pages and read APIs need the `niwa` `read` grant, `POST /api/suggest` needs `suggest`, and publishing, dismissing
  and the garden fields need `publish`. An agent no longer gets the owner's powers by sending a same-origin `Origin`
  without `X-Agent`; same-origin stays the guard against cross-site form posts. Events record the principal as
  `actor` and `X-Agent` as `agent`. No or a bad proof answers 401, a missing grant 403. `/api/status`'s full view
  is the owner's. Unset, nothing changes.
- `NIWA_AUTH=header` with `NIWA_AUTH_HEADER` (a trusted proxy's login header), with an identity file only; with one,
  `tailscale` and `header` refuse a non-loopback bind unless `NIWA_BIND_BEHIND_PROXY=1`. `NIWA_ACCEPT_APP_CAPS=1`
  knows Tailscale tagged nodes by their app capability.
- `NIWA_KONBINI_TOKEN_FILE`: Niwa's service token, sent to Konbini as `Authorization: Bearer` on every call.
- The built-in sign-in, with an identity file and `NIWA_SIGNIN=1` (vaultkit's `signin`): `GET`/`POST /signin` and
  `POST /signout` (same-origin only), the session cookie, and a 401 page in the browser that links to
  `/signin?next=`. Settings shows who is signed in and a Sign Out button.
- Shiori device pairing: `POST /api/pair` turns a one-time code from the identity CLI into a device token.
- Per-user preferences: `GET`/`PUT /api/prefs`, kept in `prefs.sqlite3` next to `NIWA_DB` (the `niwa` `read` grant;
  a PUT made with a cookie or login must be same-origin, one with a token needn't).
- `NIWA_PUBLIC_URL`: Niwa's web address, an origin with no path. `http://` turns off the session cookie's `Secure`
  and is the only origin the sign-in accepts there; its host joins the names `NIWA_AUTH=open` serves.
- Without an identity file `/signin`, `/signout` and `/api/pair` answer 404, as before. `/api/prefs` works there too
  (vaultkit 0.12's `identity.ambient`: the Tailscale login's preferences, or open mode's owner), and every page
  carries `<meta name="machiya-prefs">`, so theme and text size follow the person. Signed in, the header has a person
  button to Settings, Account.
- `/settings` is `Cache-Control: no-store`.
- Gemini and gopher open with the web's intro (a published `Garden.md`, else `NIWA_INTRO`) instead of a fixed
  "Notes from the vault.".
- `/feed.xml`: RSS 2.0 of the published notes, the 50 most recently tended first, behind the garden's gate;
  autodiscovery in every page's head and an RSS link in the footer.
- The icons are named after the room (`/static/icons/niwa*.svg|png`, which every page already asked for: the favicon
  and the iOS icon were 404); the old `garden*` names answer 301 to them. The manifest has `lang`, `categories` and
  shortcuts (Search, Tags, Random Note).
- vaultkit 0.13.0.

## 0.3.1

- A post body over 1 MiB is read and dropped (up to 16 MiB) before its 413, which now says `Connection: close`: a
  client still sending saw the connection reset instead of the answer.
- A remote URL's password with an `@` in it is redacted whole: `https://u:p@ss@host` showed `https://***@ss@host`.
- `NIWA_HOST` and `NIWA_ALLOWED_HOSTS` names are matched without case, a trailing dot or a port, on both sides:
  `name:8080` in the setting answered 403.
- The README says that with `NIWA_AUTH=open` a request without a `Host` header (an HTTP/1.0 client) gets 403.

## 0.3.0

- Gemini and gopher serve only the images a published note shows; an image only unpublished or private notes use
  was reachable there by its path.
- The gemini and gopher stream no longer names the owner's login for a suggestion made without `X-Agent`.
- `NIWA_AUTH=open` answers only to an IP address, `localhost`, `NIWA_HOST` or a name in the new `NIWA_ALLOWED_HOSTS`
  (a guard against DNS rebinding).
- `/api/status` shows the Konbini and Hister addresses and errors only to the owner (anyone else gets
  `{"on", "ok"}`), and credentials in a remote URL are redacted there and in the clone log line.
- A gemini client that connects and says nothing no longer holds up the others (the TLS handshake moved off the
  accept thread), and every listener drops a client that stalls for 30 seconds.
- Publishing a note without frontmatter answers 422 instead of closing the connection; a bad or oversized
  `Content-Length` answers 400 or 413.
- `/theme` sends the browser back only to a page on this site.
- Link rot checks and archives only the links published notes still have, finds a dead link whose URL has a `&`,
  and escapes the archived-copy addresses it writes into pages. Pages read the link table once per change.

## 0.2.3

- The gopher listener starts after a restart within a minute of the last connection (it sets `SO_REUSEADDR`, as the
  gemini listener does).
- The gemini certificate is created on systems without an OpenSSL configuration file (a clean NetBSD).
- `NIWA_GOPHER_PUBLIC_PORT` sets the port the gopher menus advertise (default 70; the listener stays on 7070).
- `NIWA_KONBINI_API_URL` sets the address Niwa's server calls Konbini on, when it differs from the one browsers use
  (default `NIWA_KONBINI_URL`).
- Two-line callouts (`> [!tip]` and the text on the next line) show their text, and an escaped table alias
  (`[[Note\|alias]]`) links to the note (vaultkit 0.9.5 and 0.9.6).
- The README has a Quickstart for a container (podman or docker) and for Debian, OpenBSD, FreeBSD and NetBSD, with a
  sample vault (`sample-vault/`, `tools/demo-vault`), screenshots, and `tools/quickstart-test`, which runs the README's
  commands from a fresh clone.

## 0.2.2

- The offline banner ends "Check your network or VPN."
- The README explains the gopher port mapping (menus point at port 70, the container listens on 7070), says what
  Machiya, a room and the owner are, and notes that any reverse proxy works if it sets `Tailscale-User-Login`.
- Internal cleanup: unused code removed, and docstrings describe what the code does.

## 0.2.1

- The gemini and gopher streams show only garden events about published notes; the board (Konbini) appears only in
  the owner's web stream.
- The gemini landing page reads "Notes from the vault."
- `SECURITY.md` puts the small-web stream in scope; `THIRD_PARTY_NOTICES` lists Python Markdown, PyYAML and the
  Debian packages the image installs; the README install example sets up the deploy key first and documents
  `NIWA_COLD_MAP`.

## 0.2.0

**Features**
- `GET /api/suggestions[?days=60]` lists the open suggestions (a note an agent suggested that is still unpublished),
  newest first, as `{"suggestions": [{"path", "reason", "agent", "date"}], "days": 60}`. `days` is clamped to 1 to 365.
  It needs the same access as the other pages.
- `NIWA_PRIVATE_FOLDERS` names top-level folders whose notes never appear in the queue; the pre-publish check refuses
  them and warns about links to them. Default: none.
- `NIWA_IGNORE_AUTHORS` names git authors (bots) whose commits don't count as "tended" in the stream. Niwa's own
  author is always ignored.
- `NIWA_SKIP_HOSTS` lists hosts the link checker never visits, on top of `localhost`, `*.ts.net` and every private,
  loopback or link-local IP address. `NIWA_LINKS_USER_AGENT` sets its User-Agent (default `niwa-links/1`).
- `NIWA_INTRO` sets the landing page's intro text while no `Garden.md` is published (default: "Notes from the vault,
  shared as they grow.").
- `NIWA_HISTER_SAVE` lets the link checker index a live link into Hister; by default Hister is only looked up.
- `NIWA_ARCHIVE` is `none` by default: nothing is sent to the Wayback Machine. `wayback` asks it for snapshots and
  swaps a dead link for its snapshot. Links are checked for life either way.
- `NIWA_HOST` names the gemini certificate and the gopher menus. Unset, they name `localhost`, the footer has no
  Gemini or Gopher links, and Niwa logs a warning. An existing certificate is kept.
- `NIWA_REPO_SUBDIR` is the folder that holds the notes; by default the repo root. `TZ` sets the stream's time zone;
  the default is `UTC`.
- With `MACHIYA_SOURCE_URL` set, the footer and About link to the source code (vaultkit 0.9).

**Upgrading from 0.1.x:** these defaults changed. Set `NIWA_ARCHIVE=wayback` to keep asking the Wayback Machine,
`NIWA_REPO_SUBDIR=<folder>` if the notes are not at the repo root, `TZ=<zone>` for your local days,
`NIWA_PRIVATE_FOLDERS` for folders that must stay out of the queue, `NIWA_HOST` for the
certificate name, and `NIWA_LINKS_USER_AGENT` for the User-Agent you want sites to see.

**Fixes**
- Private address ranges are matched against IP literals only, so a real host such as `100.example.com` is checked;
  `172.16.0.0/12` and `100.64.0.0/10` addresses are skipped.
- Two suggestions for one note within the same second resolve to the later one.
- The image exposes only the ports it uses (8080, 1965, 7070).

## 0.1.0

The garden for a Markdown vault (a Git repo), on the web, gemini (1965) and gopher (7070). Notes with
`publish: true` appear; only the owner publishes, from the web UI, and agents may only suggest. Growth stages,
confidence, pins, backlinks, topic maps, the queue, the stream and the pre-publish check; link rot with Wayback and
Hister copies; `NIWA_AUTH` (`tailscale` or `open`) and `NIWA_BIND` for running with or without Tailscale; borrowing a
shared vault copy (`NIWA_REPO_REFERENCE`, `NIWA_REPO_SPARSE`); settings from an env file.
