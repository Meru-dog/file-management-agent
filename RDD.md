# REQUIREMENTS DEFINITION DOCUMENT
## Task Management Workflow System

| | |
|---|---|
| Document Version | 1.0.0 |
| Date | 2026-03-14 |
| Status | Approved for Implementation |
| Implementation | Claude Code |
| Target Runtime | Python 3.11+ |

---

## Table of Contents

1. Executive Summary
2. System Overview
3. Architecture
4. Module Specifications
5. Data Models
6. Configuration Reference
7. Google Sheets Output Schema
8. LLM Prompt Design
9. Error Handling & Fallbacks
10. Testing Requirements
11. Known Limitations & Future Work
12. Implementation Checklist

---

## 1. Executive Summary

This document specifies all requirements for the Task Management Workflow System — a Python CLI application that recursively scans a user's local filesystem, extracts text from heterogeneous document formats, leverages a locally-hosted LLM (Ollama llama3.1) to infer task metadata, and publishes structured outputs to Google Sheets. A secondary capability allows the LLM to propose directory reorganizations, which the user reviews and approves interactively before any filesystem mutations occur.

The system is designed to be implemented in full by Claude Code using this document as the sole specification. All implementation decisions not explicitly resolved here should default to the most conservative, maintainable option.

---

## 2. System Overview

### 2.1 Goals

- Comprehensive local file inventory: scan hundreds of heterogeneous files across multiple directories.
- Automated task extraction: derive task title, description, due date, priority, and processing method from file content via LLM.
- Centralized Google Sheets dashboard: three-sheet output (File List, Task Board, Summary) kept current with each run.
- Intelligent file organization: LLM-generated directory proposals, executed only after explicit user confirmation.
- Incremental processing: MD5-based cache prevents redundant LLM calls on unchanged files.

### 2.2 Non-Goals (MVP Scope)

- No real-time file watching (inotify/FSEvents); triggered by manual CLI execution only.
- No GUI beyond Google Sheets output.
- No multi-user or network-shared filesystem support.
- No cloud storage integration (S3, GDrive sync) at scan time.
- No LLM fine-tuning; prompt engineering only.

### 2.3 Target Scale

| Dimension | MVP Target | Notes |
|---|---|---|
| File count | Up to 1,000 files per run | Tested up to 500 in development |
| File size | Up to 50 MB per file | Larger files: text truncated at max_text_chars |
| Concurrent LLM calls | 2 (default) | Configurable via max_workers |
| Run time (full scan) | < 30 min for 500 files | Depends on Ollama hardware |
| Cache hit (re-run) | < 2 min for 500 unchanged files | Hash comparison only |

---

## 3. Architecture

### 3.1 Component Diagram

The system is structured as a linear four-stage pipeline with an optional fifth stage:

| Stage | Module | Input | Output | LLM Required |
|---|---|---|---|---|
| 1 — Scan | file_scanner.py | Filesystem paths | List[FileInfo] | No |
| 2 — Analyze | llm_analyzer.py | List[FileInfo] + cache | List[FileAnalysis] | Yes |
| 3 — Publish | sheets_writer.py | List[FileAnalysis] | Google Sheets | No |
| 4 — Organize | file_organizer.py | List[FileAnalysis] | Filesystem changes | Yes |
| Cache Layer | cache.py | FileInfo hash | CacheEntry (JSON) | No |

### 3.2 Data Flow

```
config.yaml
    │
    ▼
file_scanner.py  ──→  [FileInfo list]  ──→  cache.py (hash check)
                                                │
                              ┌─ cache hit ────┤
                              │                └─ cache miss ──→  llm_analyzer.py
                              │                                        │
                              └──────────────────────────────────────▶ │
                                                                        ▼
                                                           [FileAnalysis list]
                                                                        │
                                              ┌─────────────────────────┤
                                              ▼                         ▼
                                     sheets_writer.py          file_organizer.py
                                              │                         │
                                              ▼                         ▼
                                     Google Sheets            User confirmation
                                     (3 worksheets)           → shutil.move
```

