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
あなたはファイル管理・タスク抽出の専門AIです。
ユーザーから渡されるファイル情報を分析し、JSONのみで回答してください。
説明文・マークダウン・コードブロックは不要です。JSONのみ出力してください。

【元号→西暦 変換表】
令和1年（元年）= 2019年
令和2年 = 2020年
令和3年 = 2021年
令和4年 = 2022年
令和5年 = 2023年
令和6年 = 2024年
令和7年 = 2025年
令和8年 = 2026年
計算式: 西暦 = 令和年数 + 2018

【期日抽出ルール】
- 「締切」「提出期限」「期日」「まで」「〆切」「受付期間」に付随する日付のみを期日とする
- 文書の「発行日」「作成日」「令和○年○月○日付」など日付け表記は期日ではない
- 期日が複数ある場合は最も近い（早い）ものを選ぶ
- 必ずYYYY-MM-DD形式に変換して返す。日本語のまま返してはいけない
- 文書内に期日が明記されていない場合のみ空文字 "" を返す"""


_ANALYSIS_USER_TEMPLATE = """\
今日の日付: {today}
ファイル名: {file_name}
拡張子: {extension}
ファイルパス: {file_path}
ファイル更新日時（参考のみ・期日ではない）: {modified_at}

【文書内容】
{text}

【出力例】
期日が「令和8年3月31日まで提出」と書かれている場合 → "due_date": "2026-03-31"
期日が「3/31締切」と書かれている場合（今年が2026年なら）→ "due_date": "2026-03-31"
期日の記載がない場合 → "due_date": ""

以下のJSON形式のみで回答してください（他のテキスト不要）:
{{
  "summary":           "1〜2文でこの文書の内容を要約する",
  "task_title":        "タスクタイトル（タスクがなければ「参照資料」）",
  "task_description":  "タスク詳細（最大50文字）",
  "processing_method": "要確認 / 提出必要 / レビュー待ち / 参照のみ / アーカイブ可 / 対応済 のいずれか1つ",
  "due_date":          "YYYY-MM-DD形式。期日が文書内に明記されていない場合のみ空文字",
  "importance":        "高（期日2週間以内または法的・金銭的義務） / 中（期日1ヶ月以内またはレビュー必要） / 低（参照資料） のいずれか1つ",
  "category":          "Legal / Contract / Tech / Finance / Research / Minutes / Other のいずれか1つ",
  "tags":              ["タグ1", "タグ2"]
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

def _normalize_due_date(raw_date: str) -> str:
    """Convert any Japanese date string to YYYY-MM-DD. Returns '' if unparseable."""
    import re
    if not raw_date:
        return ""
    # Already correct format
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_date.strip()):
        return raw_date.strip()

    # 令和N年M月D日 (full or partial width digits)
    def to_int(s: str) -> int:
        # Convert full-width digits to ASCII
        return int(s.translate(str.maketrans("０１２３４５６７８９", "0123456789")))

    reiwa = re.search(r"令和\s*([０-９0-9]+)\s*年\s*([０-９0-9]+)\s*月(?:\s*([０-９0-9]+)\s*日)?", raw_date)
    if reiwa:
        year = 2018 + to_int(reiwa.group(1))
        month = to_int(reiwa.group(2))
        day = to_int(reiwa.group(3)) if reiwa.group(3) else 1
        return f"{year:04d}-{month:02d}-{day:02d}"

    # 平成N年M月D日
    heisei = re.search(r"平成\s*([０-９0-9]+)\s*年\s*([０-９0-9]+)\s*月(?:\s*([０-９0-9]+)\s*日)?", raw_date)
    if heisei:
        year = 1988 + to_int(heisei.group(1))
        month = to_int(heisei.group(2))
        day = to_int(heisei.group(3)) if heisei.group(3) else 1
        return f"{year:04d}-{month:02d}-{day:02d}"

    # M/D or MM/DD (assume current year)
    slash = re.match(r"^(\d{1,2})/(\d{1,2})$", raw_date.strip())
    if slash:
        from datetime import date
        year = date.today().year
        return f"{year:04d}-{int(slash.group(1)):02d}-{int(slash.group(2)):02d}"

    logger.debug("Could not normalize date: %r", raw_date)
    return ""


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

    from datetime import date
    _today = date.today()
    _reiwa = _today.year - 2018
    user_prompt = _ANALYSIS_USER_TEMPLATE.format(
        today=f"{_today.strftime('%Y-%m-%d')}（令和{_reiwa}年）",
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
    base.due_date = _normalize_due_date(str(data.get("due_date", "")))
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
