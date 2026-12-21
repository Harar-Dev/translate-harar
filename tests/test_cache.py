"""TranslationCache tests: LRU, TTL, round-trip variants and copy safety."""
from __future__ import annotations

import unittest

from harar_web.cache import TranslationCache


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TranslationCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.cache = TranslationCache(ttl_seconds=60, max_entries=2, clock=self.clock)

    def test_hit_returns_a_copy(self) -> None:
        self.cache.put(("water", "en-har", "geez"), {"translation": "ውሃ"})
        hit = self.cache.get(("water", "en-har", "geez"))
        self.assertEqual(hit, {"translation": "ውሃ"})
        hit["translation"] = "mutated"
        self.assertEqual(
            self.cache.get(("water", "en-har", "geez"))["translation"], "ውሃ"
        )

    def test_miss_is_none_and_counted(self) -> None:
        self.assertIsNone(self.cache.get(("cold water", "en-har", "geez")))
        self.assertEqual(self.cache.misses, 1)
        self.assertEqual(self.cache.hits, 0)

    def test_ttl_expiry(self) -> None:
        key = ("water", "en-har", "geez")
        self.cache.put(key, {"translation": "ውሃ"})
        self.clock.advance(59)
        self.assertIsNotNone(self.cache.get(key))
        self.clock.advance(2)
        self.assertIsNone(self.cache.get(key))

    def test_lru_eviction(self) -> None:
        self.cache.put(("a", "en-har", "geez"), {"translation": "a"})
        self.cache.put(("b", "en-har", "geez"), {"translation": "b"})
        # Touch "a" so "b" is the least recently used.
        self.assertIsNotNone(self.cache.get(("a", "en-har", "geez")))
        self.cache.put(("c", "en-har", "geez"), {"translation": "c"})
        self.assertIsNotNone(self.cache.get(("a", "en-har", "geez")))
        self.assertIsNone(self.cache.get(("b", "en-har", "geez")))
        self.assertIsNotNone(self.cache.get(("c", "en-har", "geez")))

    def test_roundtrip_variants_do_not_mix(self) -> None:
        key = ("water", "en-har", "geez")
        self.cache.put(key, {"roundtrip": None}, roundtrip=False)
        self.cache.put(key, {"roundtrip": 0.9}, roundtrip=True)
        self.assertIsNone(self.cache.get(key, roundtrip=False)["roundtrip"])
        self.assertEqual(self.cache.get(key, roundtrip=True)["roundtrip"], 0.9)

    def test_clear_resets_entries_and_counters(self) -> None:
        self.cache.put(("a", "en-har", "geez"), {"translation": "a"})
        self.cache.get(("a", "en-har", "geez"))
        self.cache.clear()
        self.assertEqual(len(self.cache), 0)
        self.assertEqual(self.cache.hits, 0)
        self.assertEqual(self.cache.misses, 0)


if __name__ == "__main__":
    unittest.main()
