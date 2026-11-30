"""Build a LOCAL definitions file from public dictionary pages.

One-off developer tool. Output (definitions-from-web.json) is gitignored and
meant to be imported into the app from your own machine. The app never
makes network requests. Fetched pages/audio are cached under /tmp so the
script can be re-run without hammering the sites.
"""
from __future__ import annotations

import argparse
import base64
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
CACHE = Path("/tmp/opencode/dictpages")
JINA_MW = "https://r.jina.ai/https://www.merriam-webster.com/dictionary/"
CAMBRIDGE = "https://dictionary.cambridge.org/dictionary/english/"
MW_MEDIA = "https://media.merriam-webster.com/audio/prons/en/us/mp3/"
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


def fetch(url: str, timeout: int = 30, extra_headers: dict | None = None, user_agent: str = USER_AGENT) -> bytes:
    headers = {"User-Agent": user_agent}
    headers.update(extra_headers or {})
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception:  # noqa: BLE001
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    return b""


def cached_page(key: str, kind: str, url: str, user_agent: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{key}.{kind}"
    if path.exists():
        return path.read_text(encoding="utf-8", errors="replace")
    content = fetch(url, extra_headers={"x-no-cache": "true"} if kind == "mw" else None, user_agent=user_agent).decode("utf-8", errors="replace")
    path.write_text(content, encoding="utf-8")
    return content


def data_uri(path: Path) -> str:
    return "data:audio/mpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def download_audio(key: str, label: str, url: str, user_agent: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{key}-{label}.mp3"
    if not path.exists():
        try:
            raw = fetch(url, user_agent=user_agent)
            if len(raw) < 500 or not raw.startswith(b"\xff\xfb") and b"ID3" not in raw[:16]:
                return ""
            path.write_bytes(raw)
        except Exception:  # noqa: BLE001
            return ""
    return data_uri(path)


def parse_mw(markdown: str) -> tuple[list[dict], list[str], list[str]]:
    lines = markdown.splitlines()
    senses: list[dict] = []
    current_pos = ""
    definitions: set[str] = set()
    phonetics: list[str] = []
    audio_urls: list[str] = []

    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("# ") and not phonetics:
            for lookahead in lines[index + 1: index + 12]:
                match = re.search(r"\[([^\[\]]{2,48})\]", lookahead.strip())
                if match and re.search(r"[\u0250-\u02ffːˈˌəɹ]", match.group(1)):
                    phonetics.append(match.group(1))
                    if len(phonetics) >= 2:
                        break
        if len(audio_urls) < 2:
            for match in re.finditer(r"\?pronunciation&lang=en_us&dir=([a-z0-9]+)&file=([a-z0-9]+)", line):
                audio_urls.append(MW_MEDIA + match.group(1) + "/" + match.group(2) + ".mp3")

        pos_match = re.match(r"^## \[([A-Za-z]+)\]\(", stripped)
        if pos_match:
            current_pos = pos_match.group(1).lower()
            continue
        if stripped.startswith(("## Did you know", "## Synonyms", "## Examples", "## Word History")):
            break
        if "**:**" not in stripped:
            continue

        for raw_definition in stripped.split("**:**")[1:]:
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
                if len(examples) == 3:
                    break
            senses.append({"pos": current_pos, "definition": definition, "examples": examples})
            if len(senses) >= 4:
                break
        if len(senses) >= 4:
            break
    return senses, phonetics, audio_urls[:2]


def parse_cambridge(page: str) -> tuple[list[dict], list[tuple[str, str]], list[tuple[str, str]]]:
    # Ignore "Word of the Day" and footer blocks at the end of the page.
    page = page.split("Word of the Day")[0]
    senses: list[dict] = []
    definition_blocks = list(re.finditer(r'<div class="def ddef_d db"[^>]*>(.*?)</div>', page, re.S))
    level_pattern = re.compile(r'<span class="epp-xref dxref ([ABC][12])">\1</span>')
    pos_match = re.search(r'<span class="pos dpos"[^>]*>(.*?)</span>', page, re.S)
    pos = clean(pos_match.group(1)) if pos_match else ""
    examples = [
        clean(match.group(1)).strip(" :")
        for match in re.finditer(r'<[^>]+class="examp dexamp"[^>]*>(.*?)</(?:span|div)>', page, re.S)
    ]
    examples = [item for item in examples if len(item) >= 6]

    for index, block in enumerate(definition_blocks[:4]):
        definition = clean(block.group(1)).strip(" :")
        if len(definition) < 6:
            continue
        window = page[max(0, block.start() - 600): block.start()]
        levels = level_pattern.findall(window)
        senses.append({
            "pos": pos,
            "definition": definition,
            "examples": examples[index * 2: index * 2 + 2],
            "cefr": levels[-1] if levels else "",
        })

    phonetics: list[tuple[str, str]] = []
    seen_regions: set[str] = set()
    for match in re.finditer(r'<span class="ipa dipa[^"]*">([^<]+)</span>', page):
        before = page[max(0, match.start() - 1200): match.start()]
        region = "us" if 'class="us dpron-i' in before else "uk" if 'class="uk dpron-i' in before else ""
        ipa = clean(match.group(1))
        if ipa and region and region not in seen_regions:
            phonetics.append((region, ipa))
            seen_regions.add(region)

    audio: list[tuple[str, str]] = []
    seen_audio: set[str] = set()
    for match in re.finditer(r'<source type="audio/mpeg" src="([^"]+)"', page):
        before = page[max(0, match.start() - 1200): match.start()]
        region = "us" if 'class="us dpron-i' in before else "uk" if 'class="uk dpron-i' in before else ""
        if not region or region in seen_audio:
            continue
        audio.append((region, match.group(1)))
        seen_audio.add(region)
        if len(audio) >= 2:
            break
    return senses, phonetics[:2], audio


def best_cefr(senses: list[dict]) -> str:
    order = ["A1", "A2", "B1", "B2", "C1", "C2"]
    found = [sense["cefr"] for sense in senses if sense.get("cefr")]
    return max(found, key=order.index) if found else ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=Path, default=DEFAULT_LIST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--delay", type=float, default=0.12)
    parser.add_argument("--limit", type=int, default=0)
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
        entry: dict = {
            "head": heads[key], "mw": [], "cambridge": [], "cefr": "",
            "phonetics": [], "failures": [],
        }
        failures = []

        try:
            page = cached_page(key, "mw", JINA_MW + urllib.parse.quote(word, safe=""), USER_AGENT)
            senses, ipas, audio_urls = parse_mw(page)
            entry["mw"] = senses
            for ipa in ipas:
                entry["phonetics"].append({"source": "Merriam-Webster", "region": "us", "ipa": ipa, "audio": ""})
            for audio_url in audio_urls:
                audio = download_audio(key, "mw", audio_url, USER_AGENT)
                if audio:
                    if not entry["phonetics"]:
                        entry["phonetics"].append({"source": "Merriam-Webster", "region": "us", "ipa": "", "audio": audio})
                    else:
                        entry["phonetics"][0]["audio"] = audio
        except Exception as exc:  # noqa: BLE001
            failures.append(f"MW: {exc}")
        time.sleep(args.delay)

        try:
            page = cached_page(key, "cam", CAMBRIDGE + urllib.parse.quote(word, safe=""), BROWSER_AGENT)
            senses, ipas, audio_urls = parse_cambridge(page)
            entry["cambridge"] = senses
            entry["cefr"] = best_cefr(senses)
            for region, ipa in ipas:
                entry["phonetics"].append({"source": "Cambridge", "region": region, "ipa": ipa, "audio": ""})
            for region, url in audio_urls:
                audio = download_audio(key, region or "uk", "https://dictionary.cambridge.org" + url if url.startswith("/") else url, BROWSER_AGENT)
                if not audio:
                    continue
                match = next((item for item in entry["phonetics"] if item["source"] == "Cambridge" and item["region"] == region and not item["audio"]), None)
                if not match:
                    match = next((item for item in entry["phonetics"] if item["source"] == "Cambridge" and not item["audio"]), None)
                if match:
                    match["audio"] = audio
                else:
                    entry["phonetics"].append({"source": "Cambridge", "region": region, "ipa": "", "audio": audio})
        except Exception as exc:  # noqa: BLE001
            failures.append(f"Cambridge: {exc}")

        entry["phonetics"] = [item for item in entry["phonetics"] if item["ipa"] or item["audio"]][:5]
        result["words"][key] = entry
        if failures:
            result["failures"][key] = "; ".join(failures)
        elif not entry["mw"] and not entry["cambridge"]:
            result["failures"][key] = "no definitions found"

        if index % 10 == 0:
            save()
            found = sum(1 for value in result["words"].values() if value["mw"] or value["cambridge"])
            print(f"  {index}/{len(keys)} · {found} with definitions", file=sys.stderr)
        time.sleep(args.delay)

    save()
    found = sum(1 for value in result["words"].values() if value["mw"] or value["cambridge"])
    print(f"Wrote {args.output} — {found}/{len(keys)} entries with definitions", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
