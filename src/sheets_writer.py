"""Stage 3: Write analysis results to Google Sheets (3 worksheets)."""

import logging
from datetime import datetime
from typing import Optional

import gspread
from google.oauth2.service_account import Credentials

from .llm_analyzer import FileAnalysis

logger = logging.getLogger(__name__)

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# Importance sort order (Japanese)
IMPORTANCE_ORDER = {"高": 0, "中": 1, "低": 2}

# Row background colors per importance level (RGB 0.0–1.0)
IMPORTANCE_COLORS = {
    "高": {"red": 1.0, "green": 0.8, "blue": 0.8},
    "中": {"red": 1.0, "green": 1.0, "blue": 0.8},
    "低": {"red": 0.9, "green": 0.95, "blue": 1.0},
}


def _sort_key(a: FileAnalysis) -> tuple:
    date = a.due_date if a.due_date else "9999-99-99"
    imp = IMPORTANCE_ORDER.get(a.importance, 99)
    return (date, imp)


class SheetsWriter:
    def __init__(self, credentials_path: str, spreadsheet_id: str, spreadsheet_name: str):
        self._creds_path = credentials_path
        self._spreadsheet_id = spreadsheet_id
        self._spreadsheet_name = spreadsheet_name
        self._client: Optional[gspread.Client] = None
        self._spreadsheet: Optional[gspread.Spreadsheet] = None

    def connect(self) -> None:
        creds = Credentials.from_service_account_file(self._creds_path, scopes=_SCOPES)
        self._client = gspread.authorize(creds)

    def _get_or_create_spreadsheet(self) -> gspread.Spreadsheet:
        if self._spreadsheet_id:
            return self._client.open_by_key(self._spreadsheet_id)
        logger.info("Creating new spreadsheet: %s", self._spreadsheet_name)
        ss = self._client.create(self._spreadsheet_name)
        logger.info("Created spreadsheet ID: %s", ss.id)
        return ss

    def _get_or_create_worksheet(self, ss: gspread.Spreadsheet, title: str, rows: int = 1000) -> gspread.Worksheet:
        try:
            ws = ss.worksheet(title)
            ws.clear()
            return ws
        except gspread.WorksheetNotFound:
            return ss.add_worksheet(title=title, rows=rows, cols=20)

    def write_all(self, analyses: list[FileAnalysis], scan_time: datetime) -> str:
        """Write all 3 sheets. Returns the spreadsheet URL."""
        ss = self._get_or_create_spreadsheet()
        self._spreadsheet = ss

        self._write_file_list(ss, analyses, scan_time)
        self._write_task_board(ss, analyses, scan_time)
        self._write_summary(ss, analyses, scan_time)

        # Remove default blank Sheet1 if it still exists and we created new sheets
        try:
            default = ss.worksheet("Sheet1")
            if len(ss.worksheets()) > 1:
                ss.del_worksheet(default)
        except gspread.WorksheetNotFound:
            pass

        return ss.url

    # ------------------------------------------------------------------
    # Sheet 1 — File List
    # ------------------------------------------------------------------

    def _write_file_list(self, ss: gspread.Spreadsheet, analyses: list[FileAnalysis], scan_time: datetime) -> None:
        ws = self._get_or_create_worksheet(ss, "📁 ファイル一覧")
        headers = ["ファイル名", "概要", "カテゴリ", "タグ", "ファイルパス", "拡張子", "更新日時", "アップロード日"]
        rows = [headers]
        scan_ts = scan_time.strftime("%Y-%m-%d %H:%M:%S")

        for a in analyses:
            ext = a.file_name.rsplit(".", 1)[-1] if "." in a.file_name else ""
            # updated_at is populated via the FileAnalysis extended attribute if available
            updated_at = getattr(a, "modified_at", "")
            rows.append([
                a.file_name,
                a.summary,
                a.category,
                ", ".join(a.tags),
                a.file_path,
                ext,
                updated_at,
                scan_ts,
            ])

        ws.update(rows, value_input_option="RAW")
        self._bold_header(ws, len(headers))
        logger.info("Wrote File List: %d rows", len(rows) - 1)

    # ------------------------------------------------------------------
    # Sheet 2 — Task Board
    # ------------------------------------------------------------------

    def _write_task_board(self, ss: gspread.Spreadsheet, analyses: list[FileAnalysis], scan_time: datetime) -> None:
        ws = self._get_or_create_worksheet(ss, "📋 課題管理表")
        headers = [
            "課題タイトル", "課題概要", "処理方法", "期日", "重要度",
            "カテゴリ", "アップロード日", "ファイル名", "ファイルパス", "ステータス",
        ]
        sorted_analyses = sorted(analyses, key=_sort_key)
        rows = [headers]
        scan_ts = scan_time.strftime("%Y-%m-%d %H:%M:%S")

        for a in sorted_analyses:
            rows.append([
                a.task_title,
                a.task_description,
                a.processing_method,
                a.due_date,
                a.importance,
                a.category,
                scan_ts,
                a.file_name,
                a.file_path,
                "未着手",
            ])

        ws.update(rows, value_input_option="RAW")
        self._bold_header(ws, len(headers))
        self._color_importance_column(ws, sorted_analyses)
        logger.info("Wrote Task Board: %d rows", len(rows) - 1)

    def _color_importance_column(self, ws: gspread.Worksheet, analyses: list[FileAnalysis]) -> None:
        """Color column E (importance) rows 2..N."""
        requests_body = []
        sheet_id = ws.id

        for idx, a in enumerate(analyses):
            color = IMPORTANCE_COLORS.get(a.importance)
            if color is None:
                continue
            row_idx = idx + 1  # 0-based, row 0 is header
            requests_body.append({
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": row_idx,
                        "endRowIndex": row_idx + 1,
                        "startColumnIndex": 4,  # column E
                        "endColumnIndex": 5,
                    },
                    "cell": {"userEnteredFormat": {"backgroundColor": color}},
                    "fields": "userEnteredFormat.backgroundColor",
                }
            })

        if requests_body:
            ws.spreadsheet.batch_update({"requests": requests_body})

    # ------------------------------------------------------------------
    # Sheet 3 — Summary
    # ------------------------------------------------------------------

    def _write_summary(self, ss: gspread.Spreadsheet, analyses: list[FileAnalysis], scan_time: datetime) -> None:
        ws = self._get_or_create_worksheet(ss, "📊 サマリー")
        scan_ts = scan_time.strftime("%Y-%m-%d %H:%M:%S")

        total = len(analyses)
        high = sum(1 for a in analyses if a.importance == "高")
        mid = sum(1 for a in analyses if a.importance == "中")
        low = sum(1 for a in analyses if a.importance == "低")
        with_due = sum(1 for a in analyses if a.due_date)
        errors = sum(1 for a in analyses if a.llm_error)

        category_counts: dict[str, int] = {}
        for a in analyses:
            category_counts[a.category] = category_counts.get(a.category, 0) + 1
        sorted_cats = sorted(category_counts.items(), key=lambda x: x[1], reverse=True)

        rows: list[list] = [
            ["📊 ファイル管理ワークフロー サマリー"],
            ["最終スキャン日時", scan_ts],
            [],
            ["集計項目", "件数"],
            ["総ファイル数", total],
            ["重要度: 高", high],
            ["重要度: 中", mid],
            ["重要度: 低", low],
            ["期日あり", with_due],
            ["LLM解析エラー", errors],
            [],
            ["カテゴリ", "件数"],
        ]
        for cat, cnt in sorted_cats:
            rows.append([cat, cnt])

        ws.update(rows, value_input_option="RAW")
        logger.info("Wrote Summary sheet")

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------

    def _bold_header(self, ws: gspread.Worksheet, num_cols: int) -> None:
        ws.spreadsheet.batch_update({
            "requests": [{
                "repeatCell": {
                    "range": {
                        "sheetId": ws.id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": num_cols,
                    },
                    "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            }]
        })
