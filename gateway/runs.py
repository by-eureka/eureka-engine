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
from queue import Full, Queue

from .auth import Identity
from .config import Settings

log = logging.getLogger("runs")
MAX_FIELD_BYTES = 256 * 1024  # request or response above this is summarised


def _shorten(value: str, budget: int) -> str:
    # Reserve space for the largest possible suffix, including JSON quotes and escaping.
    suffix = f"… [{len(value)} more characters]"
    room = budget - len(json.dumps(suffix))
    low, high = 0, min(len(value), room)
    while low < high:
        mid = (low + high + 1) // 2
        if len(json.dumps(value[:mid])) - 2 <= room:
            low = mid
        else:
            high = mid - 1
    return value[:low] + f"… [{len(value) - low} more characters]"


def _shrink(payload: dict) -> tuple[dict, bool]:
    """Bound the JSON written to PostgREST and keep short fields and useful source prefixes."""
    size = len(json.dumps(payload))
    if size <= MAX_FIELD_BYTES:
        return payload, False
    sizes = {key: len(json.dumps(value)) for key, value in payload.items()}
    # json.dumps uses ASCII escapes by default. Keys, punctuation and whitespace also consume bytes.
    remaining = MAX_FIELD_BYTES - (size - sum(sizes.values()))
    out = payload.copy()
    for i, key in enumerate(sorted(sizes, key=sizes.get)):
        budget = remaining // (len(payload) - i)
        cost = sizes[key]
        if cost > budget:
            value = payload[key]
            out[key] = _shorten(value, budget) if isinstance(value, str) else {"_truncated": True, "_bytes": cost}
            cost = len(json.dumps(out[key]))
            if cost > budget:
                # Even the keys and per-field summaries cannot fit.
                return {"_truncated": True, "_bytes": size}, True
        remaining -= cost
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
        except Full:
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
