"""Unit tests for file_scanner.py"""

import hashlib
import os
import tempfile
from pathlib import Path

import pytest

from src.file_scanner import (
    FileInfo,
    compute_hash,
    extract_text,
    is_excluded,
    scan_directory,
)

FIXTURES = Path(__file__).parent.parent / "fixtures"


# ---------------------------------------------------------------------------
# compute_hash
# ---------------------------------------------------------------------------

def test_hash_stable_across_reads(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("hello world", encoding="utf-8")
    h1 = compute_hash(str(f))
    h2 = compute_hash(str(f))
    assert h1 == h2
    assert len(h1) == 32  # MD5 hex


def test_hash_returns_empty_on_missing_file():
    assert compute_hash("/nonexistent/file.txt") == ""


# ---------------------------------------------------------------------------
# is_excluded
# ---------------------------------------------------------------------------

def test_excluded_git_directory(tmp_path):
    git_file = tmp_path / ".git" / "config"
    assert is_excluded(git_file, ["**/.git/**"])


def test_excluded_node_modules(tmp_path):
    nm_file = tmp_path / "node_modules" / "package" / "index.js"
    assert is_excluded(nm_file, ["**/node_modules/**"])


def test_not_excluded_normal_file(tmp_path):
    f = tmp_path / "documents" / "report.pdf"
    assert not is_excluded(f, ["**/.git/**", "**/node_modules/**"])


# ---------------------------------------------------------------------------
# extract_text — plain text
# ---------------------------------------------------------------------------

def test_extract_utf8_text(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("Hello UTF-8 content", encoding="utf-8")
    text, error = extract_text(str(f), ".txt")
    assert "Hello UTF-8 content" in text
    assert error is None


def test_extract_shiftjis_text(tmp_path):
    japanese = "これはShift-JISテストです"
    f = tmp_path / "sjis.txt"
    f.write_bytes(japanese.encode("shift_jis"))
    text, error = extract_text(str(f), ".txt")
    assert "Shift-JIS" in text or "テスト" in text
    assert error is None


def test_extract_md_file(tmp_path):
    f = tmp_path / "readme.md"
    f.write_text("# Title\n\nSome markdown content.", encoding="utf-8")
    text, error = extract_text(str(f), ".md")
    assert "Title" in text
    assert error is None


def test_extract_csv_file(tmp_path):
    f = tmp_path / "data.csv"
    f.write_text("name,value\nfoo,1\nbar,2\n", encoding="utf-8")
    text, error = extract_text(str(f), ".csv")
    assert "foo" in text
    assert error is None


def test_extract_unknown_extension(tmp_path):
    f = tmp_path / "file.xyz"
    f.write_text("data")
    text, error = extract_text(str(f), ".xyz")
    assert text == ""
    assert "No extractor" in error


# ---------------------------------------------------------------------------
# extract_text — binary formats (requires fixtures)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not (FIXTURES / "sample.pdf").exists(), reason="fixture missing")
def test_extract_pdf():
    text, error = extract_text(str(FIXTURES / "sample.pdf"), ".pdf")
    assert len(text) > 0
    assert error is None


@pytest.mark.skipif(not (FIXTURES / "corrupt.pdf").exists(), reason="fixture missing")
def test_corrupt_pdf_returns_error():
    _, error = extract_text(str(FIXTURES / "corrupt.pdf"), ".pdf")
    assert error is not None


@pytest.mark.skipif(not (FIXTURES / "sample.docx").exists(), reason="fixture missing")
def test_extract_docx():
    text, error = extract_text(str(FIXTURES / "sample.docx"), ".docx")
    assert len(text) > 0
    assert error is None


@pytest.mark.skipif(not (FIXTURES / "sample.xlsx").exists(), reason="fixture missing")
def test_extract_xlsx():
    text, error = extract_text(str(FIXTURES / "sample.xlsx"), ".xlsx")
    assert len(text) > 0
    assert error is None


# ---------------------------------------------------------------------------
# scan_directory
# ---------------------------------------------------------------------------

def test_scan_finds_txt_files(tmp_path):
    (tmp_path / "doc.txt").write_text("content", encoding="utf-8")
    (tmp_path / "ignored.bin").write_bytes(b"\x00\x01")

    results = scan_directory([str(tmp_path)], [".txt"], [])
    assert len(results) == 1
    assert results[0].name == "doc.txt"


def test_scan_excludes_git(tmp_path):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config.txt").write_text("git config")
    (tmp_path / "readme.txt").write_text("normal")

    results = scan_directory([str(tmp_path)], [".txt"], ["**/.git/**"])
    assert all(".git" not in r.path for r in results)
    assert any("readme.txt" in r.path for r in results)


def test_scan_missing_directory_warns_and_skips(caplog):
    import logging
    with caplog.at_level(logging.WARNING):
        results = scan_directory(["/nonexistent/path"], [".txt"], [])
    assert results == []
    assert any("not found" in m.lower() for m in caplog.messages)


def test_scan_populates_file_hash(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("data")
    results = scan_directory([str(tmp_path)], [".txt"], [])
    assert results[0].file_hash != ""
    assert len(results[0].file_hash) == 32
