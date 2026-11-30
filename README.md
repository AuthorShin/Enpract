# Lexicon

A local-first vocabulary trainer built from Trilium notes. Everything runs on your machine: no cloud, no CDN, no external fonts, and no network requests from the webapp.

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

To sync from Trilium, either uncomment the `config.json` mount in `docker-compose.yml` or set environment variables in a `.env` file next to it:

```
TRILIUM_URL=http://192.168.1.10:8080
ETAPI_TOKEN=your_token_here
NOTE_IDS=id1,id2
```

Do not put a real token in `config.example.json`.

## GitHub / GHCR

Repository: <https://github.com/AuthorShin/Enpract>
Image: `ghcr.io/authorshin/enpract:latest`

Pushes to `main` build and publish the image. No collaborators or co-authors are added.

## Import notes

1. Go to **Import**, paste a note (one entry per line) or choose a `.txt` file, then **Analyze note**.
2. Review the preview: lines read, duplicates removed, families, phrases, and entries flagged for review.
3. **Save entries** to commit the snapshot.

To read directly from Trilium, copy `config.example.json` to `config.json`, set the URL, ETAPI token and note IDs, then click **Sync from Trilium**. The token stays in the local Python process, so no Trilium CORS changes are needed.

## Definitions (local file only)

Definitions come from Merriam-Webster and Cambridge. Generate the file once on your machine, then import it into the app — the app itself never goes online.

```bash
python3 - <<'PY'
from pathlib import Path
Path("wordlist.txt").write_text("Ubiquitous\nFreudian slip\n", encoding="utf-8")
PY
python3 scripts/fetch_web_definitions.py
```

This writes `definitions-from-web.json` (gitignored). In the app's **Import** view choose **Import definitions JSON**. Each word includes:

- definitions and example sentences from both dictionaries
- **CEFR level** where Cambridge publishes one (A1–C2); blank otherwise
- **IPA phonetics** and embedded **audio pronunciation** for offline playback

The pack is stored in IndexedDB and labeled by source. Fetched pages and audio are cached under `/tmp/opencode/dictpages` so re-runs avoid repeat requests.

## Practice

- **Cards per session** and **new cards per session** are adjustable in Settings; the rest are due reviews. The dashboard shows the breakdown.
- Grading: Again / Hard / Good / Easy, with SM-2-style intervals and ease factors.
- Modes: flashcards, type the word, multiple choice, fill in the blank. Words without imported definitions fall back to flashcards.
- **Flashcards** show the word and one example sentence on the front. The back groups every sense by **part of speech**, then source, with each CEFR level and all examples.
- Keyboard: Space reveals a flashcard, 1–4 grade a card, Enter checks a typed answer.
- **Reading** view generates template-based passages with target words highlighted, a glossary, and optional offline text-to-speech.

Progress, streak, manual meanings, settings and imported packs live on your device. Use **Settings → Export JSON** for a full backup.

## Layout

- `engine/parser.py` — line parsing, deduplication and family grouping
- `server.py` — localhost static server and `/api/import`, `/api/commit`, `/api/sync`
- `scripts/fetch_web_definitions.py` — local definition fetcher (MW + Cambridge)
- `web/` — the webapp
- `fixtures/sample_note.txt` — the real note used as the parser fixture

## Quick check

```bash
python3 -m engine.parser fixtures/sample_note.txt
```