### 3.3 Technology Stack

| Layer | Technology | Version | Rationale |
|---|---|---|---|
| Runtime | Python | 3.11+ | dataclasses, match, typing generics |
| LLM backend | Ollama | latest | Local inference, no API cost, privacy |
| LLM model | llama3.1 | 8B default | Sufficient for JSON extraction tasks |
| PDF extraction | pypdf | 4.x | Pure Python, no LibreOffice dependency |
| DOCX extraction | python-docx | 1.x | Standard, well-maintained |
| XLSX extraction | openpyxl | 3.x | Read-only mode for performance |
| PPTX extraction | python-pptx | 0.6.x | Shape text extraction |
| Sheets API | gspread | 6.x | Pythonic wrapper over Sheets REST API |
| Auth | google-auth | 2.x | Service account credentials |
| Config | PyYAML | 6.x | Human-editable configuration |
| HTTP | requests | 2.x | Ollama API calls |
| Concurrency | ThreadPoolExecutor | stdlib | I/O-bound LLM calls |

---

## 4. Module Specifications

### 4.1 main.py — Orchestrator

Responsible for wiring all pipeline stages, CLI argument parsing, logging initialization, and graceful error propagation.

#### CLI Interface

| Flag | Type | Default | Description |
|---|---|---|---|
| --config | str | config/config.yaml | Path to YAML configuration file |
| --fast-scan | flag | false | Skip LLM analysis; use filename-only metadata |
| --no-organize | flag | false | Skip Stage 4 (file organization proposals) |

#### Key Behaviors

- Logging: dual handler — StreamHandler (INFO) + FileHandler output/workflow.log (DEBUG).
- Output directory output/ is created if absent before any file writes.
- Ollama availability is checked via GET /api/tags before Stage 2; exits with code 1 if unreachable (unless --fast-scan).
- Google Sheets errors are caught; fallback is automatic CSV export to output/.
- Cache is persisted to disk via cache.save() after Stage 2 regardless of Stage 3 success.

#### Parallel Analysis (analyze_files function)

- Uses ThreadPoolExecutor with max_workers from config.
- Progress is printed in-place with \r to avoid log spam.
- Each completed future updates the cache immediately (fail-fast safety).
- LLM errors per file are logged but do not abort the pipeline.

### 4.2 file_scanner.py — File Scanner

#### FileInfo Dataclass

| Field | Type | Source | Notes |
|---|---|---|---|
| name | str | Path.name | Filename with extension |
| path | str | Path.resolve() | Absolute path string |
| extension | str | Path.suffix.lower() | Normalized to lowercase |
| size_bytes | int | stat().st_size | |
| modified_at | datetime | stat().st_mtime | |
| created_at | datetime | stat().st_ctime | |
| extracted_text | str | extractor func | Empty string on failure |
| file_hash | str | MD5 hex digest | Empty string if unreadable |
| error | Optional[str] | extractor exc | None on success |

#### Text Extraction Matrix

| Extension | Library | Strategy | Encoding Fallback |
|---|---|---|---|
| .pdf | pypdf | Page-by-page, concatenated | N/A (binary) |
| .docx | python-docx | Paragraph text join | N/A (XML) |
| .doc | python-docx | Same as .docx (may fail on legacy binary) | N/A |
| .xlsx | openpyxl | read_only=True, data_only=True, all sheets | N/A (XML) |
| .xls | openpyxl | Same as .xlsx | N/A |
| .pptx | python-pptx | All shapes with .text attribute | N/A (XML) |
| .txt | built-in | f.read(max_chars) | utf-8 → utf-8-sig → shift_jis → cp932 → latin-1 |
| .md | built-in | Same as .txt | Same as .txt |
| .csv | built-in | Same as .txt | Same as .txt |

