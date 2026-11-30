"""Export a standalone, offline WordNet pack for import into the app.

Reads vendor/english-wordnet-2025-plus-json.zip and your word list, and writes
wordnet-offline.json (gitignored). No network access is used.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.parser import key_for  # noqa: E402

WORDNET_ZIP = ROOT / "vendor" / "english-wordnet-2025-plus-json.zip"
WORDLIST = ROOT / "wordlist.txt"
OUTPUT = ROOT / "wordnet-offline.json"
POS_NAMES = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}
TAG_RE = re.compile(r"<[^>]+>")


def clean(value) -> str:
    if isinstance(value, dict):
        value = value.get("text") or value.get("definition") or ""
    if not isinstance(value, str):
        return ""
    return " ".join(TAG_RE.sub("", value).split())


def variants(key: str) -> set[str]:
    return {key, key.replace(" ", "_"), key.replace("-", " "), key.replace("-", "_"), key.replace(",", "")}


def candidates(key: str) -> set[str]:
    result = variants(key)
    for suffix in ("ness", "ation", "ion", "ing", "ed", "er", "or", "ly", "s"):
        if key.endswith(suffix) and len(key) - len(suffix) >= 3:
            base = key[: -len(suffix)]
            result.update({base, base + "e", base + "y"})
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=Path, default=WORDLIST)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    if not WORDNET_ZIP.exists():
        print(f"Missing {WORDNET_ZIP}", file=sys.stderr)
        return 1

    heads: dict[str, str] = {}
    for line in args.list.read_text(encoding="utf-8").splitlines():
        head = re.sub(r"\s*\([^)]*\)\s*$", "", line).strip()
        key = key_for(head)
        if key:
            heads.setdefault(key, head)

    candidate_map: dict[str, set[str]] = defaultdict(set)
    for key in heads:
        for candidate in candidates(key):
            candidate_map[candidate].add(key)

    raw: dict[str, dict[str, dict]] = defaultdict(dict)
    needed: set[str] = set()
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
                        needed.add(synset)
                        for owner in owners:
                            raw[owner][synset] = {"pos": pos, "synset": synset, "derived_from": lemma if lemma != owner else ""}

        synsets: dict[str, dict] = {}
        for name in archive.namelist():
            if not name.endswith(".json") or name.startswith("entries-") or name == "frames.json":
                continue
            data = json.loads(archive.read(name))
            for synset_id in needed.intersection(data):
                synsets[synset_id] = data[synset_id]

    words: dict[str, list[dict]] = {}
    for key, senses in raw.items():
        collected = []
        for meta in senses.values():
            synset = synsets.get(meta["synset"], {})
            definition = " ".join(clean(item) for item in synset.get("definition", [])).strip()
            if not definition:
                continue
            collected.append({
                "source": "wordnet",
                "pos": POS_NAMES.get(meta["pos"], meta["pos"]),
                "definition": definition,
                "examples": [clean(item) for item in synset.get("example", []) if clean(item)],
                "synonyms": [item for item in synset.get("members", []) if item.lower() != key.lower()],
                "derived_from": meta["derived_from"],
                "needs_check": False,
            })
        if collected:
            words[key] = collected

    pack = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "name": "Open English WordNet 2025+ (offline export)",
        "license": "CC BY 4.0 — https://en-word.net/",
        "words": words,
    }
    args.output.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {args.output}: {len(words)}/{len(heads)} words, {sum(map(len, words.values()))} senses", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
