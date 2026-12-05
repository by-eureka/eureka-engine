import unittest

from gateway.cache import ResponseCache, cache_key


class CacheTests(unittest.TestCase):
    def test_key_respects_tool_environment_and_content_but_not_object_key_order(self):
        args = {"content": "example : α = α := rfl", "settings": {"b": 2, "a": 1}, "environment": "core"}
        reordered = {"environment": "core", "settings": {"a": 1, "b": 2}, "content": args["content"]}
        key = cache_key("check", args)
        self.assertEqual(key, cache_key("check", reordered))
        self.assertNotEqual(key, cache_key("verify_proof", args))
        for change in ({"content": ""}, {"environment": "mathlib"}, {"settings": {"a": 2, "b": 1}}):
            self.assertNotEqual(key, cache_key("check", args | change))

    def test_disabled_cache_and_initial_statistics(self):
        for size in (-1, 0):
            with self.subTest(size=size):
                cache = ResponseCache(size)
                self.assertEqual(cache.stats(), {"size": 0, "hits": 0, "hit_rate_percent": 0.0})
                cache.put("a", {"okay": True})
                self.assertIsNone(cache.get("a"))
                self.assertEqual(cache.stats()["size"], 0)

    def test_lookup_and_replacement_each_refresh_the_eviction_order(self):
        cache = ResponseCache(2)
        cache.put("a", {"version": 1})
        cache.put("b", {})
        self.assertEqual(cache.get("a"), {"version": 1})
        cache.put("c", {})
        self.assertIsNone(cache.get("b"))
        cache.put("a", {"version": 2})
        cache.put("d", {})
        self.assertIsNone(cache.get("c"))
        self.assertEqual(cache.get("a"), {"version": 2})
        self.assertEqual(cache.get("d"), {})
        self.assertEqual(cache.stats(), {"size": 2, "hits": 3, "hit_rate_percent": 60.0})