#### Exclusion Logic

- is_excluded() applies fnmatch against both the full path string and individual path components.
- Default excludes: .git/\*\*, node_modules/\*\*, \_\_pycache\_\_/\*\*, .DS_Store, Thumbs.db, \*.tmp, \*.log.
- Extensions are matched case-insensitively (suffix.lower()).

### 4.3 llm_analyzer.py — LLM Analyzer

#### OllamaClient

- Endpoint: POST /api/chat with stream: false.
- Temperature: 0.1 (deterministic outputs required for JSON parsing).
- is_available(): HEAD check on GET /api/tags with 5-second timeout.

#### FileAnalysis Dataclass

| Field | Type | LLM-Inferred | Notes |
|---|---|---|---|
| file_path | str | No | Carried from FileInfo |
| file_name | str | No | Carried from FileInfo |
| summary | str | Yes | 1–2 sentence document summary |
| task_title | str | Yes | Task/issue title; 'Reference Material' if none |
| task_description | str | Yes | Max 50 characters |
| processing_method | str | Yes | e.g. Review Required / Submit / Archive |
| due_date | str | Yes | YYYY-MM-DD or empty string |
| importance | str | Yes | High / Medium / Low (English in v1.1+) |
| category | str | Yes | Legal / Contract / Tech / Finance / Research / Other |
| tags | list[str] | Yes | Free-form keyword list |
| llm_error | Optional[str] | No | Set on parse or HTTP failure |

#### JSON Extraction Safety

- Raw LLM output is stripped of leading/trailing whitespace.
- JSON start/end located via raw.find('{') and raw.rfind('}') — handles markdown code-fence wrapping.
- If JSON is absent or malformed, a default FileAnalysis with llm_error populated is returned.
- The pipeline never raises from analyze_file; all exceptions are caught and logged.

#### OrganizationProposal Dataclass

| Field | Type | Notes |
|---|---|---|
| original_path | str | Absolute path of file to move |
| proposed_path | str | Absolute destination path |
| reason | str | Human-readable rationale |

#### propose_organization()

- Accepts up to 100 FileAnalysis entries (hard cap to avoid context-window overflow).
- Sends a single batch prompt listing path + category for all files.
- Expects a JSON array; only entries with both original_path and proposed_path are returned.
- Returns empty list on any error — file organization is always optional.

### 4.4 sheets_writer.py — Google Sheets Writer

#### Authentication

- Service account credentials loaded from config-specified JSON path.
- OAuth scopes: spreadsheets (read/write) + drive (create spreadsheet).
- Spreadsheet is created automatically if spreadsheet_id is empty in config.

#### Worksheet Structure

| Sheet Tab | Content | Sort Order | Color Coding |
|---|---|---|---|
| 📁 File List | One row per scanned file | Insertion order | None |
| 📋 Task Board | One row per task/issue | due_date ASC, importance | Row E: importance color |
| 📊 Summary | Aggregate statistics | N/A | None |

#### Task Board Sort Logic

```python
sort_key = (due_date or '9999-99-99', IMPORTANCE_ORDER[importance])
IMPORTANCE_ORDER = { '高': 0, '中': 1, '低': 2 }
```

Files without a due date sort to the bottom within their importance group.

#### Importance Color Map (Task Board column E)

| Value | Fill Color | Hex |
|---|---|---|
| 高 (High) | Light red | FFCCCC → RGB(1.0, 0.8, 0.8) |
| 中 (Medium) | Light yellow | FFFFCC → RGB(1.0, 1.0, 0.8) |
| 低 (Low) | Light blue | E5F2FF → RGB(0.9, 0.95, 1.0) |

#### Idempotency

- _get_or_create_worksheet() clears the worksheet before writing if it already exists.
- Full overwrite on each run; no diffing or incremental append.

### 4.5 file_organizer.py — File Organizer

#### User Interaction Flow

