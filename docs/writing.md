# Writing for the garden

[Back to the README](../README.md)

A garden is short, focused posts that grow with small updates. Your vault is bigger and messier. Niwa has a few small tools to bridge the two.

## Keep posts short

Niwa shows each note's length in the Queue and on the note's page, and warns above 800 words (`NIWA_LONG_WORDS`, `0` turns it off). The warning never blocks a publish: the button says "Publish with 1 warning".

## Give the Queue one folder

Set `NIWA_QUEUE_FOLDERS=Garden` and the Queue lists only the notes in `Garden/`, plus held-back notes and anything an agent suggested. Write your garden posts there, or move a note in when it's ready. Unset, the Queue lists every unpublished note.

## Publish part of a note

Put the part you want to share under a heading called `Garden`:

```markdown
Private notes, a stray IP address, half-formed ideas.

## Garden

The part that goes in the garden.

## Scratch

More private notes.
```

- Only the `Garden` section is published (with any sub-sections under it), plus an `Updates` section if the note has one. That's on the web, Gemini, Gopher, the feed and search. The scan, the links and the word count see only that text too, so a secret outside the section doesn't hold the note back. The scan also reads what the garden shows of the front matter: the title, the summary and the tags.
- The section runs to the next heading of the same level or above, a name underlined with `===` or `---` included. A heading inside a code block doesn't count.
- A note with no `Garden` heading publishes whole.
- Only `## Garden`, at the start of its line, starts the section (any number of `#`). When something else looks like that heading (indented, underlined, in bold, in a list or a quote, inside a comment or other HTML, or right under HTML with no empty line between), or a code block never closes in a note that has one, Niwa can't be sure what you meant to share. It holds the note back and its page says which line to fix. There is no "publish anyway" for that.
- Niwa also holds the note when the page it makes would show another heading that ends the section, one that Obsidian doesn't (0.26.0): `##Private` without the space, or an HTML `<h2>`.
- The note's page shows how much it publishes: "excerpt, 240 of 3,100 words".

## HTML in a note

What the note's web page leaves out stays out everywhere (0.25.1). Obsidian comments (`%% like this %%`, 0.26.0) that you publish anyway, HTML comments, scripts, styles and forms, and link definitions nothing uses, don't reach Gemini, Gopher, search, the feed or a promoted draft. Gemini and Gopher show the text of other HTML without its tags. Code is shown as you wrote it. The scan still reads the whole section, comments included.

An Obsidian comment in the part you publish holds the note back (0.26.0): a pair of `%%`, on one line or over several, or a `%%` that never closes. Obsidian hides that text, so you may have forgotten it's there. Take it out, or move it out of the Garden section. "Publish anyway" works here: the comment then stays off every channel. Promote refuses the note until the comment is gone. A `%%` in code or in a web address (`%%20`) is no comment.

## Images

Every copy of an image that leaves your vault holds only the picture (0.26.0). That's on the web, the public garden, Gemini and Gopher, and in a draft you promote. The place, camera and time a phone writes into a photo, comments, thumbnails, and a motion clip after the picture are left out. So are the name and the serial number of your display, which a screenshot can carry in its color profile (0.26.2). So is a second picture in the same file, such as the HDR gain map in a phone's photo: it looks the same, without the extra brightness on an HDR screen. The pixels, the colors and which way up the photo is stay as they are. An SVG keeps its drawing and loses metadata, scripts and links to other files. Your own pages show the same copy, and your vault's file never changes.

Niwa doesn't show an image it can't clean: a damaged file, an SVG with HTML inside, one over 20 MB (2 MB for an SVG), one with far more parts than a real picture has, or a format other than PNG, JPEG, GIF, WebP and SVG. The note stays published without the picture, and its page tells you which file and why. Save the image again as a PNG or JPEG.

The scan reads the text in an SVG the note shows, and names the file: an address in a drawing holds the note like one in the text. It can't read what a photo or a screenshot shows, so look at those before you publish.

## Add short updates

Under a heading called `Updates`, add dated bullets:

```markdown
## Updates

- 2026-10-07: refolded the seam; it holds now
- 2026-10-01: first fold
```

Each update appears in the Stream (and on the public Gemini and Gopher streams) with the note's title, on its date. Niwa never writes to your note body, so you add updates in Obsidian.
