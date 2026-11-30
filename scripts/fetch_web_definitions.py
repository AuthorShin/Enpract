"""Build a LOCAL definitions file from public dictionary pages.

This is a one-off developer tool. Its output (definitions-from-web.json) is
gitignored and is meant to be imported into the app from your own machine.
The app itself never makes network requests.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.parser import key_for  # noqa: E402

DEFAULT_LIST = ROOT / "wordlist.txt"
DEFAULT_OUTPUT = ROOT / "definitions-from-web.json"
JINA_MW = "https://r.jina.ai/https://www.merriam-webster.com/dictionary/"
CAMBRIDGE = "https://dictionary.cambridge.org/dictionary/english/"
USER_AGENT = "curl/8.0"
BROWSER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

SKIP_PREFIXES = (
    "take our", "quiz", "from the", "see ", "recent examples", "examples are",
    "word history", "synonyms", "cite this", "learn more", "published",
    "simple definition", "etymology", "first known use", "related", "more example",
)


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = text.replace("*", "").replace("_", "")
    return html.unescape(" ".join(text.split())).strip()


def slug(word: str) -> str:
    value = re.sub(r"['’]", "-", word.lower())
    return re.sub(r"[^a-z0-9]+", "-", value).strip("-")


def fetch(url: str, timeout: int = 30, extra_headers: dict | None = None, user_agent: str = USER_AGENT) -> str:
    headers = {"User-Agent": user_agent}
    headers.update(extra_headers or {})
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - retry with backoff
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    return ""


def parse_mw(markdown: str) -> list[dict]:
    lines = markdown.splitlines()
    senses: list[dict] = []
    current_pos = ""
    definitions: set[str] = set()

    for index, line in enumerate(lines):
        stripped = line.strip()
        pos_match = re.match(r"^## \[([A-Za-z]+)\]\(", stripped)
        if pos_match:
            current_pos = pos_match.group(1).lower()
            continue
        if stripped.startswith(("## Did you know", "## Synonyms", "## Examples", "## Word History")):
            break
        if "**:**" not in stripped:
            continue
        parts = stripped.split("**:**")[1:]
        for raw_definition in parts:
            definition = clean(raw_definition).strip(" :")
            if len(definition) < 6 or definition.lower() in definitions:
                continue
            definitions.add(definition.lower())

            examples = []
            for lookahead in lines[index + 1: index + 8]:
                candidate = clean(lookahead).strip(" :")
                if not candidate or candidate.startswith(("#", "*", "[", "**")):
                    continue
                if candidate.lower().startswith(SKIP_PREFIXES) or "http" in candidate:
                    continue
                if len(candidate) > 180 or (" " not in candidate and len(candidate) < 14):
                    continue
                examples.append(candidate)
                if len(examples) == 2:
                    break

            senses.append({
                "pos": current_pos,
                "definition": definition,
                "examples": examples,
            })
            if len(senses) >= 4:
                break
        if len(senses) >= 4:
            break
    return senses


def parse_cambridge(page: str) -> list[dict]:
    definitions = [
        clean(match.group(1)).strip(" :")
        for match in re.finditer(r'<div class="def ddef_d db"[^>]*>(.*?)</div>', page, re.S)
    ]
    definitions = [item for item in definitions if len(item) >= 6][:4]
    if not definitions:
        return []

    pos_match = re.search(r'<span class="pos dpos"[^>]*>(.*?)</span>', page, re.S)
    pos = clean(pos_match.group(1)) if pos_match else ""
    examples = [
        clean(match.group(1)).strip(" :")
        for match in re.finditer(r'<[^>]+class="examp dexamp"[^>]*>(.*?)</(?:span|div)>', page, re.S)
    ]
    examples = [item for item in examples if len(item) >= 6][:4]

    senses = []
    for index, definition in enumerate(definitions):
        senses.append({
            "pos": pos,
            "definition": definition,
            "examples": examples[index * 2: index * 2 + 2],
        })
    return senses


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=Path, default=DEFAULT_LIST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--delay", type=float, default=0.35)
    parser.add_argument("--limit", type=int, default=0, help="stop after N words (for testing)")
    args = parser.parse_args()

    if not args.list.exists():
        print(f"Missing word list: {args.list}", file=sys.stderr)
        return 1

    heads: dict[str, str] = {}
    for line in args.list.read_text(encoding="utf-8").splitlines():
        head = re.sub(r"\s*\([^)]*\)\s*$", "", line).strip()
        key = key_for(head)
        if key:
            heads.setdefault(key, head)

    keys = sorted(heads)
    if args.limit:
        keys = keys[: args.limit]
    print(f"Fetching {len(keys)} unique entries…", file=sys.stderr)

    result = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "note": "Local personal-use cache from public dictionary pages. Do not commit.",
        "sources": [
            {"name": "Merriam-Webster", "url": "https://www.merriam-webster.com/dictionary/"},
            {"name": "Cambridge Dictionary", "url": "https://dictionary.cambridge.org/dictionary/english/"},
        ],
        "words": {},
        "failures": {},
    }

    def save() -> None:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    for index, key in enumerate(keys, 1):
        word = slug(heads[key])
        entry: dict = {"head": heads[key], "mw": [], "cambridge": []}
        failures = []

        try:
            entry["mw"] = parse_mw(fetch(
                JINA_MW + urllib.parse.quote(word, safe=""),
                extra_headers={"x-no-cache": "true"},
            ))
        except Exception as exc:  # noqa: BLE001
            failures.append(f"MW: {exc}")
        time.sleep(args.delay)

        try:
            entry["cambridge"] = parse_cambridge(fetch(
                CAMBRIDGE + urllib.parse.quote(word, safe=""),
                user_agent=BROWSER_AGENT,
            ))
        except Exception as exc:  # noqa: BLE001
            failures.append(f"Cambridge: {exc}")

        result["words"][key] = entry
        if failures:
            result["failures"][key] = "; ".join(failures)
        if not entry["mw"] and not entry["cambridge"]:
            result["failures"][key] = (result["failures"].get(key, "") + " no definitions found").strip()

        if index % 10 == 0:
            save()
            found = sum(1 for value in result["words"].values() if value["mw"] or value["cambridge"])
            print(f"  {index}/{len(keys)} · {found} with definitions", file=sys.stderr)
        time.sleep(args.delay)

    save()
    found = sum(1 for value in result["words"].values() if value["mw"] or value["cambridge"])
    print(f"Wrote {args.output} — {found}/{len(keys)} entries have definitions", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