1. Display all proposals in terminal (original path, proposed path, reason).
2. Prompt: [A]ll / [S]elect individually / [N]cancel.
3. If S: prompt per proposal [y/N].
4. Final confirmation: type 'yes' to proceed (prevents accidental Enter).
5. Execute approved moves via shutil.move().

#### Collision Handling

- If proposed_path already exists, append numeric suffix: filename_1.ext, filename_2.ext, etc.

#### Return Value

```json
{ "executed": [{"from": str, "to": str}, ...],
  "skipped":  [str, ...],
  "errors":   [{"path": str, "error": str}, ...] }
```

### 4.6 cache.py — Analysis Cache

#### CacheEntry Dataclass

- Contains file_hash (MD5 hex) plus all LLM-inferred fields from FileAnalysis.
- Stored as JSON keyed by absolute file path.

#### Invalidation Strategy

- get(path, hash): returns None if hash does not match stored value (file modified).
- Deleted files remain in cache (orphan entries) until manual cache reset.
- Cache file is written atomically at pipeline end (not per-file).

---

## 5. Data Models

### 5.1 FileInfo → FileAnalysis Transformation

| FileInfo field | FileAnalysis field | Transformation |
|---|---|---|
| name | file_name | Direct copy |
| path | file_path | Direct copy |
| extracted_text | (LLM input) | Truncated to max_text_chars, passed as prompt context |
| modified_at | (LLM input) | Formatted YYYY-MM-DD HH:MM in prompt |
| (none) | summary | LLM inferred from extracted_text |
| (none) | task_title | LLM inferred |
| (none) | task_description | LLM inferred, capped at 50 chars |
| (none) | due_date | LLM inferred; empty string if unknown |
| (none) | importance | LLM inferred: 高/中/低 |
| (none) | category | LLM inferred |
| (none) | tags | LLM inferred, list[str] |

### 5.2 Cache Entry Schema (JSON)

```json
"<absolute_file_path>": {
  "file_hash":         "<md5_hex>",
  "summary":           "<str>",
  "task_title":        "<str>",
  "task_description":  "<str>",
  "processing_method": "<str>",
  "due_date":          "<YYYY-MM-DD or empty>",
  "importance":        "<高|中|低>",
  "category":          "<str>",
  "tags":              ["<str>", ...]
}
```

---

## 6. Configuration Reference

Full annotated config.yaml schema:

| Key Path | Type | Default | Description |
|---|---|---|---|
| scan_directories | list[str] | ["~/Documents"] | Directories to scan recursively. Supports ~ expansion. |
| exclude_patterns | list[str] | See below | fnmatch glob patterns. Applied to full path and each component. |
| target_extensions | list[str] | See below | Lowercase extensions to process. |
| ollama.base_url | str | "http://localhost:11434" | Ollama server URL. |
| ollama.model | str | "llama3.1" | Model tag as returned by ollama list. |
| ollama.timeout | int | 120 | HTTP timeout per LLM request (seconds). |
| ollama.max_text_chars | int | 3000 | Max extracted text characters sent to LLM per file. |
| google_sheets.credentials_path | str | "config/google_credentials.json" | Service account JSON. |
| google_sheets.spreadsheet_id | str | "" | Existing spreadsheet ID. Empty = create new. |
| google_sheets.spreadsheet_name | str | "Task Management Workflow" | Name used when creating new spreadsheet. |
| processing.max_workers | int | 2 | ThreadPoolExecutor worker count. |
| processing.fast_scan_only | bool | false | If true, skip LLM. Set by --fast-scan flag. |
| processing.use_cache | bool | true | Enable MD5-based incremental processing. |
| processing.cache_path | str | "output/cache.json" | Cache file location. |

#### Default Exclude Patterns

```
**/.git/**,  **/node_modules/**,  **/__pycache__/**
**/.DS_Store,  **/Thumbs.db,  **/*.tmp,  **/*.log
```

