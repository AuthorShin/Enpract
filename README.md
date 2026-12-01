# Lexicon

A local-first vocabulary trainer built from your notes. Everything runs on your machine: no cloud, no CDN, no external fonts, no network requests from the webapp, and no note-service integration.

## Run

```bash
python3 server.py
```

Open <http://127.0.0.1:8765>. Python 3.10+ with no third-party packages is required.

## Docker

```bash
docker compose up -d --build
```

Open <http://127.0.0.1:8765>. The container listens on `0.0.0.0` and publishes port 8765. Imported notes are bind-mounted at `./web/data`, so they survive container rebuilds.

## GitHub / GHCR

Repository: <https://github.com/AuthorShin/Enpract>
Image: `ghcr.io/authorshin/enpract:latest`

Pushes to `main` build and publish the image. No collaborators or co-authors are added.

## Import notes

1. Go to **Import**, paste a note (one entry per line) or choose a `.txt` file, then **Analyze note**.
2. Review the preview: lines read, duplicates removed, families, and how many entries are new or already known.
3. **Save entries** to add them to your library.

Imports **merge** into the existing library: existing words keep their progress and manual edits, repeated words add occurrences, and new words are appended. Nothing is replaced.

## Edit entries

Every entry in the **Library** has an **Edit** button. You can change the word or phrase, the example from your notes, your own meaning, and its family. Edits are stored on this device and survive imports.

## Definitions (local file only)

Definitions come from Merriam-Webster and Cambridge. Generate the file once on your machine, then import it into the app — the app itself never goes online.

```bash
python3 - <<'PY'
from pathlib import Path
Path("wordlist.txt").write_text("Ubiquitous\nFreudian slip\n", encoding="utf-8")
PY
python3 scripts/fetch_web_definitions.py
```

This writes `definitions-from-web.json` (gitignored). In **Import** choose **Import definitions JSON**. Each word includes definitions, example sentences, CEFR where Cambridge publishes it, IPA phonetics, and embedded audio for offline playback.

## Practice

- **Cards per session** and **New cards per session** are adjustable in Settings; the rest are due reviews.
- Grading: Again / Hard / Good / Easy, with SM-2-style intervals.
- Modes: flashcards, type the word, multiple choice, fill in the blank. Entries without definitions stay in the library and are editable; quiz prompts never reveal the answer.
- **Flashcards** show the word and one example on the front; the back groups every sense by part of speech and source with CEFR tags and all examples.
- Keyboard: Space reveals, 1–4 grades, Enter checks a typed answer.
- **Reading** view generates template-based passages with target words highlighted, a glossary, and optional offline text-to-speech.

Progress, streak, edits, settings and imported packs live on your device. Use **Settings → Export JSON** for a full backup.

## Layout

- `engine/parser.py` — line parsing, deduplication and family grouping
- `server.py` — localhost server with `/api/import` and merging `/api/commit`
- `scripts/fetch_web_definitions.py` — local MW/Cambridge definition fetcher
- `web/` — the webapp
- `fixtures/sample_note.txt` — parser test fixture

## Quick check

```bash
python3 -m engine.parser fixtures/sample_note.txt
```
