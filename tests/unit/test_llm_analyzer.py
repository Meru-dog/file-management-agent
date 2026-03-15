"""Unit tests for llm_analyzer.py"""

import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from src.file_scanner import FileInfo
from src.llm_analyzer import (
    FileAnalysis,
    OllamaClient,
    _extract_json_array,
    _extract_json_object,
    analyze_file,
    propose_organization,
)


def _make_file_info(name="test.txt", text="some content", error=None):
    return FileInfo(
        name=name,
        path=f"/tmp/{name}",
        extension=".txt",
        size_bytes=100,
        modified_at=datetime(2026, 3, 1, 10, 0),
        created_at=datetime(2026, 3, 1, 10, 0),
        extracted_text=text,
        file_hash="abc123",
        error=error,
    )


def _make_client(response: str) -> OllamaClient:
    client = MagicMock(spec=OllamaClient)
    client.chat.return_value = response
    return client


# ---------------------------------------------------------------------------
# JSON extraction helpers
# ---------------------------------------------------------------------------

def test_extract_json_object_plain():
    raw = '{"key": "value"}'
    result = _extract_json_object(raw)
    assert result == {"key": "value"}


def test_extract_json_object_with_markdown_fence():
    raw = '```json\n{"summary": "test"}\n```'
    result = _extract_json_object(raw)
    assert result["summary"] == "test"


def test_extract_json_object_with_preamble():
    raw = "Here is the JSON:\n{\"task_title\": \"Do something\"}"
    result = _extract_json_object(raw)
    assert result["task_title"] == "Do something"


def test_extract_json_object_malformed():
    assert _extract_json_object("not json at all") is None


def test_extract_json_array_valid():
    raw = '[{"a": 1}, {"b": 2}]'
    result = _extract_json_array(raw)
    assert len(result) == 2


def test_extract_json_array_missing():
    assert _extract_json_array("no array here") is None


# ---------------------------------------------------------------------------
# analyze_file
# ---------------------------------------------------------------------------

_GOOD_RESPONSE = json.dumps({
    "summary": "A test document.",
    "task_title": "Review the report",
    "task_description": "Check numbers",
    "processing_method": "Review Required",
    "due_date": "2026-04-01",
    "importance": "高",
    "category": "Finance",
    "tags": ["finance", "review"],
})


def test_analyze_file_well_formed_json():
    client = _make_client(_GOOD_RESPONSE)
    info = _make_file_info()
    result = analyze_file(client, info)
    assert result.summary == "A test document."
    assert result.task_title == "Review the report"
    assert result.due_date == "2026-04-01"
    assert result.importance == "高"
    assert result.category == "Finance"
    assert result.tags == ["finance", "review"]
    assert result.llm_error is None


def test_analyze_file_json_in_markdown_fence():
    client = _make_client(f"```json\n{_GOOD_RESPONSE}\n```")
    result = analyze_file(client, _make_file_info())
    assert result.llm_error is None
    assert result.task_title == "Review the report"


def test_analyze_file_malformed_json_returns_default():
    client = _make_client("This is not JSON at all.")
    result = analyze_file(client, _make_file_info())
    assert result.llm_error is not None
    assert result.task_title == "Reference Material"  # default


def test_analyze_file_llm_exception_returns_default():
    client = MagicMock(spec=OllamaClient)
    client.chat.side_effect = Exception("Connection refused")
    result = analyze_file(client, _make_file_info())
    assert result.llm_error is not None
    assert "Connection refused" in result.llm_error


def test_analyze_file_extraction_error_skips_llm():
    client = MagicMock(spec=OllamaClient)
    info = _make_file_info(text="", error="File unreadable")
    result = analyze_file(client, info)
    client.chat.assert_not_called()
    assert result.llm_error is not None


def test_task_description_capped_at_50_chars():
    long_desc = "A" * 100
    response = json.dumps({**json.loads(_GOOD_RESPONSE), "task_description": long_desc})
    client = _make_client(response)
    result = analyze_file(client, _make_file_info())
    assert len(result.task_description) <= 50


# ---------------------------------------------------------------------------
# propose_organization
# ---------------------------------------------------------------------------

def test_propose_organization_valid():
    proposals_json = json.dumps([
        {"original_path": "/docs/a.pdf", "proposed_path": "/docs/finance/a.pdf", "reason": "Finance doc"},
    ])
    client = _make_client(proposals_json)
    analyses = [FileAnalysis(file_path="/docs/a.pdf", file_name="a.pdf", category="Finance")]
    result = propose_organization(client, analyses, "/docs")
    assert len(result) == 1
    assert result[0].original_path == "/docs/a.pdf"


def test_propose_organization_empty_on_llm_error():
    client = MagicMock(spec=OllamaClient)
    client.chat.side_effect = Exception("Timeout")
    analyses = [FileAnalysis(file_path="/docs/a.pdf", file_name="a.pdf")]
    result = propose_organization(client, analyses, "/docs")
    assert result == []


def test_propose_organization_capped_at_100():
    client = _make_client("[]")
    analyses = [FileAnalysis(file_path=f"/docs/{i}.pdf", file_name=f"{i}.pdf") for i in range(150)]
    propose_organization(client, analyses, "/docs")
    call_args = client.chat.call_args
    user_prompt = call_args[0][1]
    # Only first 100 files should appear in the prompt
    assert "/docs/99.pdf" in user_prompt
    assert "/docs/100.pdf" not in user_prompt