#### Default Target Extensions

```
.pdf  .docx  .doc  .txt  .md  .xlsx  .xls  .pptx  .csv
```

---

## 7. Google Sheets Output Schema

### 7.1 Sheet 1 — File List (📁 ファイル一覧)

| Column | Header (JA) | Data Source | Notes |
|---|---|---|---|
| A | ファイル名 | FileAnalysis.file_name | |
| B | 概要 | FileAnalysis.summary | LLM-generated |
| C | カテゴリ | FileAnalysis.category | LLM-classified |
| D | タグ | FileAnalysis.tags | Comma-joined |
| E | ファイルパス | FileAnalysis.file_path | Absolute path |
| F | 拡張子 | Derived from file_name | rsplit('.', 1)[-1] |
| G | 更新日時 | (reserved) | To be populated in v1.1 |
| H | アップロード日 | scan_time | ISO datetime of run |

### 7.2 Sheet 2 — Task Board (📋 課題管理表)

| Column | Header (JA) | Data Source | Notes |
|---|---|---|---|
| A | 課題タイトル | FileAnalysis.task_title | |
| B | 課題概要 | FileAnalysis.task_description | |
| C | 処理方法 | FileAnalysis.processing_method | |
| D | 期日 | FileAnalysis.due_date | YYYY-MM-DD or empty |
| E | 重要度 | FileAnalysis.importance | Color-coded |
| F | カテゴリ | FileAnalysis.category | |
| G | アップロード日 | scan_time | |
| H | ファイル名 | FileAnalysis.file_name | |
| I | ファイルパス | FileAnalysis.file_path | |
| J | ステータス | Hardcoded '未着手' | User-editable after export |

### 7.3 Sheet 3 — Summary (📊 サマリー)

- Row 1: Title label.
- Row 2: Last scan datetime.
- Rows 4–10: Aggregate counts (total files, High/Med/Low, with due date, LLM errors).
- Rows 12+: Category breakdown (category name | count), sorted by count descending.

---

## 8. LLM Prompt Design

### 8.1 File Analysis Prompt

#### System Prompt

```
You are an expert file management and task extraction AI.
Analyze user file information and respond ONLY in JSON format.
Do not include any explanation or markdown. Output JSON only.
```

#### User Prompt Template

```
File name: {file_name}
File path: {file_path}
Extension: {extension}
Last modified: {modified_at}
Content excerpt:
{text}

Respond strictly in this JSON format (no other text):
{
  "summary":           "1-2 sentence document summary",
  "task_title":        "Task title (or Reference Material if none)",
  "task_description":  "Task detail, max 50 chars",
  "processing_method": "e.g. Review Required / Submit / Archive / Reference Only",
  "due_date":          "YYYY-MM-DD or empty string",
  "importance":        "高 or 中 or 低",
  "category":          "Legal / Contract / Tech / Finance / Research / Minutes / Other",
  "tags":              ["tag1", "tag2"]
}
```

### 8.2 Organization Prompt

#### System Prompt

```
You are an expert file organization AI.
Analyze directory structure and propose logical reorganization.
Respond ONLY in a JSON array format.
```

#### User Prompt Template

```
Analyze the following file list and propose optimal directory organization.

Current files (path and category):
{file_list}

Base directory: {base_dir}

Respond with a JSON array of files that need to be moved (omit files that are
already well-placed):
[{"original_path": "...", "proposed_path": "...", "reason": "..."}]
```

### 8.3 Prompt Engineering Constraints

- Temperature is fixed at 0.1 for both prompts. Do NOT raise this — higher values produce malformed JSON.
- max_text_chars default is 3000. Raising this may exceed llama3.1's context window (8K tokens default).
- Organization prompt is capped at 100 files. For larger runs, the first 100 FileAnalysis entries are used.
- JSON extraction uses find('{') / rfind('}') — this is intentional to handle markdown code-fence wrapping by some model versions.

