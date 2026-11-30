"""Parse plain-text vocabulary notes into structured entries.

This module is the single source of truth for note parsing. It is used by the
local helper server for both live ETAPI sync and manual text import.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

CONTEXT_RE = re.compile(r"^(?P<head>.*?)\s*\((?P<context>.*)\)\s*$")
LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*\u2022\u2023\u25e6]|\d+[.)]|#{1,6})\s+")
APOSTROPHE_RE = re.compile("[\u2019`\u02bc]")

# Ordered longest-first so that e.g. "-ation" wins over "-ion".
SUFFIXES = tuple(
    sorted(
        {
            "ations", "ation", "ously", "fulness", "ingly", "ments", "ment",
            "ities", "ity", "ness", "ings", "ing", "edly", "ed", "ers", "er",
            "ors", "or", "ions", "ion", "ences", "ence", "ents", "ent", "ism",
            "als", "al", "ives", "ive", "ably", "able", "ful", "less", "ly", "s",
        },
        key=len,
        reverse=True,
    )
)

BLOCK_TAGS = {
    "p", "div", "li", "br", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5",
    "h6", "blockquote", "section", "article", "table", "ul", "ol", "pre",
}


@dataclass
class Entry:
    id: str
    head: str
    key: str
    context: str = ""
    source_line: int = 0
    source_note: str = ""
    occurrences: int = 1
    word_count: int = 1
    family: str = ""
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip().lower()
    text = APOSTROPHE_RE.sub("'", text)
    return re.sub(r"\s+", " ", text)


def key_for(head: str) -> str:
    return normalize(head).strip(" .,:;!?\"“”()[]{}")


def stem(word: str) -> str:
    """Crude but predictable morphological stem used for family grouping."""
    current = word
    for _ in range(3):
        for suffix in SUFFIXES:
            if current.endswith(suffix) and len(current) - len(suffix) >= 4:
                candidate = current[: -len(suffix)]
                if candidate != current:
                    current = candidate
                    break
        else:
            break
    return current


def edit_distance(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 99
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def looks_related(a: str, b: str) -> bool:
    if a == b:
        return True
    shortest, longest = sorted((a, b), key=len)
    if len(shortest) >= 5 and longest.startswith(shortest) and len(longest) - len(shortest) <= 2:
        return True
    if len(shortest) >= 7 and edit_distance(a, b) <= 1:
        return True
    return False


class _LineExtractor(HTMLParser):
    """Extract one text line per block element from Trilium note HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self.lines: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def _flush(self) -> None:
        text = "".join(self._parts).strip()
        if text:
            self.lines.append(text)
        self._parts = []

    def result(self) -> list[str]:
        self._flush()
        return self.lines


def html_to_lines(html: str) -> list[str]:
    parser = _LineExtractor()
    parser.feed(html)
    parser.close()
    return parser.lines


def parse_lines(
    lines: Iterable[str],
    note_name: str = "",
    alias_groups: list[list[str]] | None = None,
) -> tuple[list[Entry], dict]:
    """Parse raw note lines into deduplicated entries and preview statistics."""
    entries: dict[str, Entry] = {}
    stats: Counter = Counter()

    for line_number, raw in enumerate(lines, 1):
        line = LIST_PREFIX_RE.sub("", raw).strip()
        if not line:
            stats["blank_lines"] += 1
            continue
        if line.startswith(("<!--", "```", "===", "---")):
            stats["ignored_lines"] += 1
            continue

        stats["nonempty_lines"] += 1
        match = CONTEXT_RE.match(line)
        if match:
            head = match.group("head").strip()
            context = match.group("context").strip()
        else:
            head, context = line, ""

        key = key_for(head)
        if not key:
            stats["ignored_lines"] += 1
            continue

        if key in entries:
            stats["exact_duplicates"] += 1
            existing = entries[key]
            existing.occurrences += 1
            if context and not existing.context:
                existing.context = context
            continue

        flags: list[str] = []
        word_count = len(head.split())
        if word_count >= 5:
            flags.append("review_long_phrase")
        entries[key] = Entry(
            id=key,
            head=head,
            key=key,
            context=context,
            source_line=line_number,
            source_note=note_name,
            occurrences=1,
            word_count=word_count,
            flags=flags,
        )

    assign_families(list(entries.values()), alias_groups or [])
    return list(entries.values()), dict(stats)


def assign_families(entries: list[Entry], alias_groups: list[list[str]]) -> None:
    """Group spelling variants and derived forms into families."""
    parent = {entry.key: entry.key for entry in entries}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_key = {entry.key: entry for entry in entries}
    for group in alias_groups:
        keys = [key_for(item) for item in group]
        known = [key for key in keys if key in by_key]
        for key in known[1:]:
            union(known[0], key)

    stems = {entry.key: stem(entry.key) for entry in entries}
    buckets: dict[str, list[str]] = defaultdict(list)
    for key, value in stems.items():
        buckets[value[:3]].append(key)

    for bucket in buckets.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                if find(a) == find(b):
                    continue
                if looks_related(stems[a], stems[b]):
                    union(a, b)

    families: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        families[find(entry.key)].append(entry)

    for root, members in families.items():
        members.sort(key=lambda item: item.source_line)
        label = members[0].head
        for entry in members:
            entry.family = label


def preview(entries: list[Entry], stats: dict) -> dict:
    """Build the human-readable report shown before an import is committed."""
    families: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        families[entry.family].append(entry)

    grouped = [family for family in families.values() if len(family) > 1]
    return {
        "stats": {
            "nonempty_lines": stats.get("nonempty_lines", 0),
            "blank_lines": stats.get("blank_lines", 0),
            "ignored_lines": stats.get("ignored_lines", 0),
            "unique_entries": len(entries),
            "exact_duplicates": stats.get("exact_duplicates", 0),
            "with_context": sum(1 for entry in entries if entry.context),
            "multiword_entries": sum(1 for entry in entries if entry.word_count > 1),
            "families": len(families),
            "grouped_entries": sum(len(family) for family in grouped),
            "review_flags": sum(1 for entry in entries if entry.flags),
        },
        "largest_families": [
            {"label": family[0].family, "members": [item.head for item in family]}
            for family in sorted(grouped, key=len, reverse=True)[:12]
        ],
        "review_entries": [
            {"head": entry.head, "line": entry.source_line, "flags": entry.flags}
            for entry in entries
            if entry.flags
        ],
        "sample": [entry.to_dict() for entry in entries[:12]],
    }


def parse_text(text: str, note_name: str = "", alias_groups: list[list[str]] | None = None) -> dict:
    entries, stats = parse_lines(text.splitlines(), note_name, alias_groups)
    return {"entries": [entry.to_dict() for entry in entries], "preview": preview(entries, stats)}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python3 -m engine.parser <note.txt>", file=sys.stderr)
        return 2
    text = Path(argv[1]).read_text(encoding="utf-8")
    result = parse_text(text, Path(argv[1]).name)
    print(json.dumps(result["preview"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
