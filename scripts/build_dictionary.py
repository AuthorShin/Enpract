"""Build a trimmed, offline dictionary pack for the words in a snapshot.

Sources (used at BUILD time only — the app never makes network requests):
  * Open English WordNet 2025+ — CC BY 4.0
  * English Wiktionary (only for words WordNet misses) — CC BY-SA 3.0

Place english-wordnet-2025-plus-json.zip in vendor/ before running.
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
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.parser import stem  # noqa: E402

WORDNET_ZIP = ROOT / "vendor" / "english-wordnet-2025-plus-json.zip"
SNAPSHOT = ROOT / "web" / "data" / "snapshot.json"
OUTPUT = ROOT / "web" / "data" / "dictionary.json"
WIKTIONARY = "https://en.wiktionary.org/api/rest_v1/page/definition/"
POS_NAMES = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}
TAG_RE = re.compile(r"<[^>]+>")


def clean(value) -> str:
    if isinstance(value, dict):
        value = value.get("text") or value.get("definition") or ""
    if not isinstance(value, str):
        return ""
    return html.unescape(TAG_RE.sub("", value)).strip()


def lemma_variants(key: str) -> set[str]:
    return {
        key,
        key.replace(" ", "_"),
        key.replace("-", " "),
        key.replace("-", "_"),
        key.replace(",", ""),
        key.replace(", ", " "),
    }


def lemma_candidates(key: str) -> set[str]:
    candidates = lemma_variants(key)
    candidates.add(stem(key))
    suffixes = ("ness", "ation", "ion", "ing", "ed", "er", "or", "ly", "s")
    for suffix in suffixes:
        if key.endswith(suffix) and len(key) - len(suffix) >= 3:
            base = key[: -len(suffix)]
            candidates.update({base, base + "e", base + "y"})
    return {item for item in candidates if item}


def load_wordnet(keys: set[str]) -> dict[str, list[dict]]:
    if not WORDNET_ZIP.exists():
        print(f"Missing {WORDNET_ZIP}", file=sys.stderr)
        return {}

    candidate_map: dict[str, set[str]] = defaultdict(set)
    for key in keys:
        for candidate in lemma_candidates(key):
            candidate_map[candidate].add(key)

    raw_senses: dict[str, dict[str, dict]] = defaultdict(dict)
    needed_synsets: set[str] = set()
    with zipfile.ZipFile(WORDNET_ZIP) as archive:
        for name in archive.namelist():
            if not name.startswith("entries-") or not name.endswith(".json"):
                continue
            data = json.loads(archive.read(name))
            for lemma, payload in data.items():
                owners = candidate_map.get(lemma)
                if not owners:
                    continue
                for pos, body in payload.items():
                    for sense in body.get("sense", []):
                        synset = sense.get("synset")
                        if not synset:
                            continue
                        needed_synsets.add(synset)
                        for owner in owners:
                            raw_senses[owner][synset] = {
                                "pos": pos,
                                "synset": synset,
                                "derived_from": lemma if lemma != owner else "",
                            }

        synsets: dict[str, dict] = {}
        for name in archive.namelist():
            if not name.endswith(".json") or name.startswith("entries-") or name == "frames.json":
                continue
            data = json.loads(archive.read(name))
            for synset_id in needed_synsets.intersection(data):
                synsets[synset_id] = data[synset_id]

    result: dict[str, list[dict]] = {}
    for key, senses in raw_senses.items():
        collected: list[dict] = []
        for meta in senses.values():
            synset = synsets.get(meta["synset"], {})
            definition = " ".join(clean(item) for item in synset.get("definition", [])).strip()
            if not definition:
                continue
            collected.append({
                "source": "wordnet",
                "pos": POS_NAMES.get(meta["pos"], meta["pos"]),
                "definition": definition,
                "examples": [clean(item) for item in synset.get("example", []) if clean(item)][:3],
                "synonyms": [member for member in synset.get("members", []) if member.lower() != key.lower()][:5],
                "derived_from": meta["derived_from"],
                "needs_check": False,
            })
            if len(collected) >= 3:
                break
        if collected:
            result[key] = collected
    return result


def borrow_from_families(words: dict[str, list[dict]], entries: list[dict]) -> None:
    """Use a related family member's meaning for variants like humungous."""
    by_family: dict[str, list[str]] = defaultdict(list)
    for entry in entries:
        by_family[entry.get("family", entry["key"])].append(entry["key"])

    for family, members in by_family.items():
        donors = [member for member in members if member in words]
        if not donors:
            continue
        for member in members:
            if member in words:
                continue
            borrowed = []
            for sense in words[donors[0]][:2]:
                item = dict(sense)
                item["source"] = "family"
                item["derived_from"] = donors[0]
                item["needs_check"] = True
                borrowed.append(item)
            words[member] = borrowed


