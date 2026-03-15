"""Unit tests for sheets_writer.py — sort logic and key functions (no API calls)."""

import pytest

from src.llm_analyzer import FileAnalysis
from src.sheets_writer import IMPORTANCE_ORDER, _sort_key


def _analysis(due_date: str, importance: str) -> FileAnalysis:
    return FileAnalysis(
        file_path="/dummy/file.txt",
        file_name="file.txt",
        due_date=due_date,
        importance=importance,
    )


# ---------------------------------------------------------------------------
# Sort key logic
# ---------------------------------------------------------------------------

def test_sort_earlier_due_date_first():
    a = _analysis("2026-01-01", "中")
    b = _analysis("2026-12-31", "中")
    assert _sort_key(a) < _sort_key(b)


def test_sort_no_due_date_goes_to_bottom():
    a = _analysis("2026-06-01", "高")
    b = _analysis("", "高")
    assert _sort_key(a) < _sort_key(b)


def test_sort_same_date_high_before_low():
    a = _analysis("2026-06-01", "高")
    b = _analysis("2026-06-01", "低")
    assert _sort_key(a) < _sort_key(b)


def test_sort_no_date_high_before_low():
    a = _analysis("", "高")
    b = _analysis("", "低")
    assert _sort_key(a) < _sort_key(b)


def test_importance_order_values():
    assert IMPORTANCE_ORDER["高"] < IMPORTANCE_ORDER["中"]
    assert IMPORTANCE_ORDER["中"] < IMPORTANCE_ORDER["低"]


def test_sort_full_list():
    items = [
        _analysis("", "低"),
        _analysis("2026-03-01", "低"),
        _analysis("2026-03-01", "高"),
        _analysis("", "高"),
        _analysis("2026-06-01", "中"),
    ]
    sorted_items = sorted(items, key=_sort_key)
    dates = [i.due_date or "9999" for i in sorted_items]
    # Dated items come before undated
    assert dates.index("9999") > dates.index("2026-03-01")
