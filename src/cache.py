"""MD5-based analysis cache to avoid redundant LLM calls on unchanged files."""

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    file_hash: str
    summary: str = ""
    task_title: str = ""
    task_description: str = ""
    processing_method: str = ""
    due_date: str = ""
    importance: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)


class AnalysisCache:
    def __init__(self, cache_path: str):
        self._path = Path(cache_path)
        self._data: dict[str, dict] = {}

    def load(self) -> None:
        if not self._path.exists():
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                self._data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Cache corrupted, resetting: %s", e)
            self._data = {}

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    def get(self, path: str, file_hash: str) -> Optional[CacheEntry]:
        entry = self._data.get(path)
        if entry is None or entry.get("file_hash") != file_hash:
            return None
        return CacheEntry(**{k: entry[k] for k in CacheEntry.__dataclass_fields__ if k in entry})

    def set(self, path: str, entry: CacheEntry) -> None:
        self._data[path] = asdict(entry)

    def stats(self) -> dict:
        return {"total_entries": len(self._data)}