def wiktionary_titles(key: str) -> list[str]:
    return list(dict.fromkeys([key, key.title()]))


def fetch_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "Lexicon offline dictionary builder/0.1"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except Exception:  # noqa: BLE001 - retry rate limits, report other failures later
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    return {}


def load_wiktionary(keys: list[str]) -> tuple[dict[str, list[dict]], dict[str, str]]:
    result: dict[str, list[dict]] = {}
    failures: dict[str, str] = {}
    for index, key in enumerate(keys):
        senses: list[dict] = []
        for title in wiktionary_titles(key):
            url = WIKTIONARY + urllib.parse.quote(title, safe="")
            try:
                data = fetch_json(url)
            except Exception as exc:  # noqa: BLE001 - report and continue
                failures[key] = str(exc)
                continue
            for section in data.get("en", []):
                part_of_speech = section.get("partOfSpeech", "")
                for item in section.get("definitions", []):
                    definition = clean(item.get("definition", ""))
                    if not definition or len(definition) < 8:
                        continue
                    examples = []
                    items = item.get("parsedExamples", []) + [{"example": value} for value in item.get("examples", [])]
                    for example in items:
                        text = clean(example.get("example", ""))
                        if text:
                            examples.append(text)
                    senses.append({
                        "source": "wiktionary",
                        "pos": part_of_speech,
                        "definition": definition,
                        "examples": examples[:2],
                        "synonyms": [],
                        "derived_from": "",
                        "needs_check": True,
                    })
                    if len(senses) >= 2:
                        break
                if len(senses) >= 2:
                    break
            if senses:
                break
        if senses:
            result[key] = senses
            failures.pop(key, None)
        else:
            failures.setdefault(key, "no English definition found")
        if index % 20 == 0:
            print(f"  Wiktionary {index + 1}/{len(keys)}", file=sys.stderr)
        time.sleep(0.7)
    return result, failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-wiktionary", action="store_true", help="use only WordNet and families (fully offline build)")
    args = parser.parse_args()

    if not SNAPSHOT.exists():
        print(f"Missing snapshot: {SNAPSHOT}. Import notes first.", file=sys.stderr)
        return 1
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    entries = snapshot["entries"]
    keys = sorted({entry["key"] for entry in entries})
    print(f"Building dictionary for {len(keys)} entries…", file=sys.stderr)

    words = load_wordnet(set(keys))
    print(f"  WordNet resolved: {len(words)}", file=sys.stderr)

    before = len(words)
    borrow_from_families(words, entries)
    print(f"  Family borrows: {len(words) - before}", file=sys.stderr)

    unresolved = [key for key in keys if key not in words]
    failures: dict[str, str] = {}
    if unresolved and not args.skip_wiktionary:
        print(f"  Asking Wiktionary about {len(unresolved)} unresolved entries…", file=sys.stderr)
        extra, failures = load_wiktionary(unresolved)
        words.update(extra)
        print(f"  Wiktionary resolved: {len(extra)}", file=sys.stderr)

    pack = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "attributions": [
            {"name": "Open English WordNet 2025+", "license": "CC BY 4.0", "url": "https://en-word.net/"},
            {"name": "English Wiktionary", "license": "CC BY-SA 3.0", "url": "https://en.wiktionary.org/"},
        ],
        "words": words,
        "unresolved": sorted(set(unresolved) - set(words)),
        "failures": failures,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size // 1024} KiB)", file=sys.stderr)
    print(f"Resolved {len(words)}/{len(keys)}; unresolved: {len(pack['unresolved'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