---

## 9. Error Handling & Fallbacks

### 9.1 Error Handling Matrix

| Component | Failure Mode | Handling | User Impact |
|---|---|---|---|
| file_scanner | File unreadable | error field set; file still included in output | summary = 'extraction failed' |
| file_scanner | Directory not found | Warning logged; directory skipped | Fewer files scanned |
| llm_analyzer | Ollama unreachable | sys.exit(1) unless --fast-scan | Pipeline aborts |
| llm_analyzer | Malformed JSON from LLM | Default FileAnalysis returned; llm_error set | Row with fallback values |
| llm_analyzer | Timeout | Exception caught; default returned | Row with fallback values |
| sheets_writer | credentials file not found | FileNotFoundError caught; CSV fallback | Output to output/ directory |
| sheets_writer | API quota exceeded | Exception caught; CSV fallback | Output to output/ directory |
| file_organizer | Source file not found | Error logged; result['errors'] updated | Other moves continue |
| cache | Corrupted JSON | Cache reset to empty dict; warning logged | All files reanalyzed |

### 9.2 CSV Fallback Schema

When Google Sheets is unavailable, two CSV files are written to output/:

| File | Columns |
|---|---|
| file_list_\<timestamp\>.csv | ファイル名, 概要, カテゴリ, タグ, ファイルパス |
| task_list_\<timestamp\>.csv | 課題タイトル, 課題概要, 処理方法, 期日, 重要度, カテゴリ, ファイル名 |

- Encoding: utf-8-sig (BOM-prefixed) for Excel compatibility on Windows/macOS.
- task_list is pre-sorted by (due_date, importance) identical to the Sheets output.

---

## 10. Testing Requirements

### 10.1 Unit Tests

