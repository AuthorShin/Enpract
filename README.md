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

Open <http://127.0.0.1:8765>. The container listens on `0.0.0.0` and publishes port 8765. Imported notes and the dictionary pack are bind-mounted at `./web/data`, so they survive container rebuilds.

To sync from Trilium, either uncomment the `config.json` mount in `docker-compose.yml` or set environment variables in a `.env` file next to it:

```
TRILIUM_URL=http://192.168.1.10:8080
ETAPI_TOKEN=your_token_here
NOTE_IDS=id1,id2
```

Do not put a real token in `config.example.json`.

## GitHub / GHCR

Repository: <https://github.com/AuthorShin/Enpract>

Pushes to `main` build and publish the image to:

```bash
docker pull ghcr.io/authorshin/enpract:latest
```

The workflow at `.github/workflows/docker-publish.yml` checks out with the repository deploy key (`DEPLOY_KEY` Actions secret) and publishes with `GITHUB_TOKEN` (needs `packages: write`). Add the private key as a repository Actions secret named `DEPLOY_KEY` before the first run. The package visibility follows the repository visibility (public here).

No collaborators or co-authors are added to the repository.

## Import notes

1. Go to **Import**, paste a note (one entry per line) or choose a `.txt` file, then **Analyze note**.
2. Review the preview: lines read, exact duplicates removed, families detected, phrases, and entries flagged for review.
3. **Save entries** to commit the snapshot. Nothing is written before this step.

To read directly from Trilium:

1. Copy `config.example.json` to `config.json`.
2. Set `trilium_url`, `etapi_token` (Options → ETAPI in Trilium), and the note IDs.
3. Click **Sync from Trilium**.

The token stays inside the local Python process and is never sent to the browser, so no Trilium CORS configuration is needed.

## Offline dictionary pack

Meanings come from a small pack generated once at build time:

```bash
python3 scripts/build_dictionary.py
```

It reads `web/data/snapshot.json`, then combines:

- **Open English WordNet 2025+** (CC BY 4.0) from `vendor/english-wordnet-2025-plus-json.zip` — definitions, parts of speech, examples and multiple senses.
- **English Wiktionary** (CC BY-SA 3.0) only for words WordNet misses.
- Borrowing from linked family members for spelling variants such as `Humungous`/`Humongous`.

The result is `web/data/dictionary.json`, trimmed to your words. The app never fetches anything at runtime. Use `--skip-wiktionary` for a build with no network access at all.

Rebuild the pack and re-import your notes after changing the dictionary.

## Web definitions (local file)

You can fetch definitions from public dictionary pages once and import the resulting JSON, keeping the app itself offline. The fetcher and its output never enter git or the Docker image.

```bash
python3 - <<'PY'
from pathlib import Path
words = ["Ubiquitous", "Freudian slip"]  # your list, one per line
Path("wordlist.txt").write_text("\n".join(words) + "\n")
PY
python3 scripts/fetch_web_definitions.py
```

This writes `definitions-from-web.json` (gitignored, Merriam-Webster first, Cambridge second). In the app's **Import** view choose **Import definitions JSON** and select that file. It contains, per word:

- definitions with example sentences from both dictionaries
- **CEFR level** where Cambridge provides one (A1–C2)
- **phonetics (IPA)** and embedded **audio pronunciation** (data URIs, so playback works offline)

Imported packs are stored in IndexedDB and labeled by source. Fetched pages and audio are cached under `/tmp/opencode/dictpages` so re-running avoids repeat requests.

### WordNet pack

A standalone, fully offline WordNet export can be generated without network access:

```bash
python3 scripts/export_wordnet.py
```

This writes `wordnet-offline.json` (gitignored) with every sense, definition, example, synonym and part of speech for your words. Import it with **Import WordNet JSON** in the app. It is merged ahead of the built-in generated pack.

## Flagged words

An entry is flagged when no offline source can define it, or when a meaning came from Wiktionary/a family member and needs verification. Flagged entries stay in daily practice as **self-rating** cards. The **Flagged** view lets you add a meaning by hand (stored in the browser) or export the list as JSON for checking elsewhere.

## Practice

- Daily queue: overdue reviews first, then new words, up to the configured daily limit.
- Grading: Again / Hard / Good / Easy, with SM-2-style intervals and ease factors.
- Modes: flashcards, type the word, multiple choice, fill in the blank. Words without meanings fall back to flashcards.
- Keyboard: Space reveals a flashcard, 1–4 grade a card, Enter checks a typed answer.
- **Reading** view generates template-based passages (report, academic paragraph, narrative, opinion, field notes) with target words highlighted, a glossary, and an optional read-aloud toggle.

Progress, streak, saved meanings, settings and passages live in browser `localStorage`. The word list lives in `web/data/snapshot.json`. Use **Settings → Export JSON** for a full backup.

## Layout

- `engine/parser.py` — line parsing, deduplication, family grouping, preview report
- `engine/enrich.py` — attaches dictionary senses and flags
- `server.py` — localhost static server and `/api/import`, `/api/commit`, `/api/sync`
- `scripts/build_dictionary.py` — offline dictionary pack builder
- `web/` — the webapp
- `fixtures/sample_note.txt` — the real note used as the parser fixture
- `vendor/` — WordNet source data for rebuilding the dictionary

## Quick checks

```bash
python3 -m engine.parser fixtures/sample_note.txt
python3 engine/enrich.py
```
