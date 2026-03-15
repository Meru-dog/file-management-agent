"""Unit tests for cache.py"""

import json
import tempfile
from pathlib import Path

import pytest

from src.cache import AnalysisCache, CacheEntry


def _make_entry(file_hash="abc123") -> CacheEntry:
    return CacheEntry(
        file_hash=file_hash,
        summary="Test summary",
        task_title="Test Task",
        task_description="desc",
        processing_method="Review Required",
        due_date="2026-04-01",
        importance="高",
        category="Finance",
        tags=["a", "b"],
    )


def test_cache_hit_matching_hash(tmp_path):
    cache = AnalysisCache(str(tmp_path / "cache.json"))
    entry = _make_entry("hash1")
    cache.set("/path/file.txt", entry)
    result = cache.get("/path/file.txt", "hash1")
    assert result is not None
    assert result.task_title == "Test Task"


def test_cache_miss_changed_hash(tmp_path):
    cache = AnalysisCache(str(tmp_path / "cache.json"))
    cache.set("/path/file.txt", _make_entry("hash1"))
    result = cache.get("/path/file.txt", "hash2")
    assert result is None


def test_cache_miss_unknown_path(tmp_path):
    cache = AnalysisCache(str(tmp_path / "cache.json"))
    assert cache.get("/nonexistent/file.txt", "anyhash") is None


def test_cache_persist_and_reload(tmp_path):
    cache_path = str(tmp_path / "cache.json")
    cache = AnalysisCache(cache_path)
    cache.set("/path/file.txt", _make_entry("hash99"))
    cache.save()

    cache2 = AnalysisCache(cache_path)
    cache2.load()
    result = cache2.get("/path/file.txt", "hash99")
    assert result is not None
    assert result.importance == "高"
    assert result.tags == ["a", "b"]


def test_cache_corrupted_json_resets(tmp_path):
    cache_path = tmp_path / "cache.json"
    cache_path.write_text("THIS IS NOT VALID JSON{{{", encoding="utf-8")

    cache = AnalysisCache(str(cache_path))
    cache.load()  # should not raise
    assert cache.get("/any/path", "hash") is None


def test_cache_missing_file_is_ok(tmp_path):
    cache = AnalysisCache(str(tmp_path / "nonexistent.json"))
    cache.load()  # should not raise
    assert cache.stats()["total_entries"] == 0


def test_cache_save_creates_parent_dir(tmp_path):
    cache_path = str(tmp_path / "subdir" / "nested" / "cache.json")
    cache = AnalysisCache(cache_path)
    cache.set("/a/b.txt", _make_entry())
    cache.save()
    assert Path(cache_path).exists()
