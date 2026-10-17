"""An LRU cache of successful tool responses, keyed by tool and canonical arguments."""

import hashlib
import json
import threading
from collections import OrderedDict


def cache_key(tool: str, args: dict) -> str:
    """sha256 of the tool name and the arguments as canonical JSON (sorted keys, no spaces)."""
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{tool}\n{canonical}".encode()).hexdigest()


class ResponseCache:
    def __init__(self, size: int):
        self.size = size
        self.lock = threading.Lock()
        self.entries: OrderedDict[str, dict] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> dict | None:
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            self.entries.move_to_end(key)
            self.hits += 1
            return entry

    def put(self, key: str, response: dict) -> None:
        if self.size <= 0:
            return
        with self.lock:
            self.entries[key] = response
            self.entries.move_to_end(key)
            while len(self.entries) > self.size:
                self.entries.popitem(last=False)

    def stats(self) -> dict:
        with self.lock:
            lookups = self.hits + self.misses
            return {
                "size": len(self.entries),
                "hits": self.hits,
                "hit_rate_percent": round(100 * self.hits / lookups, 2) if lookups else 0.0,
            }
