# API

[Back to the README](../README.md)

- `POST /api/suggest {"path": "Notes/X.md" | "slug", "reason": "…"}`: an agent suggests a note for the garden (the old [Konbini](https://github.com/machiya-kobo/konbini) path `/api/garden/suggest` also works). 201, or 409 if it's already published.
- `GET /feed.xml`: RSS 2.0 of the published notes, the 50 most recently tended first (title, link, summary; never an unpublished note, the queue, `Archive/` or a private folder). Behind the same gate as the pages; every page links it in its head and footer.
- `GET /api/suggestions[?days=60]`: the open suggestions, newest first (`days` 1 to 365), as `{"suggestions": [{"path", "reason", "agent", "date"}], "days"}`; same access as the pages.
- `GET /api/changelog`: `app/CHANGELOG.md` as `text/markdown` (ETag, 304; 404 without the file), open like `/api/status`, for the stack's landing page.
- `GET /api/status`: version, [vaultkit](https://github.com/machiya-kobo/machiya/blob/main/docs/vaultkit.md), head, notes, published, sync, konbini, nogon, links, ready, error, auth, blog (`"off"`, or whether its last fetch worked; 0.22.0) (`nogon` was `hister` before 0.19.0, and both until 0.20.0). Open to anyone for monitoring; only the owner sees the Konbini and Nogon addresses and their errors, and the blog's fetched heads and error, the notes Niwa couldn't read or index, each with why (`skipped`; 0.26.0), whether Publish is on (`publish`) and how the last read of its publish cards went (`publish_state`; 0.23.0), and credentials in a remote URL are never shown.

The public garden (`NIWA_PUBLIC_PORT`) answers only `GET` and `HEAD` on `/`, `/n/…` (published notes; anything else
is 404), `/t/…`, `/tags`, `/stream`, `/search` (60 a minute per address; behind a proxy every visitor shares the
proxy's), `/random`, `/a/…` (images a published note shows, without their hidden data; 404 for one
Niwa can't clean), `/feed.xml`, `/robots.txt` and `/static/…`. Every
other path is 404 and every other method 405. It reads no identity header or cookie and sets none.

With an identity file (`MACHIYA_IDENTITY_FILE`), vaultkit's `signin` adds the first three (without one they answer 404):

- `GET /signin[?next=/path]`, `POST /signin`: the built-in sign-in (`NIWA_SIGNIN=1`, else 404). The post is a same-origin form (`name`, `password`, `next`, at most 4 KB); success is 303 to `next` (a local path only) with the session cookie; a wrong name or password 401, too many tries 429.
- `POST /signout`: same-origin only; clears the session cookie, 303 to `/`.
- `POST /api/pair {"code": "ABCD-EFGH", "device": "iPhone"}`: a [Shiori](https://github.com/machiya-kobo/shiori) device pairs with a one-time code (`python3 -m vaultkit.identity pair NAME --label iPhone`) and gets `{"token": "mcd_…", "principal"}`, its own token to send as `Authorization: Bearer`. No cookie, so no same-origin rule; 401 for an unknown or expired code, 429 when throttled; at most 1 KB.
- `GET /api/prefs`, `PUT /api/prefs {"prefs": {"key": "value" or null}}`: the caller's own preferences (keys `[a-z0-9_.-]`, string values up to 4 KB, 100 keys; `null` removes one), stored in `prefs.sqlite3` next to `NIWA_DB`. Needs the `niwa` `read` grant. A PUT made with a session cookie, a Tailscale or proxy login must be same-origin; one with a token needn't. Without an identity file it is there too: `NIWA_USERS` (or open mode) decides who gets in, and the preferences are the Tailscale login's (stored under a hash of it) or, with `NIWA_AUTH=open`, the one local owner's. Every page then carries `<meta name="machiya-prefs">`, so theme and text size follow the person to another device.

Publishing, stages and dismissals are same-origin form posts from the owner's pages; agents get 403 and may only
suggest. With an identity file that takes the `niwa` `publish` grant. With `NIWA_AUTH=nogon` it takes your browser's
sign-in (or the Tailscale login it falls back to): a token gets 403, your own account's included, and still reads,
suggests and gets the full `/api/status`. Agents send their token as `Authorization: Bearer mch_…`, and `X-Agent` names
them in the garden's events; without it an event says `api`, never `web`.

Publishing, unpublishing and staging edit the note's front matter, and Niwa reads the edit back before it writes it
(0.25.1). When it wouldn't do exactly what was asked (two `publish` lines, keys in braces, a note that isn't UTF-8), nothing
is written and the answer, 409 or 422, says what to fix. Unpublishing works on a note whose body isn't UTF-8. Niwa remembers an
Unpublish until the vault's remote has it (0.26.0): when a change made elsewhere at the same time undoes it, or the note
moved, Niwa makes it again, and when it can't, the desk and the note's page say the note is still public, and why.
