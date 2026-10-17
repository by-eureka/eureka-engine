"""The run history behind the workbench: one row per request in Supabase's engine_runs table.

Rows are written for signed-in users and API-key owners (the gateway knows the account), with
the service key, from a background thread so a slow database never delays a response. Large
requests or responses are cut down to a summary (`truncated = true`). Standard library only.
"""

import json
import logging
import threading
import urllib.error
import urllib.request
from queue import Queue

from .auth import Identity
from .config import Settings

log = logging.getLogger("runs")
MAX_FIELD_BYTES = 256 * 1024  # request or response above this is summarised


def _shrink(payload: dict) -> tuple[dict, bool]:
    """Keep a payload under MAX_FIELD_BYTES by truncating its long string fields."""
    if len(json.dumps(payload)) <= MAX_FIELD_BYTES:
        return payload, False
    out = {}
    budget = MAX_FIELD_BYTES // max(1, len(payload))
    for key, value in payload.items():
        text = json.dumps(value)
        if len(text) > budget:
            if isinstance(value, str):
                out[key] = value[:budget] + f"… [{len(value) - budget} more characters]"
            else:
                out[key] = {"_truncated": True, "_bytes": len(text)}
        else:
            out[key] = value
    return out, True


class RunRecorder:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.enabled = settings.supabase_service_key is not None
        self.queue: Queue[dict | None] = Queue(maxsize=1000)
        if self.enabled:
            threading.Thread(target=self._writer, name="run-recorder", daemon=True).start()
        else:
            log.warning("no SUPABASE_SERVICE_KEY_FILE: run history is not recorded")

    def record(self, identity: Identity, tool: str, environment: str | None, args: dict, result: dict,
               status: str, okay, duration_ms: int, queue_ms: int, request_id: str) -> None:
        if not self.enabled or identity.user_id is None:
            return
        request, cut_request = _shrink(args)
        response, cut_response = _shrink({k: v for k, v in result.items() if k != "info"})
        row = {
            "user_id": identity.user_id, "tool": tool, "environment": environment,
            "source": "api_key" if identity.kind == "key" else ("admin" if identity.kind == "admin" else "web"),
            "key_id": identity.id if identity.kind == "key" else None,
            "status": status, "error_type": result.get("error_type"),
            "okay": okay if isinstance(okay, bool) else None,
            "duration_ms": duration_ms, "queue_ms": queue_ms,
            "request": request, "response": response, "truncated": cut_request or cut_response,
            "request_id": request_id,
        }
        try:
            self.queue.put_nowait(row)
        except Exception:
            log.warning("run history queue full; dropping a row")

    def _writer(self) -> None:
        while True:
            row = self.queue.get()
            if row is None:
                return
            try:
                self._insert(row)
            except (urllib.error.URLError, OSError, ValueError) as error:
                log.warning("could not record run %s: %s", row.get("request_id"), error)

    def _insert(self, row: dict) -> None:
        key = self.settings.supabase_service_key
        headers = {"apikey": key, "Content-Type": "application/json", "Prefer": "return=minimal"}
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        request = urllib.request.Request(f"{self.settings.supabase_url}/rest/v1/engine_runs", method="POST",
                                         data=json.dumps(row).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()
