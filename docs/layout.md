# Layout

[Back to the README](../README.md)

- `app/niwa.py` — the server: settings, listeners, routes, forms, sync, status
- `app/blog.py` — the blog as a second, read-only source: its bare clone, the post states from `main` and `publish`, and each post's findings ([blog.md](blog.md))
- `app/blogcards.py` — each held post's publish-approval state, read from the blog host's `_preview/publish.json` in the background and shown on the Blog tab ([blog.md](blog.md))
- `app/blogpublish.py` — Niwa's two writes to the blog, as one commit each pushed to `main` with their own key and verbs: Publish's `published: true` on a draft ([blog.md](blog.md#publish-a-draft)) and Promote to post's new draft, added and never overwriting a file ([blog.md](blog.md#promote-a-note-to-a-post))
- `app/blogpromote.py` — Promote to post's draft, built from a published note: the garden's part of it in the blog's format, its images and the scan ([blog.md](blog.md#promote-a-note-to-a-post))
- `app/images.py` — an image without its hidden data (place, camera, comments), for every copy Niwa serves (`Cleaned`, the cache) and the one Promote makes
- `app/icc.py` — a color profile with only what the colors need, for `images.py`; it imports nothing of Niwa's, so other programs can take a copy
- `app/blogrefs.py` — the blog on the owner's own pages, read-only: where a post's title links (the public blog, else its preview), for the Stream's blog entries, and the links between notes and posts both ways ("Cited in the Blog", "Linked from the garden"), worked out from the blog clone and the garden's index ([blog.md](blog.md#links-between-the-garden-and-the-blog))
- `app/check.py` — `niwa check FILE...` (`python3 app/niwa.py check`): the pre-publish scan and the link check on files, for a blog's prepare step ([blog.md](blog.md))
- `app/garden.py` — the garden over [vaultkit](https://github.com/machiya-kobo/machiya/blob/main/docs/vaultkit.md)'s `Vault`: published notes, relations, the pre-publish check, the queue
- `app/sections.py` — the part of a note its Garden heading publishes ([writing.md](writing.md#publish-part-of-a-note)), and why a note is held when that isn't certain
- `app/gmodern.py` — the pages; `app/feed.py` — `/feed.xml`; `app/shell.py` — Machiya's shared shell (`vaultkit.shell`) as the room `niwa`: header with the Rooms switcher (`MACHIYA_ROOMS`, or Niwa's own Konbini/Kura URLs standing alone), tab bar, footer status line, /settings, PWA
- `app/stream.py` — the stream (garden half here, board half from [Konbini](https://github.com/machiya-kobo/konbini), the blog's posts from `app/blog.py` on the owner's)
- `app/smallweb.py` — Gemini and Gopher
- `app/visible.py` — what a note's web page shows of its Markdown (no comments, scripts or HTML tags), for Gemini, Gopher, search, descriptions and Promote
- `app/links.py`, `app/nogon.py`, `app/urlnorm.py` — link rot, the Nogon client and the URL rule (`urlnorm.py` is the URL rule used to match a note's link to a cold-archive snapshot; Konbini carries an identical copy)
- `app/state.py` — link records and garden events
- `app/writer.py` — the garden's writes; `app/noteedit.py` — the frontmatter edit they make, on the file's own bytes
- `app/konbini.py` — the optional board client
- `app/vaultkit/` — **vendored** from machiya-kobo/machiya (`tools/vendor-vaultkit <tag>`; the build fails if it's edited), with the shared UI in `app/vaultkit/ui/` (`machiya.css`, `machiya.js`, served at `/static/`)
- `app/static/` — `niwa.css`/`niwa.js` (the garden's own room, loaded after machiya.css/js), `forms-sw.js` (Niwa's part of the service worker: a form that can't reach the server leaves its page as it was), Mermaid (MIT), icons; the rest of the service worker is the vendored `app/vaultkit/ui/machiya-sw.js`
- `tests/` — see each test file's docstring
