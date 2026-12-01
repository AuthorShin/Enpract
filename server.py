"""Local-only helper server for the vocabulary trainer.

Serves the webapp on localhost and exposes endpoints for parsing and merging
notes. There is no external connectivity and no note-service integration.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from engine.parser import parse_text

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = WEB / "data"
SNAPSHOT = DATA / "snapshot.json"
HOST = os.environ.get("LEXICON_HOST", "127.0.0.1")
PORT = int(os.environ.get("LEXICON_PORT", "8765"))
MAX_BODY = 16 * 1024 * 1024


def read_snapshot() -> dict | None:
    if not SNAPSHOT.exists():
        return None
    try:
        return json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Could not read snapshot: {exc}", file=sys.stderr)
        return None


def snapshot_meta(extra: dict | None = None) -> dict:
    snapshot = read_snapshot()
    if not snapshot:
        return {"exists": False}
    meta = {
        "exists": True,
        "updated_at": snapshot.get("updated_at", ""),
        "sources": snapshot.get("sources", []),
        "entry_count": len(snapshot.get("entries", [])),
        "flag_count": len(snapshot.get("flags", [])),
    }
    meta.update(extra or {})
    return meta


def merge_entries(existing: list[dict], incoming: list[dict]) -> tuple[list[dict], int, int]:
    merged = {entry["id"]: dict(entry) for entry in existing}
    added = 0
    updated = 0
    for entry in incoming:
        current = merged.get(entry["id"])
        if current:
            current["occurrences"] = current.get("occurrences", 1) + entry.get("occurrences", 1)
            if entry.get("context") and not current.get("context"):
                current["context"] = entry["context"]
            updated += 1
        else:
            merged[entry["id"]] = entry
            added += 1
    return list(merged.values()), added, updated


class Handler(BaseHTTPRequestHandler):
    server_version = "Lexicon/1.0"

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
                self._json(200, parse_text(text, payload.get("note_name", "pasted note")))
                return
            if path == "/api/commit":
                payload = self._body()
                entries = payload.get("entries")
                if not isinstance(entries, list):
                    raise ValueError("entries must be a list")
                existing = read_snapshot() or {}
                merged, added, updated = merge_entries(existing.get("entries", []), entries)
                snapshot = {
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                    "sources": existing.get("sources", []) + payload.get("sources", [{"name": "manual import"}]),
                    "entries": merged,
                    "flags": [],
                }
                DATA.mkdir(parents=True, exist_ok=True)
                SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
                self._json(200, snapshot_meta({"added": added, "updated": updated}))
                return
            self._json(404, {"error": "not found"})
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - surface failures to the UI
            self._json(500, {"error": str(exc)})


def main() -> int:
    WEB.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Lexicon running at http://{HOST}:{PORT}")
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
