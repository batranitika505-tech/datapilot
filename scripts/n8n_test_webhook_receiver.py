"""Isolated local HTTP webhook receiver for controlled DataPilot Phase 18 n8n E2E tests.

Endpoints:
  GET  /healthz       -> 200 {"status": "ok"}
  POST /webhook       -> 200 {"status": "accepted"} (records sanitized JSON payload)
  POST /webhook/fail  -> 503 {"status": "simulated_failure"} (records sanitized failure test)
  GET  /events        -> 200 list of recorded sanitized events (in-memory only)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import threading
from typing import Any

_TOKEN_RE = re.compile(r"dp_auto_[A-Za-z0-9_-]+")
_LOCK = threading.Lock()
_EVENTS: list[dict[str, Any]] = []
_ALLOWED_EVENTS = frozenset({
    "datapilot_automation_failure",
    "datapilot_investigation_report",
    "datapilot_investigation_failed_or_blocked",
})


def _sanitize_payload(data: Any) -> Any:
    if isinstance(data, str):
        return _TOKEN_RE.sub("***", data)[:500]
    if isinstance(data, dict):
        return {
            str(k): ("***" if any(s in str(k).lower() for s in ("secret", "token", "password", "auth")) else _sanitize_payload(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [_sanitize_payload(item) for item in data[:25]]
    return data


class _ReceiverHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, body: Any) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self._send_json(200, {"status": "ok", "events_recorded": len(_EVENTS)})
            return
        if self.path == "/events":
            with _LOCK:
                self._send_json(200, {"events": list(_EVENTS)})
            return
        self._send_json(404, {"detail": "Not found"})

    def do_POST(self) -> None:
        if self.path not in ("/webhook", "/webhook/fail"):
            self._send_json(404, {"detail": "Not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(min(length, 65536))
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            self._send_json(400, {"detail": "Invalid JSON body"})
            return

        sanitized = _sanitize_payload(payload)
        event_name = str(sanitized.get("event", "")) if isinstance(sanitized, dict) else ""
        if event_name and event_name not in _ALLOWED_EVENTS:
            self._send_json(400, {"detail": "Unexpected event type"})
            return

        record = {
            "received_at_utc": datetime.now(timezone.utc).isoformat(),
            "path": self.path,
            "event": event_name or "unspecified",
            "payload": sanitized,
        }
        with _LOCK:
            _EVENTS.append(record)
            if len(_EVENTS) > 200:
                del _EVENTS[:-200]

        if self.path == "/webhook/fail":
            self._send_json(503, {"status": "simulated_failure"})
            return
        self._send_json(200, {"status": "accepted"})

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="Local DataPilot n8n test webhook receiver")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args()
    server = HTTPServer((args.host, args.port), _ReceiverHandler)
    print(f"Listening on {args.host}:{args.port} (/healthz, /webhook, /webhook/fail, /events)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
