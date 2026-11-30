"""Attach offline dictionary senses to parsed entries and flag uncertain ones."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DICTIONARY = ROOT / "web" / "data" / "dictionary.json"


def load_dictionary() -> dict:
    if not DICTIONARY.exists():
        return {}
    try:
        return json.loads(DICTIONARY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def enrich_snapshot(snapshot: dict) -> dict:
    pack = load_dictionary()
    words = pack.get("words", {})
    flags = []

    for entry in snapshot.get("entries", []):
        senses = words.get(entry["key"], [])
        entry["senses"] = senses
        entry.pop("flag_reason", None)

        if not senses:
            entry["flag_reason"] = "no_offline_definition"
        elif any(sense.get("needs_check") for sense in senses):
            entry["flag_reason"] = "definition_needs_check"

        if entry.get("flag_reason") or entry.get("flags"):
            flags.append({
                "id": entry["id"],
                "head": entry["head"],
                "family": entry.get("family", ""),
                "reason": entry.get("flag_reason", ""),
                "parser_flags": entry.get("flags", []),
            })

    snapshot["flags"] = flags
    snapshot["dictionary"] = {
        "generated_at": pack.get("generated_at", ""),
        "attributions": pack.get("attributions", []),
        "resolved": len(words),
    }
    return snapshot


def enrich_file(path: Path) -> dict:
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    snapshot = enrich_snapshot(snapshot)
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


if __name__ == "__main__":
    result = enrich_file(ROOT / "web" / "data" / "snapshot.json")
    print(f"Enriched {len(result['entries'])} entries; flagged {len(result['flags'])}")
