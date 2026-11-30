"""Local-only helper server for the vocabulary trainer.

Serves the webapp on localhost and exposes endpoints for parsing notes and
syncing from Trilium ETAPI. The ETAPI token never leaves this process.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from engine.enrich import enrich_snapshot
from engine.parser import html_to_lines, parse_text

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = WEB / "data"
CONFIG = ROOT / "config.json"
SNAPSHOT = DATA / "snapshot.json"
HOST = os.environ.get("LEXICON_HOST", "127.0.0.1")
PORT = int(os.environ.get("LEXICON_PORT", "8765"))

MAX_BODY = 16 * 1024 * 1024


def load_config() -> dict:
    config: dict = {}
    if CONFIG.exists():
        try:
            config = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read config.json: {exc}", file=sys.stderr)

    for key, variable in (("trilium_url", "TRILIUM_URL"), ("etapi_token", "ETAPI_TOKEN")):
        if os.environ.get(variable):
            config[key] = os.environ[variable]
    if os.environ.get("NOTE_IDS"):
        config["note_ids"] = [item.strip() for item in os.environ["NOTE_IDS"].split(",") if item.strip()]
    return config


def snapshot_meta() -> dict:
    if not SNAPSHOT.exists():
        return {"exists": False}
    try:
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"exists": False}
    return {
        "exists": True,
        "updated_at": data.get("updated_at", ""),
        "sources": data.get("sources", []),
        "entry_count": len(data.get("entries", [])),
        "flag_count": len(data.get("flags", [])),
    }


def fetch_note(base_url: str, token: str, note_id: str) -> str:
    url = f"{base_url.rstrip('/')}/etapi/notes/{note_id}/content"
    request = urllib.request.Request(url, headers={"Authorization": token})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def sync_from_trilium(config: dict) -> dict:
    base_url = config.get("trilium_url", "")
    token = config.get("etapi_token", "")
    note_ids = config.get("note_ids", [])
    if not base_url or not token or not note_ids:
        raise ValueError("config.json needs trilium_url, etapi_token and note_ids")

    all_entries: list[dict] = []
    sources: list[dict] = []
    for note_id in note_ids:
        html = fetch_note(base_url, token, str(note_id))
        lines = html_to_lines(html)
        result = parse_text("\n".join(lines), str(note_id), config.get("aliases", []))
        all_entries.extend(result["entries"])
        sources.append({"id": str(note_id), "lines": len(lines), "entries": len(result["entries"])})

    # Deduplicate again across notes: first note wins, later ones add occurrences.
    merged: dict[str, dict] = {}
    for entry in all_entries:
        existing = merged.get(entry["id"])
        if existing:
            existing["occurrences"] += entry["occurrences"]
        else:
            merged[entry["id"]] = entry

    snapshot = enrich_snapshot({
        "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "sources": sources,
        "entries": list(merged.values()),
        "flags": [],
    })
    DATA.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot_meta()


class Handler(BaseHTTPRequestHandler):
    server_version = "VocabTrainer/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY:
            raise ValueError("invalid request body size")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/status":
            self._json(200, {"status": "ok", "snapshot": snapshot_meta()})
            return
        if path == "/api/config":
            config = load_config()
            self._json(200, {
                "configured": bool(config.get("trilium_url") and config.get("etapi_token")),
                "note_count": len(config.get("note_ids", [])),
            })
            return

        relative = path.lstrip("/") or "index.html"
        target = (WEB / relative).resolve()
        if not str(target).startswith(str(WEB.resolve())) or not target.is_file():
            self._json(404, {"error": "not found"})
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or "javascript" in content_type:
            content_type += "; charset=utf-8"
        self._send(200, target.read_bytes(), content_type)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/import":
                payload = self._body()
                text = payload.get("text", "")
                if not isinstance(text, str):
                    raise ValueError("text must be a string")
                result = parse_text(text, payload.get("note_name", "pasted note"), load_config().get("aliases", []))
                self._json(200, result)
                return
            if path == "/api/commit":
                payload = self._body()
                entries = payload.get("entries")
                if not isinstance(entries, list):
                    raise ValueError("entries must be a list")
                snapshot = enrich_snapshot({
                    "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                    "sources": payload.get("sources", [{"name": "manual import"}]),
                    "entries": entries,
                    "flags": [],
                })
                DATA.mkdir(parents=True, exist_ok=True)
                SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, snapshot_meta())
                return
            if path == "/api/sync":
                self._json(200, sync_from_trilium(load_config()))
                return
            self._json(404, {"error": "not found"})
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._json(400, {"error": str(exc)})
        except urllib.error.HTTPError as exc:
            self._json(502, {"error": f"Trilium returned {exc.code}"})
        except Exception as exc:  # noqa: BLE001 - surface any sync failure to the UI
            self._json(500, {"error": str(exc)})


def main() -> int:
    WEB.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Vocabulary trainer running at http://{HOST}:{PORT}")
    print(f"Snapshot: {SNAPSHOT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
