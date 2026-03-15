"""Stage 2: LLM-based file analysis and organization proposals via Ollama."""

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

import requests
from requests.exceptions import ReadTimeout
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_fixed

from .file_scanner import FileInfo

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class FileAnalysis:
    file_path: str
    file_name: str
    summary: str = ""
    task_title: str = "Reference Material"
    task_description: str = ""
    processing_method: str = ""
    due_date: str = ""
    importance: str = "低"
    category: str = "Other"
    tags: list[str] = field(default_factory=list)
    llm_error: Optional[str] = None


@dataclass
class OrganizationProposal:
    original_path: str
    proposed_path: str
    reason: str


# ---------------------------------------------------------------------------
# Ollama client
# ---------------------------------------------------------------------------

class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: int):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def is_available(self) -> bool:
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def model_ready(self) -> tuple[bool, str]:
        """Check Ollama is running AND the configured model is fully pulled.
        Returns (ok, error_message)."""
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
        except requests.RequestException as e:
            return False, f"Ollama に接続できません: {e}"

        available = [m["name"] for m in resp.json().get("models", [])]
        # Match by exact name or by base name (e.g. "llama3.1:8b" matches "llama3.1")
        model_base = self.model.split(":")[0]
        if any(self.model == m or m.startswith(model_base) for m in available):
            return True, ""
        return False, (
            f"モデル '{self.model}' はまだ使用できません。\n"
            f"利用可能: {', '.join(available)}\n"
            f"'ollama pull {self.model}' でダウンロードしてください。"
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_fixed(2),
        retry=retry_if_not_exception_type(ReadTimeout),  # don't retry timeouts — model IS working, just slow
    )
    def chat(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": {"temperature": 0.1},
        }
        resp = requests.post(
            f"{self.base_url}/api/chat",
            json=payload,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()["message"]["content"]


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_ANALYSIS_SYSTEM = """\
You are an expert file management and task extraction AI.
Analyze user file information and respond ONLY in JSON format.
Do not include any explanation or markdown. Output JSON only."""

_ANALYSIS_USER_TEMPLATE = """\
File name: {file_name}
File path: {file_path}
Extension: {extension}
Last modified: {modified_at}
Content excerpt:
{text}

Respond strictly in this JSON format (no other text):
{{
  "summary":           "1-2 sentence document summary",
  "task_title":        "Task title (or Reference Material if none)",
  "task_description":  "Task detail, max 50 chars",
  "processing_method": (
    "以下から最も適切な1つのみ選ぶこと: "
    "要確認 / 提出必要 / レビュー待ち / 参照のみ / アーカイブ可 / 対応済"
    "いずれか1つのみ返すこと。"
    ),
  "due_date":          "期日をYYYY-MM-DD形式で。'令和7年3月31日'や'3/31'など日本語表記も解釈すること。不明な場合のみ空文字。",
  "importance": (
    "高: 期日が2週間以内、または法的・金銭的義務を含む。"
    "中: 期日が1ヶ月以内、またはレビュー・確認が必要。"
    "低: 参照資料・アーカイブ候補。"
    "いずれか1つのみ返すこと。"
    ),
  "category":          "Legal / Contract / Tech / Finance / Research / Minutes / Other",
  "tags":              ["tag1", "tag2"]
}}"""

_ORGANIZE_SYSTEM = """\
You are an expert file organization AI.
Analyze directory structure and propose logical reorganization.
Respond ONLY in a JSON array format."""

_ORGANIZE_USER_TEMPLATE = """\
Analyze the following file list and propose optimal directory organization.
Current files (path and category):
{file_list}

Base directory: {base_dir}

Respond with a JSON array of files that need to be moved (omit files that are
already well-placed):
[{{"original_path": "...", "proposed_path": "...", "reason": "..."}}]"""


# ---------------------------------------------------------------------------
# JSON extraction helper
# ---------------------------------------------------------------------------

def _extract_json_object(raw: str) -> Optional[dict]:
    raw = raw.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(raw[start: end + 1])
    except json.JSONDecodeError:
        return None


def _extract_json_array(raw: str) -> Optional[list]:
    raw = raw.strip()
    start = raw.find("[")
    end = raw.rfind("]")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(raw[start: end + 1])
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def analyze_file(client: OllamaClient, info: FileInfo) -> FileAnalysis:
    """Analyze a single file. Never raises — returns FileAnalysis with llm_error on failure."""
    base = FileAnalysis(file_path=info.path, file_name=info.name)

    if info.error and not info.extracted_text:
        base.summary = "Text extraction failed"
        base.llm_error = f"Extraction error: {info.error}"
        return base

    user_prompt = _ANALYSIS_USER_TEMPLATE.format(
        file_name=info.name,
        file_path=info.path,
        extension=info.extension,
        modified_at=info.modified_at.strftime("%Y-%m-%d %H:%M"),
        text=info.extracted_text or "(no text content)",
    )

    try:
        raw = client.chat(_ANALYSIS_SYSTEM, user_prompt)
    except Exception as e:
        base.llm_error = f"LLM call failed: {e}"
        logger.warning("LLM call failed for %s: %s", info.name, e)
        return base

    data = _extract_json_object(raw)
    if data is None:
        base.llm_error = f"JSON parse failed. Raw: {raw[:200]}"
        logger.warning("JSON parse failed for %s", info.name)
        return base

    base.summary = str(data.get("summary", ""))
    base.task_title = str(data.get("task_title", "Reference Material")) or "Reference Material"
    base.task_description = str(data.get("task_description", ""))[:50]
    base.processing_method = str(data.get("processing_method", ""))
    base.due_date = str(data.get("due_date", ""))
    base.importance = str(data.get("importance", "低"))
    base.category = str(data.get("category", "Other"))
    raw_tags = data.get("tags", [])
    base.tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
    return base


def analyze_file_fast(info: FileInfo) -> FileAnalysis:
    """Fast scan (no LLM): derive metadata from filename only."""
    return FileAnalysis(
        file_path=info.path,
        file_name=info.name,
        summary=f"Fast scan: {info.name}",
        task_title="Reference Material",
        category="Other",
        importance="低",
    )


# ---------------------------------------------------------------------------
# Organization proposals
# ---------------------------------------------------------------------------

def propose_organization(
    client: OllamaClient,
    analyses: list[FileAnalysis],
    base_dir: str,
) -> list[OrganizationProposal]:
    """Propose directory reorganization for up to 100 files."""
    if not analyses:
        return []

    batch = analyses[:100]
    file_list = "\n".join(f"{a.file_path} [{a.category}]" for a in batch)
    user_prompt = _ORGANIZE_USER_TEMPLATE.format(file_list=file_list, base_dir=base_dir)

    try:
        raw = client.chat(_ORGANIZE_SYSTEM, user_prompt)
    except Exception as e:
        logger.warning("Organization proposal failed: %s", e)
        return []

    items = _extract_json_array(raw)
    if items is None:
        logger.warning("Organization JSON parse failed")
        return []

    proposals = []
    for item in items:
        if not isinstance(item, dict):
            continue
        orig = item.get("original_path", "").strip()
        prop = item.get("proposed_path", "").strip()
        reason = item.get("reason", "").strip()
        if orig and prop:
            proposals.append(OrganizationProposal(
                original_path=orig,
                proposed_path=prop,
                reason=reason,
            ))
    return proposals
