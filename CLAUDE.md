# CLAUDE.md — Niwa

Niwa 庭 is a digital garden: it publishes the notes of a Markdown vault (a Git repo) that carry `publish: true` as a website, a Gemini capsule and a Gopher hole. It is one of the Machiya apps; shared docs and contracts live in [machiya-kobo/machiya](https://github.com/machiya-kobo/machiya). The README is the overview and the Quickstart, `docs/layout.md` maps the code, and `docs/` has the rest.

## Set up, run, test

From a fresh clone (Python 3.11 or later):

```sh
python3 -m venv .venv && .venv/bin/pip install 'markdown>=3.11' pyyaml
.venv/bin/python -m unittest discover -s tests          # nearly all of it is tests/test_niwa.py; no linter
```

Run it on the sample vault with the [README](README.md#quickstart)'s Quickstart; `tools/quickstart-test` runs those blocks and checks their output, so keep them byte for byte. Settings are in [docs/settings.md](docs/settings.md).

## Rules

- **Only the owner publishes**: `publish` and `growth` change only from the web UI (same-origin form posts), and agents may only `POST /api/suggest`; with `MACHIYA_IDENTITY_FILE` grants enforce the same (docs/access.md).
- **`app/writer.py` is the only code that writes to the vault**, and it edits frontmatter lines, never note bodies, because the notes are the owner's.
- **Read notes only through `Garden.source()` and publish only through `garden.published()`**, because a `publish: true` note whose scan finds errors is held back on every channel until the owner publishes it with its findings.
- **Never break Gemini and Gopher** (`app/smallweb.py`), and never put Nogon results, copies or private URLs on them, because they are public.
- **The public garden (`PublicHandler`) serves published notes only**: read-only, no cookies, never an identity header, never a call to Nogon, Kura or Konbini, and its tests sweep every route with sentinel URLs, so keep them passing.
- **Konbini, Kura and Nogon are optional URLs**, so every page must still render when they are unset or down.
- **Never edit `app/vaultkit/`**: it is vendored from Machiya's `vaultkit/` and the image build fails on drift; fix it upstream, then `tools/vendor-vaultkit <tag>`.
- **`app/urlnorm.py` has an identical copy in Konbini**: change both together.
- **Every text stays at 4.5:1 in all ten themes** (the style guide, rule 4), so add a check to the contrast test with any new colour.
- **No personal details in the repo** (hostnames, network and folder names, logins, emails), because it is public: they come from settings, and tests, fixtures, docs and comments use `example.com` and the sample vault; `tests/test_private_names.py` checks against a names list kept outside the repo.
- Add a test with any change in behavior. Prose follows Machiya's `docs/voice.md` (American English, plain); match the surrounding code; commits start with `niwa: `.
