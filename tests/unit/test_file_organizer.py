"""Unit tests for file_organizer.py — collision renaming."""

import shutil
from pathlib import Path

import pytest

from src.file_organizer import _resolve_collision


def test_no_collision_returns_original(tmp_path):
    dest = tmp_path / "file.txt"
    result = _resolve_collision(dest)
    assert result == dest


def test_collision_adds_suffix_1(tmp_path):
    dest = tmp_path / "file.txt"
    dest.write_text("existing")
    result = _resolve_collision(dest)
    assert result == tmp_path / "file_1.txt"


def test_collision_increments_to_2(tmp_path):
    dest = tmp_path / "file.txt"
    dest.write_text("existing")
    (tmp_path / "file_1.txt").write_text("also existing")
    result = _resolve_collision(dest)
    assert result == tmp_path / "file_2.txt"


def test_collision_no_extension(tmp_path):
    dest = tmp_path / "Makefile"
    dest.write_text("existing")
    result = _resolve_collision(dest)
    assert result == tmp_path / "Makefile_1"
