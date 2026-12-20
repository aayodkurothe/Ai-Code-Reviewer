"""cache.py on local storage (temp folder from conftest)."""

import json

import cache
import storage


def test_key_is_stable_sha256():
    key = cache.cache_key("x = 1", "gemini", "a.py")
    assert key == cache.cache_key("x = 1", "gemini", "other_name.py")
    assert len(key) == 64 and all(c in "0123456789abcdef" for c in key)


def test_key_changes_with_code_model_and_type():
    base = cache.cache_key("x = 1", "gemini", "a.py")
    assert base != cache.cache_key("x = 2", "gemini", "a.py")
    assert base != cache.cache_key("x = 1", "other-model", "a.py")
    assert base != cache.cache_key("x = 1", "gemini", "a.js")


def test_store_then_lookup():
    storage.save(storage.REPORT_CONTAINER, "r1.json", json.dumps({"review_id": "r1"}))
    cache.store("abc", "r1.json")
    assert cache.lookup("abc") == ("r1.json", {"review_id": "r1"})


def test_miss_when_no_entry():
    assert cache.lookup("nothing-here") is None


def test_miss_when_report_was_deleted():
    cache.store("abc", "gone.json")
    assert cache.lookup("abc") is None


def test_miss_when_entry_is_corrupt():
    storage.save(storage.CACHE_CONTAINER, "abc.json", "{not json")
    assert cache.lookup("abc") is None