| Module | Test Case | Method |
|---|---|---|
| file_scanner | Extract text from .txt (UTF-8) | Create temp file; assert extracted_text |
| file_scanner | Extract text from .txt (Shift-JIS) | Write Shift-JIS bytes; assert decoded |
| file_scanner | Extract text from .pdf (valid) | Use bundled test fixture PDF |
| file_scanner | Handle corrupt PDF gracefully | Assert info.error is not None |
| file_scanner | Exclude .git directory | Assert path not in results |
| file_scanner | MD5 hash is stable across reads | Call twice; assert equal |
| llm_analyzer | Parse well-formed JSON response | Mock OllamaClient.chat; assert fields |
| llm_analyzer | Parse JSON wrapped in markdown fences | Input: \`\`\`json {...} \`\`\`; assert fields |
| llm_analyzer | Return default on malformed JSON | Input: 'not json'; assert llm_error |
| cache | Cache hit on matching hash | set + get with same hash; assert not None |
| cache | Cache miss on changed hash | set hash A; get hash B; assert None |
| cache | Persist and reload | save to tmpfile; reload; assert equal |
| sheets_writer | Sort key: due date ASC | Assert 2025-01 before 2025-12 |
| sheets_writer | Sort key: no date goes to bottom | Assert empty due_date after dated |
| file_organizer | Collision rename: _1, _2 suffix | Create dst file; assert dst_1 used |

### 10.2 Integration Tests

- Full pipeline with a temp directory of 10 mixed-format files (requires running Ollama).
- Verify Google Sheets has exactly 3 worksheets after write_all().
- Verify CSV fallback creates two files in output/ when credentials_path is invalid.
- Verify re-run with unchanged files produces 100% cache hits (zero LLM calls).

### 10.3 Test Fixtures Required

- tests/fixtures/sample.pdf — single page, plaintext, includes a date string.
- tests/fixtures/sample.docx — two paragraphs.
- tests/fixtures/sample.xlsx — 3×3 cell table.
- tests/fixtures/sample_shiftjis.txt — Japanese text encoded in Shift-JIS.

---

## 11. Known Limitations & Future Work

### 11.1 Current Limitations

| Limitation | Impact | Workaround |
|---|---|---|
| Organization prompt capped at 100 files | Large runs get partial proposals | Run --no-organize and review manually |
| Column G (更新日時) always empty | Missing file modification date in Sheet 1 | Planned for v1.1 |
| llm_analyzer.py prompts in Japanese | Model may default to Japanese output | Acceptable for target environment |
| fast_scan_only flag mutates config.yaml | Unexpected config file modification | Fixed in v1.1: use in-memory override |
| gspread cell-by-cell color formatting | Slow for 500+ rows | Batch formatting in v1.1 |
| No retry logic on LLM timeout | Single timeout = fallback values | Add tenacity in v1.1 |
| No file hash for large binary files | hash = '' skips caching | Stream hashing already implemented |

### 11.2 Planned v1.1 Features

- Populate 更新日時 column from FileInfo.modified_at.
- Batch gspread formatting calls (batchUpdate API) for performance.
- Add tenacity retry decorator to OllamaClient.chat().
- Fix fast_scan_only flag to not mutate config.yaml.
- Extend organization prompt batching beyond 100 files (chunked prompting).
- Add --dry-run flag to file_organizer (print moves without executing).
- Support .eml, .msg email extraction.

---

## 12. Implementation Checklist for Claude Code

The following checklist should be completed in order. Each item maps to a specific module and requirement defined in this document.

#### Environment Setup

1. Create virtual environment and install requirements.txt.
2. Verify Ollama is running: curl http://localhost:11434/api/tags.
3. Verify llama3.1 is pulled: ollama list.
4. Place Google service account JSON at config/google_credentials.json.
5. Edit scan_directories in config/config.yaml.

#### Stage 1: File Scanner

1. Implement FileInfo dataclass (§4.2).
2. Implement compute_hash() using MD5.
3. Implement extract_text_* functions for all 9 extension types.
4. Implement is_excluded() with fnmatch on both full path and components.
5. Implement scan_directory() with rglob and all filters.
6. Write unit tests for all extraction functions and exclusion logic.

#### Stage 2: LLM Analyzer

1. Implement OllamaClient with chat() and is_available().
2. Implement FileAnalysis and OrganizationProposal dataclasses.
3. Implement analyze_file() with JSON extraction safety.
4. Implement propose_organization() with 100-file cap.
5. Write unit tests with mocked OllamaClient.

#### Stage 3: Sheets Writer

1. Implement SheetsWriter.connect() with service account auth.
2. Implement _get_or_create_spreadsheet() and _get_or_create_worksheet().
3. Implement _write_file_list() (Sheet 1 schema §7.1).
4. Implement _write_task_list() with sort logic and importance color coding.
5. Implement _write_summary() with category aggregation.
6. Implement CSV fallback in _save_to_csv() (main.py).

#### Stage 4: File Organizer

1. Implement display_proposals().
2. Implement confirm_and_execute() with A/S/N flow and final 'yes' confirmation.
3. Implement collision renaming (_1, _2 suffix).
4. Write unit test for collision renaming.

#### Cache Layer

1. Implement AnalysisCache with get/set/save/load.
2. Write unit tests for hash hit, hash miss, persist/reload.

#### Orchestrator

1. Implement run_workflow() with all 4 stages.
2. Implement analyze_files() with ThreadPoolExecutor and progress output.
3. Implement CLI argument parsing (--config, --fast-scan, --no-organize).
4. Add dual-handler logging (stdout + file).
5. Add Ollama availability check with sys.exit(1).

#### Validation

1. Run python main.py --fast-scan on a small test directory.
2. Confirm output/ directory contains workflow.log and (if Sheets auth fails) CSV files.
3. Run python main.py on full target directory.
4. Confirm Google Sheets has 3 worksheets with correct headers and data.
5. Run a second time; confirm cache hits and no LLM calls for unchanged files.