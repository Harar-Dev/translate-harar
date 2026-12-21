"""In-process LRU cache with a TTL for translation results.

Why in-process: one deployment is a handful of waitress threads in one
container.  A shared Redis would add a network hop to the request we are trying
to make faster, so the cache is per-process and best-effort.  Every worker
process keeps its own; a miss just means the engine runs.

Key: ``(normalized text, direction, script)``.  ``normalize()`` folds case,
diacritics and whitespace, so ``"Water "`` and ``"water"`` share one entry.

TTL: ``DEFAULT_TTL_SECONDS`` (one hour).  Entries expire so a lexicon update or
a model change is picked up without a restart and a stale translation is never
served forever.  ``DEFAULT_MAX_ENTRIES`` bounds memory with LRU eviction.

One key holds one entry per round-trip mode.  The round trip changes the
confidence and adds a score, so a plain result is never served to a request
that asked for the round trip, or the other way around.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from copy import deepcopy
from typing import Callable

DEFAULT_TTL_SECONDS = 3600
DEFAULT_MAX_ENTRIES = 256


class TranslationCache:
    """Thread-safe LRU + TTL cache keyed by a hashable translation key."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._clock = clock
        self._items: OrderedDict[tuple, tuple[float, dict[bool, dict]]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def _expired(self, expires_at: float, now: float) -> bool:
        return now >= expires_at

    def get(self, key: tuple, *, roundtrip: bool = False) -> dict | None:
        """Return a cached result copy, or None on a miss or an expired entry."""
        with self._lock:
            now = self._clock()
            entry = self._items.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, variants = entry
            if self._expired(expires_at, now):
                del self._items[key]
                self.misses += 1
                return None
            self._items.move_to_end(key)
            value = variants.get(bool(roundtrip))
            if value is None:
                self.misses += 1
                return None
            self.hits += 1
            return deepcopy(value)

    def put(self, key: tuple, value: dict, *, roundtrip: bool = False) -> None:
        """Store one variant, refreshing the TTL for the whole key."""
        with self._lock:
            now = self._clock()
            expires_at = now + self.ttl_seconds
            entry = self._items.get(key)
            if entry is None or self._expired(entry[0], now):
                variants: dict[bool, dict] = {}
                self._items[key] = (expires_at, variants)
            else:
                _, variants = entry
                self._items[key] = (expires_at, variants)
            variants[bool(roundtrip)] = deepcopy(value)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
